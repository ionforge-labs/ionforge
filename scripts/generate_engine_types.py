"""Generate the desktop engine's Pydantic models from the vendored protocol file.

The protocol file describes every procedure's input and output as a standalone
JSON Schema with its own local ``$defs``. This script hoists those definitions
into one shared namespace (identical definitions share one class; definitions
that share a name but differ get a distinct name), gives each case of a union
a definition named after the union and the case, marks a union with one tag
property as discriminated, runs ``datamodel-codegen`` over the merged schema,
and appends a registry that maps each procedure path and event name to its
generated classes.

Usage::

    python scripts/generate_engine_types.py [output.py]

The default output is ``src/ionforge/desktop/_generated.py``.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PROTOCOL_FILE = ROOT / "src/ionforge/desktop/_protocol/engine-protocol.json"
DEFAULT_OUTPUT = ROOT / "src/ionforge/desktop/_generated.py"
BASE_CLASS = "ionforge.desktop._base_model.EngineModel"

# Names that ionforge.desktop exports itself; a definition with one of these
# names is generated as <name>Body instead.
RESERVED_NAMES = frozenset(
    {
        "Engine",
        "EngineInfo",
        "EngineEvent",
        "Page",
        "EngineError",
        "EngineNotFound",
        "EngineExited",
        "LibraryBusy",
        "ProtocolError",
        "ProtocolMismatch",
        "EngineTimeout",
        "RunFailed",
        "EngineCallError",
        "InvalidError",
        "Result",
        "ResultDeleted",
        "ResultNotRequested",
        "ResultMissing",
        "UnusableResult",
        "ForbiddenError",
        "NotFoundError",
        "ConflictError",
        "RevisionConflict",
        "InternalError",
    }
)

_GENERIC_TITLES = frozenset({"Input", "Output", "Page"})

# Readable names for outputs whose schema title is generic. A name is only a
# first choice: a clash with a different schema falls back to the path name.
_OUTPUT_NAMES = {
    "projects.get": "ProjectWithCounts",
    "geometries.get": "GeometryWithData",
    "runs.exportResultFile": "ExportedResultFile",
    "models.exportFile": "ExportedModelFile",
    "models.importFile": "ImportedModelFile",
}
_REF_PREFIX = "#/$defs/"


def _pascal(path: str) -> str:
    """``models.runs.create`` -> ``ModelsRunsCreate``."""
    parts: list[str] = []
    for segment in (
        path.replace("_", ".").replace("://", ".").replace("/", ".").split(".")
    ):
        if segment:
            parts.append(segment[0].upper() + segment[1:])
    return "".join(parts)


def _canon(node: Any) -> str:
    return json.dumps(node, sort_keys=True, separators=(",", ":"))


def _local_refs(node: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                if not value.startswith(_REF_PREFIX):
                    raise ValueError(f"unsupported $ref {value!r}")
                found.add(value[len(_REF_PREFIX) :])
            else:
                found |= _local_refs(value)
    elif isinstance(node, list):
        for item in node:
            found |= _local_refs(item)
    return found


def _rewrite(node: Any, mapping: dict[str, str]) -> Any:
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key == "$ref":
                out[key] = _REF_PREFIX + mapping[value[len(_REF_PREFIX) :]]
            elif key == "discriminator":
                out[key] = value | {
                    "mapping": {
                        tag: _REF_PREFIX + mapping[ref[len(_REF_PREFIX) :]]
                        for tag, ref in value["mapping"].items()
                    }
                }
            elif key in ("$defs", "title"):
                continue
            else:
                out[key] = _rewrite(value, mapping)
        return out
    if isinstance(node, list):
        return [_rewrite(item, mapping) for item in node]
    return node


def _topological(defs: dict[str, Any]) -> list[str]:
    order: list[str] = []
    state: dict[str, int] = {}

    def visit(name: str) -> None:
        if state.get(name) == 2:
            return
        if state.get(name) == 1:
            raise ValueError(f"recursive definition {name!r} is not supported")
        state[name] = 1
        for dep in sorted(_local_refs(defs[name])):
            if dep not in defs:
                raise ValueError(f"$ref to missing definition {dep!r}")
            visit(dep)
        state[name] = 2
        order.append(name)

    for name in sorted(defs):
        visit(name)
    return order


def _tag_property(branches: list[Any]) -> str | None:
    """The one property that holds a different string constant in every branch."""
    found: list[str] = []
    for name in branches[0].get("properties", {}):
        values = [b.get("properties", {}).get(name, {}).get("const") for b in branches]
        if all(isinstance(v, str) for v in values) and len(set(values)) == len(values):
            found.append(name)
    return found[0] if len(found) == 1 else None


def _merged_lengths(branches: list[Any]) -> dict[str, Any] | None:
    """One array schema for branches that differ only in a fixed length.

    Returns ``None`` unless the lengths are consecutive, so the merged range
    accepts exactly what the branches accept.
    """
    if not all(
        isinstance(b, dict)
        and b.get("type") == "array"
        and isinstance(b.get("minItems"), int)
        and b.get("minItems") == b.get("maxItems")
        for b in branches
    ):
        return None
    lengths = sorted(b["minItems"] for b in branches)
    rest = [
        {k: v for k, v in b.items() if k not in ("minItems", "maxItems")}
        for b in branches
    ]
    consecutive = lengths == list(range(lengths[0], lengths[0] + len(lengths)))
    if not consecutive or any(r != rest[0] for r in rest):
        return None
    return rest[0] | {"minItems": lengths[0], "maxItems": lengths[-1]}


def _name_union_branches(
    defs: dict[str, Any], *, open_tags: bool = False
) -> dict[str, Any]:
    """Give each object branch of a union definition a definition of its own.

    A branch is named after its union and its tag value (``GroupSource`` with
    ``kind: "particle_list"`` gives ``GroupSourceParticleList``), and a union
    of two or more tagged branches becomes a discriminated union. A union
    without a tag whose branches each require one key is named after that key.
    """
    out: dict[str, Any] = {}
    for name, schema in defs.items():
        keyword = next((k for k in ("oneOf", "anyOf") if k in schema), None)
        branches = schema[keyword] if keyword else []
        merged = _merged_lengths(branches) if branches else None
        if merged is not None:
            out[name] = {k: v for k, v in schema.items() if k != keyword} | merged
            continue
        if not branches or not all(
            isinstance(b, dict) and b.get("type") == "object" for b in branches
        ):
            out[name] = schema
            continue
        tag = _tag_property(branches)
        if tag is not None:
            labels = [b["properties"][tag]["const"] for b in branches]
        elif all(len(b.get("required", [])) == 1 for b in branches):
            labels = [b["required"][0] for b in branches]
        else:
            out[name] = schema
            continue
        refs: dict[str, str] = {}
        for label, branch in zip(labels, branches, strict=True):
            branch_name = name + _pascal(re.sub(r"[^A-Za-z0-9]+", ".", label))
            if branch_name in defs or branch_name in out:
                raise ValueError(f"union branch name {branch_name!r} is taken")
            out[branch_name] = branch
            refs[label] = _REF_PREFIX + branch_name
        union = {k: v for k, v in schema.items() if k != keyword}
        union[keyword] = [{"$ref": ref} for ref in refs.values()]
        if tag is not None and open_tags:
            unknown = name + "Unknown"
            if unknown in defs or unknown in out:
                raise ValueError(f"union branch name {unknown!r} is taken")
            out[unknown] = {
                "type": "object",
                "properties": {tag: {"type": "string", "x-known-tags": labels}},
                "required": [tag],
            }
            union[keyword].append({"$ref": _REF_PREFIX + unknown})
        elif tag is not None and len(branches) > 1:
            union["discriminator"] = {"propertyName": tag, "mapping": refs}
        out[name] = union
    return out


def _directional_schema(node: Any, *, is_input: bool) -> Any:
    """Close input records and leave reply records and enum vocabularies open."""
    if isinstance(node, list):
        return [_directional_schema(item, is_input=is_input) for item in node]
    if not isinstance(node, dict):
        return node
    if node.get("type") == ["array", "null"]:
        array = {key: val for key, val in node.items() if key != "default"} | {
            "type": "array"
        }
        return {
            "anyOf": [_directional_schema(array, is_input=is_input), {"type": "null"}]
        }
    if (
        not is_input
        and ("enum" in node or "oneOf" in node or "anyOf" in node)
        and _string_choices(node) is not None
    ):
        return {"type": "string"}
    result = {
        key: _directional_schema(value, is_input=is_input)
        for key, value in node.items()
    }
    if node.get("type") == "object" and (is_input or "properties" in node):
        if is_input and not isinstance(node.get("additionalProperties"), dict):
            result["additionalProperties"] = False
        elif not is_input:
            result.pop("additionalProperties", None)
    if is_input:
        for key, prop in result.get("properties", {}).items():
            if not isinstance(prop, dict) or key in result.get("required", []):
                continue
            types = prop.get("type", [])
            branches = prop.get("anyOf", []) + prop.get("oneOf", [])
            if "null" not in types and not any(
                b.get("type") == "null" for b in branches
            ):
                prop["x-omit-only"] = True
    return result


class _Namespace:
    """The shared ``$defs`` of the merged schema."""

    def __init__(self) -> None:
        self.defs: dict[str, Any] = {}
        self._canon: dict[str, str] = {}
        self._by_base: dict[tuple[str, str], str] = {}

    def place(self, candidates: list[str], schema: Any) -> str:
        """Store *schema* under the first free candidate, or reuse an identical one.

        An identical schema stored earlier under the same first candidate is
        reused even when it had to take a later candidate name.
        """
        candidates = [
            name + "Body" if name in RESERVED_NAMES else name for name in candidates
        ]
        key = _canon(schema)
        reused = self._by_base.get((candidates[0], key))
        if reused is not None:
            return reused
        for name in candidates:
            existing = self._canon.get(name)
            if existing == key:
                return name
            if existing is None:
                self._canon[name] = key
                self.defs[name] = schema
                self._by_base[(candidates[0], key)] = name
                return name
        raise ValueError(f"no free name for definition among {candidates}")

    def add_schema(
        self,
        schema: dict[str, Any],
        root_names: list[str],
        *,
        scope: str,
        is_input: bool,
    ) -> str:
        """Hoist *schema*'s local ``$defs`` and store its root; return the root name."""
        schema = _directional_schema(schema, is_input=is_input)
        local = _name_union_branches(schema.get("$defs", {}), open_tags=not is_input)
        mapping: dict[str, str] = {}
        for name in _topological(local):
            candidates = [name]
            if is_input:
                candidates.append(name + "Input")
            candidates.append(scope + name)
            mapping[name] = self.place(candidates, _rewrite(local[name], mapping))
        return self.place(root_names, _rewrite(schema, mapping))


def build_merged_schema(
    protocol: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the merged JSON Schema and the registry of root class names."""
    ns = _Namespace()
    procedures: dict[str, Any] = protocol["procedures"]
    registry: dict[str, Any] = {"procedures": {}, "events": {}}

    outputs: dict[str, str] = {}
    for path in sorted(procedures):
        schema = procedures[path]["output"]
        title = schema.get("title", "")
        names = [_pascal(path) + "Output"]
        # A non-object root becomes a RootModel, which codegen inlines away
        # when another schema references it, so it keeps a path-derived name.
        if title and schema.get("type") == "object" and title not in _GENERIC_TITLES:
            names.insert(0, title)
        elif path in _OUTPUT_NAMES:
            names.insert(0, _OUTPUT_NAMES[path])
        outputs[path] = ns.add_schema(
            schema, names, scope=_pascal(path), is_input=False
        )

    hello = protocol["hello"]["output"]
    registry["hello"] = ns.add_schema(
        hello, [hello.get("title", "Hello")], scope="Hello", is_input=False
    )
    for event in sorted(protocol["events"]):
        schema = protocol["events"][event]
        names = [schema.get("title") or _pascal(event) + "Payload"]
        names.append(_pascal(event) + "Payload")
        registry["events"][event] = ns.add_schema(
            schema, names, scope=_pascal(event), is_input=False
        )
    error_frame = protocol["frames"]["errorReply"]
    error_name = error_frame["properties"]["error"]["$ref"][len(_REF_PREFIX) :]
    registry["error"] = ns.add_schema(
        error_frame["$defs"][error_name] | {"$defs": error_frame["$defs"]},
        [error_name],
        scope="Error",
        is_input=False,
    )

    for path in sorted(procedures):
        schema = procedures[path]["input"]
        params = schema.get("properties", {}).get("params", {})
        if isinstance(params, dict) and params.get("x-patch") == "params":
            schema = {
                **schema,
                "$defs": {**schema.get("$defs", {}), "ParamsPatch": params},
                "properties": {
                    **schema["properties"],
                    "params": {"$ref": "#/$defs/ParamsPatch"},
                },
            }
        root = ns.add_schema(
            schema, [_pascal(path) + "Input"], scope=_pascal(path), is_input=True
        )
        registry["procedures"][path] = (root, outputs[path])

    merged = {
        "$schema": protocol["jsonSchemaDialect"],
        "title": "EngineProtocolTypes",
        "type": "object",
        "$defs": dict(sorted(ns.defs.items())),
    }
    return merged, registry


def _string_choices(schema: Any) -> list[str] | None:
    """Return the strings of an enum-only schema, or ``None`` for other schemas."""
    if not isinstance(schema, dict):
        return None
    if "enum" in schema:
        values = schema["enum"]
        return values if all(isinstance(v, str) for v in values) else None
    if "const" in schema:
        return [schema["const"]] if isinstance(schema["const"], str) else None
    branches = schema.get("oneOf") or schema.get("anyOf")
    if not branches:
        return None
    choices: list[str] = []
    for branch in branches:
        values = _string_choices(branch)
        if values is None:
            return None
        choices += values
    return choices


def _ref_name(schema: Any) -> str | None:
    """The definition a property refers to, also through ``anyOf [X, null]``."""
    if not isinstance(schema, dict):
        return None
    if "$ref" in schema:
        return schema["$ref"][len(_REF_PREFIX) :]
    branches = [b for b in schema.get("anyOf", []) if b != {"type": "null"}]
    if len(branches) == 1:
        return _ref_name(branches[0])
    return None


def _path_aliases(
    registry: dict[str, Any], merged: dict[str, Any], classes: set[str]
) -> list[str]:
    """Names derived from procedure paths and field names only.

    Hand-written code imports these, never a definition name of the protocol
    file, so a renamed definition changes only this generated module.
    """
    defs = merged["$defs"]
    lines: list[str] = []
    taken = set(classes) | set(defs)

    def alias(name: str, target: str) -> None:
        if name == target:
            return
        if name in taken:
            raise ValueError(f"path alias {name!r} clashes with a definition")
        taken.add(name)
        lines.append(f"{name} = {target}")

    alias("EngineErrorReply", registry["error"])
    alias("EngineHelloOutput", registry["hello"])
    for path, (inp, out) in sorted(registry["procedures"].items()):
        stem = _pascal(path)
        alias(stem + "Input", inp)
        alias(stem + "Output", out)
        items = defs[out].get("properties", {}).get("items", {})
        item = _ref_name(items.get("items")) if items.get("type") == "array" else None
        if item is not None and item in classes:
            alias(stem + "Item", item)
            if path == "runs.get_result":
                for key, field in sorted(defs[item]["properties"].items()):
                    child = (
                        _ref_name(field.get("items", field))
                        if isinstance(field, dict)
                        else None
                    )
                    if child in classes:
                        alias(stem + "Item" + _pascal(key), child)
        for field, prop in sorted(defs[inp].get("properties", {}).items()):
            name = stem + _pascal(field)
            target = _ref_name(prop)
            schema = defs[target] if target else prop
            choices = _string_choices(schema)
            if choices is not None:
                taken.add(name)
                lines.append(f"{name} = Literal[{', '.join(map(repr, choices))}]")
            elif target is not None and target in classes:
                alias(name, target)
    return lines


def _registry_source(
    registry: dict[str, Any],
    merged: dict[str, Any],
    protocol: dict[str, Any],
    sha256: str,
    classes: set[str],
) -> str:
    lines = ["", ""]
    for name, schema in merged["$defs"].items():
        choices = _string_choices(schema)
        if choices is not None and name not in classes:
            lines.append(f"{name} = Literal[{', '.join(map(repr, choices))}]")
            continue
        members = [
            _ref_name(branch)
            for branch in schema.get("oneOf") or schema.get("anyOf") or []
        ]
        if members and name not in classes and all(m in classes for m in members):
            lines.append(f"{name} = {' | '.join(map(str, members))}")
    lines += ["", *_path_aliases(registry, merged, classes)]
    lines += [
        "",
        "PROTOCOL = " + repr(protocol["protocol"]),
        "PROTOCOL_MINOR = " + repr(protocol["protocol_minor"]),
        "PROTOCOL_SHA256 = " + repr(sha256),
        "ERROR_CODES: dict[str, int] = " + repr(protocol["errorCodes"]),
        "EXIT_CODES: dict[str, int] = " + repr(protocol["exitCodes"]),
        "",
        "PROCEDURES: dict[str, tuple[type[BaseModel], type[BaseModel]]] = {",
    ]
    for path, (inp, out) in sorted(registry["procedures"].items()):
        lines.append(f"    {path!r}: ({inp}, {out}),")
    lines += ["}", "", "EVENTS: dict[str, type[BaseModel]] = {"]
    for event, cls in sorted(registry["events"].items()):
        lines.append(f"    {event!r}: {cls},")
    lines += ["}", ""]
    return "\n".join(lines)


def _class_names(source: str) -> set[str]:
    return {
        line[len("class ") :].split("(", 1)[0]
        for line in source.splitlines()
        if line.startswith("class ")
    }


def _all_source(source: str) -> str:
    names = sorted(
        _class_names(source)
        | {
            line.split(" = ", 1)[0]
            for line in source.splitlines()
            if re.match(r"[A-Z][A-Za-z0-9]*[a-z][A-Za-z0-9]* = ", line)
        }
    )
    body = "".join(f"    {name!r},\n" for name in names)
    return f"\n__all__ = [\n{body}]\n"


def generate(output: Path) -> None:
    """Write the generated module to *output*."""
    raw = PROTOCOL_FILE.read_bytes()
    protocol = json.loads(raw)
    merged, registry = build_merged_schema(protocol)
    with tempfile.TemporaryDirectory() as tmp:
        schema_path = Path(tmp) / "engine-protocol-merged.json"
        schema_path.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        generated = Path(tmp) / "generated.py"
        subprocess.run(
            [
                sys.executable,
                "-W",
                "ignore::UserWarning",
                "-m",
                "datamodel_code_generator",
                "--input",
                str(schema_path),
                "--input-file-type",
                "jsonschema",
                "--output",
                str(generated),
                "--output-model-type",
                "pydantic_v2.BaseModel",
                "--base-class",
                BASE_CLASS,
                "--snake-case-field",
                "--use-union-operator",
                "--use-standard-collections",
                "--target-python-version",
                "3.11",
                "--use-annotated",
                "--field-constraints",
                "--enum-field-as-literal",
                "all",
                "--collapse-root-models",
                "--strict-nullable",
                "--field-extra-keys",
                "x-omit-only",
                "x-known-tags",
                "--disable-timestamp",
                "--formatters",
                "ruff-format",
                "ruff-check",
            ],
            check=True,
            cwd=ROOT,
        )
        source = generated.read_text(encoding="utf-8")
    header, rest = source.split("\n", 1)
    if not header.startswith("# generated by datamodel-codegen"):
        raise ValueError(f"unexpected codegen header {header!r}")
    rest = rest.replace("#   filename:  engine-protocol-merged.json\n", "", 1)
    source = (
        "# Generated by scripts/generate_engine_types.py from\n"
        "# _protocol/engine-protocol.json. Do not edit; run `just engine-codegen`.\n"
        + rest
    )
    source = source.replace(
        "class EngineProtocolTypes(EngineModel):\n    pass\n", "", 1
    )
    source = source.replace('extra="forbid",', 'extra="forbid", strict=True,')
    source += _registry_source(
        registry,
        merged,
        protocol,
        hashlib.sha256(raw).hexdigest(),
        _class_names(source),
    )
    source += _all_source(source)
    source = source.replace(
        "from __future__ import annotations\n",
        "from __future__ import annotations\n\nfrom pydantic import BaseModel\n",
        1,
    )
    output.write_text(source, encoding="utf-8")
    config = ["--config", str(ROOT / "pyproject.toml")]
    out = str(output)
    for step in (["format"], ["check", "--fix"], ["format"]):
        subprocess.run(
            [sys.executable, "-m", "ruff", *step, "--quiet", *config, out],
            check=True,
            cwd=ROOT,
        )


def main(argv: list[str]) -> int:
    output = Path(argv[1]) if len(argv) > 1 else DEFAULT_OUTPUT
    generate(output)
    print(f"Generated {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
