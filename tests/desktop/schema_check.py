"""A small JSON Schema checker for the keywords the engine protocol file uses.

Supports ``$ref`` (local), ``type``, ``properties``, ``required``,
``additionalProperties``, ``items``, ``enum``, ``const``, ``oneOf``,
``anyOf``, ``minimum``, ``maximum``, ``exclusiveMinimum``, ``minLength``,
``maxLength``, ``minItems``, ``maxItems`` and ``pattern``. Annotations
(``title``, ``format``, ``default``, ``contentEncoding``) are ignored. Any
other keyword fails loudly so a new keyword in the protocol file is noticed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

PROTOCOL_FILE = (
    Path(__file__).resolve().parents[2]
    / "src/ionforge/desktop/_protocol/engine-protocol.json"
)

_IGNORED = {
    "x-null",
    "x-tag",
    "x-patch",
    "title",
    "format",
    "default",
    "contentEncoding",
    "$defs",
    "$schema",
}
KNOWN_KEYWORDS = _IGNORED | {
    "$ref",
    "type",
    "properties",
    "required",
    "additionalProperties",
    "items",
    "enum",
    "const",
    "oneOf",
    "anyOf",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
    "pattern",
}


def load_protocol() -> dict[str, Any]:
    """Load the vendored protocol file."""
    return json.loads(PROTOCOL_FILE.read_text(encoding="utf-8"))


def errors(instance: Any, schema: Any, root: Any = None, at: str = "$") -> list[str]:
    """Return one message per violation of *schema* by *instance*."""
    root = schema if root is None else root
    if schema is True:
        return []
    if schema is False:
        return [f"{at}: no value is allowed"]
    unknown = set(schema) - KNOWN_KEYWORDS
    if unknown:
        raise ValueError(f"{at}: unsupported schema keywords {sorted(unknown)}")
    found: list[str] = []
    if "$ref" in schema:
        found += errors(instance, _resolve(root, schema["$ref"]), root, at)
    if "type" in schema and not _type_ok(instance, schema["type"]):
        return found + [f"{at}: {instance!r:.60} is not {schema['type']}"]
    if "const" in schema and not _equal(instance, schema["const"]):
        found.append(f"{at}: {instance!r:.60} is not {schema['const']!r}")
    if "enum" in schema and not any(_equal(instance, v) for v in schema["enum"]):
        found.append(f"{at}: {instance!r:.60} not in {schema['enum']}")
    if "oneOf" in schema:
        passing = [b for b in schema["oneOf"] if not errors(instance, b, root, at)]
        if len(passing) != 1:
            found.append(f"{at}: matches {len(passing)} oneOf branches, not 1")
    if "anyOf" in schema and all(
        errors(instance, b, root, at) for b in schema["anyOf"]
    ):
        found.append(f"{at}: matches no anyOf branch")
    if _is_number(instance):
        if "minimum" in schema and instance < schema["minimum"]:
            found.append(f"{at}: {instance} < {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            found.append(f"{at}: {instance} > {schema['maximum']}")
        if "exclusiveMinimum" in schema and instance <= schema["exclusiveMinimum"]:
            found.append(f"{at}: {instance} <= {schema['exclusiveMinimum']}")
    if isinstance(instance, str):
        if len(instance) < schema.get("minLength", 0):
            found.append(f"{at}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            found.append(f"{at}: longer than {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            found.append(f"{at}: does not match {schema['pattern']}")
    if isinstance(instance, list):
        if len(instance) < schema.get("minItems", 0):
            found.append(f"{at}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            found.append(f"{at}: more than {schema['maxItems']} items")
        if "items" in schema:
            for i, item in enumerate(instance):
                found += errors(item, schema["items"], root, f"{at}[{i}]")
    if isinstance(instance, dict):
        properties = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in instance:
                found.append(f"{at}: missing required {key!r}")
        for key, value in instance.items():
            if key in properties:
                found += errors(value, properties[key], root, f"{at}.{key}")
            elif "additionalProperties" in schema:
                found += errors(
                    value, schema["additionalProperties"], root, f"{at}.{key}"
                )
    return found


def _resolve(root: Any, ref: str) -> Any:
    if not ref.startswith("#/"):
        raise ValueError(f"unsupported $ref {ref!r}")
    node = root
    for part in ref[2:].split("/"):
        node = node[part]
    return node


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _type_ok(value: Any, expected: str | list[str]) -> bool:
    if isinstance(expected, list):
        return any(_type_ok(value, t) for t in expected)
    return {
        "object": lambda v: isinstance(v, dict),
        "array": lambda v: isinstance(v, list),
        "string": lambda v: isinstance(v, str),
        "boolean": lambda v: isinstance(v, bool),
        "null": lambda v: v is None,
        "number": _is_number,
        "integer": lambda v: _is_number(v) and float(v).is_integer(),
    }[expected](value)


def _equal(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return a == b


def check_line(line: dict[str, Any], paths: dict[str, str], spec: Any) -> list[str]:
    """Check one stdout line of an engine against the protocol file.

    *paths* maps request ids to procedure paths, so a reply's value can be
    checked against the output schema of its procedure.
    """
    if "event" in line and "id" not in line:
        schema = spec["events"].get(line["event"])
        if schema is None:
            return [f"unknown event {line['event']!r}"]
        return errors(line.get("payload"), schema)
    if line.get("ok") is True:
        found = errors(line, spec["frames"]["okReply"])
        path = paths.get(line["id"])
        if path == "engine.hello":
            return found + errors(line["value"], spec["hello"]["output"])
        if path in spec["procedures"]:
            found += errors(line["value"], spec["procedures"][path]["output"])
        return found
    return errors(line, spec["frames"]["errorReply"])


def undeclared_keys(
    instance: Any, schema: Any, root: Any = None, at: str = "$"
) -> set[str]:
    """Return the object keys in *instance* that *schema* does not declare.

    A key is declared when a ``properties`` entry or an ``additionalProperties``
    schema covers it. Under ``anyOf`` or ``oneOf`` a key counts as declared
    when any branch declares it.
    """
    root = schema if root is None else root
    if not isinstance(schema, dict):
        return set()
    if "$ref" in schema:
        return undeclared_keys(instance, _resolve(root, schema["$ref"]), root, at)
    branches = [
        b
        for b in schema.get("anyOf", []) + schema.get("oneOf", [])
        if not isinstance(b, dict) or "type" not in b or _type_ok(instance, b["type"])
    ]
    if branches:
        found = [undeclared_keys(instance, b, root, at) for b in branches]
        return set.intersection(*found)
    found_keys: set[str] = set()
    if isinstance(instance, dict) and (
        "properties" in schema or schema.get("type") == "object"
    ):
        properties = schema.get("properties", {})
        extra = schema.get("additionalProperties")
        for key, value in instance.items():
            if key in properties:
                found_keys |= undeclared_keys(
                    value, properties[key], root, f"{at}.{key}"
                )
            elif extra is not None and extra is not False:
                found_keys |= undeclared_keys(value, extra, root, f"{at}.{key}")
            else:
                found_keys.add(f"{at}.{key}")
    if isinstance(instance, list) and "items" in schema:
        for i, item in enumerate(instance):
            found_keys |= undeclared_keys(item, schema["items"], root, f"{at}[{i}]")
    return found_keys
