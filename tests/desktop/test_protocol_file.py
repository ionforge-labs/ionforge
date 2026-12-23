"""The generated code and the SDK's tables agree with the vendored protocol file."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import re
import subprocess
import sys
import typing
from pathlib import Path

import pytest

from ionforge.desktop import _generated as gen
from ionforge.desktop._exceptions import ERROR_CLASSES, UNMAPPED_CODES
from ionforge.desktop._handles import ACTIVE_STATUSES

from .schema_check import KNOWN_KEYWORDS, PROTOCOL_FILE, errors, load_protocol

ROOT = Path(__file__).resolve().parents[2]


def test_generated_module_matches_the_vendored_file_hash() -> None:
    digest = hashlib.sha256(PROTOCOL_FILE.read_bytes()).hexdigest()
    assert digest == gen.PROTOCOL_SHA256, "run `just engine-codegen`"


@pytest.mark.skipif(
    importlib.util.find_spec("datamodel_code_generator") is None,
    reason="needs the dev extra",
)
def test_generated_module_is_fresh(tmp_path: Path) -> None:
    out = tmp_path / "_generated.py"
    subprocess.run(
        [sys.executable, str(ROOT / "scripts/generate_engine_types.py"), str(out)],
        check=True,
        capture_output=True,
        cwd=ROOT,
    )
    current = (ROOT / "src/ionforge/desktop/_generated.py").read_text("utf-8")
    assert out.read_text("utf-8") == current, "run `just engine-codegen`"


def test_registry_covers_every_procedure_and_event() -> None:
    spec = load_protocol()
    assert spec["protocol"] == gen.PROTOCOL
    assert set(gen.PROCEDURES) == set(spec["procedures"])
    assert set(gen.EVENTS) == set(spec["events"])
    assert spec["hello"]["path"] == "engine.hello"


def test_every_error_code_has_a_decision() -> None:
    spec = load_protocol()
    assert spec["errorCodes"] == gen.ERROR_CODES
    assert set(ERROR_CLASSES) | UNMAPPED_CODES == set(spec["errorCodes"])
    assert not set(ERROR_CLASSES) & UNMAPPED_CODES


def test_exit_codes_come_from_the_file() -> None:
    assert load_protocol()["exitCodes"] == gen.EXIT_CODES


def test_active_statuses_are_run_statuses() -> None:
    statuses = set(typing.get_args(gen.RunsListStatus))
    assert statuses > ACTIVE_STATUSES
    assert "completed" in statuses - ACTIVE_STATUSES


def test_every_path_the_resources_use_exists() -> None:
    import ionforge.desktop._resources as resources

    source = Path(resources.__file__).read_text("utf-8")
    used = re.findall(
        r'_(?:invoke|parse|page|bound_page)\(\s*(?:self\._engine,\s*)?"([^"]+)"',
        source,
    )
    assert len(set(used)) > 25
    assert set(used) <= set(gen.PROCEDURES)


def test_schema_checker_rejects_bad_values() -> None:
    schema = load_protocol()["procedures"]["runs.get"]["output"]
    assert errors({"id": "r"}, schema)
    assert errors("text", {"type": "integer"})
    assert errors(True, {"type": "integer"})
    assert not errors(3, {"type": "integer"})
    assert errors("b", {"oneOf": [{"const": "a"}, {"const": "c"}]})
    assert errors([1, 2], {"type": "array", "minItems": 3})


def test_every_schema_uses_only_supported_keywords() -> None:
    spec = load_protocol()
    schemas = [spec["hello"]["output"], spec["frames"]["errorReply"]]
    schemas += list(spec["events"].values())
    for io in spec["procedures"].values():
        schemas += [io["input"], io["output"]]
    for schema in schemas:
        for node in _schema_nodes(schema):
            assert set(node) <= KNOWN_KEYWORDS, set(node) - KNOWN_KEYWORDS


def _schema_nodes(schema: object) -> list[dict]:
    if not isinstance(schema, dict):
        return []
    nodes = [schema]
    for key in ("properties", "$defs"):
        for child in schema.get(key, {}).values():
            nodes += _schema_nodes(child)
    for key in ("items", "additionalProperties"):
        nodes += _schema_nodes(schema.get(key))
    for key in ("oneOf", "anyOf"):
        for child in schema.get(key, []):
            nodes += _schema_nodes(child)
    return nodes


_GENERATED_MODULES = {
    "ionforge.desktop._generated",
    "ionforge.desktop.types",
}


def _dotted(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return None if base is None else f"{base}.{node.attr}"
    return None


def _absolute_module(node: ast.ImportFrom) -> str:
    if node.level == 0:
        return node.module or ""
    parts = ["ionforge", "desktop"]
    base = parts[: len(parts) - (node.level - 1)]
    return ".".join(base + ([node.module] if node.module else []))


def generated_names_used(source: str) -> set[str]:
    """Every name that *source* takes from the generated module."""
    tree = ast.parse(source)
    aliases: set[str] = set()
    used: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = _absolute_module(node)
            for item in node.names:
                if module in _GENERATED_MODULES:
                    used.add(item.name)
                elif f"{module}.{item.name}" in _GENERATED_MODULES:
                    aliases.add(item.asname or item.name)
        elif isinstance(node, ast.Import):
            for item in node.names:
                if item.name in _GENERATED_MODULES:
                    aliases.add(item.asname or item.name)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and _dotted(node.value) in aliases:
            used.add(node.attr)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) >= 2
            and _dotted(node.args[0]) in aliases
        ):
            name = node.args[1]
            used.add(name.value if isinstance(name, ast.Constant) else "<dynamic>")
    return used


def _definition_names(names: set[str]) -> set[str]:
    stems = {
        "".join(p[:1].upper() + p[1:] for p in path.split("."))
        for path in gen.PROCEDURES
    }
    stems.add("EngineHello")
    allowed = {
        "PROCEDURES",
        "PROTOCOL",
        "PROTOCOL_SHA256",
        "EXIT_CODES",
        "EVENTS",
        "ERROR_CODES",
    }
    return {
        name
        for name in names
        if name not in allowed and not any(name.startswith(s) for s in stems)
    }


def test_hand_written_code_imports_only_path_derived_names() -> None:
    desktop = ROOT / "src/ionforge/desktop"
    for module in desktop.glob("*.py"):
        if module.name in ("_generated.py", "types.py"):
            continue
        used = generated_names_used(module.read_text("utf-8"))
        assert not _definition_names(used), module.name


@pytest.mark.parametrize(
    "source",
    [
        "from ._generated import Hello",
        "from ionforge.desktop._generated import Hello",
        "from ionforge.desktop.types import Hello",
        "from .types import *",
        "from . import _generated as g\ng.Hello",
        "from . import _generated\n_generated.Hello",
        "from ionforge.desktop import _generated as anything\nanything.Hello",
        "import ionforge.desktop._generated as gen2\ngen2.Hello",
        "import ionforge.desktop._generated\nionforge.desktop._generated.Hello",
        "from . import _generated as g\ngetattr(g, 'Hello')",
        "from . import _generated as g\ngetattr(g, name)",
    ],
)
def test_the_name_guard_catches_every_import_form(source: str) -> None:
    assert _definition_names(generated_names_used(source))


def test_the_name_guard_allows_path_derived_names() -> None:
    source = (
        "from ._generated import PROCEDURES, RunsGetOutput\n"
        "from . import _generated as g\n"
        "g.ModelsRunsCreateParams\n"
    )
    used = generated_names_used(source)
    assert used == {"PROCEDURES", "RunsGetOutput", "ModelsRunsCreateParams"}
    assert not _definition_names(used)


def test_integral_floats_read_as_integers_and_integers_are_sent() -> None:
    project = gen.ProjectsGetOutput.model_validate(
        {
            "id": "p",
            "name": "n",
            "description": None,
            "createdAt": "2026-01-01T00:00:00Z",
            "updatedAt": "2026-01-01T00:00:00Z",
            "modelCount": 2.0,
            "geometryCount": 0,
        }
    )
    assert project.model_count == 2 and type(project.model_count) is int
    with pytest.raises(ValueError):
        gen.ProjectsGetOutput.model_validate(
            project.model_dump(by_alias=True) | {"modelCount": 2.5}
        )
    params = gen.ModelsRunsCreateParams.model_validate(
        {"integrator": {"max_steps": 50.0}}
    )
    wire = params.model_dump(mode="json", by_alias=True, exclude_unset=True)
    assert wire == {"integrator": {"max_steps": 50}}
    assert type(wire["integrator"]["max_steps"]) is int


def test_generated_names_do_not_shadow_the_public_api() -> None:
    import ionforge.desktop as desktop
    from ionforge.desktop import types

    handles = {"Model", "ModelWithCounts", "Run", "RunDetail", "RunListEntry"}
    handles.add("RunListItem")
    shared = (set(types.__all__) & set(desktop.__all__)) - handles
    assert shared == set()
    assert issubclass(desktop.EngineError, Exception)
    assert gen.EngineErrorBody.model_fields.keys() >= {"code", "message"}
    exceptions = {
        name
        for name in desktop.__all__
        if isinstance(getattr(desktop, name), type)
        and issubclass(getattr(desktop, name), Exception)
    }
    spec = importlib.util.spec_from_file_location(
        "generate_engine_types", ROOT / "scripts/generate_engine_types.py"
    )
    assert spec is not None and spec.loader is not None
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    reserved = generator.RESERVED_NAMES
    assert exceptions <= reserved


def _wire_name(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(part.title() for part in rest)


def _invoked_keys(function: ast.FunctionDef) -> list[tuple[str, list[str]]]:
    calls: list[tuple[str, list[str]]] = []
    for node in ast.walk(function):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "_invoke"
        ):
            continue
        path = node.args[0]
        assert isinstance(path, ast.Constant), ast.unparse(node)
        fields = node.args[1]
        if isinstance(fields, ast.Dict):
            keys = [
                _wire_name(k.value) for k in fields.keys if isinstance(k, ast.Constant)
            ]
        else:
            assert isinstance(fields, ast.Call), ast.unparse(node)
            keys = [_wire_name(k.arg or "") for k in fields.keywords]
        calls.append((str(path.value), keys))
    return calls


# Parameters that shape the call but are not input fields of the procedure.
_NOT_SENT = {"self", "timeout", "page_size"}


def test_every_resource_keyword_is_declared_by_its_procedure() -> None:
    spec = load_protocol()
    checked = 0
    for module in ("_resources.py", "_handles.py"):
        source = (ROOT / "src/ionforge/desktop" / module).read_text("utf-8")
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.FunctionDef):
                continue
            calls = _invoked_keys(node)
            if not calls:
                continue
            sent: set[str] = set()
            for path, keys in calls:
                declared = spec["procedures"][path]["input"].get("properties", {})
                for key in keys:
                    assert key in declared, f"{node.name}: {path} has no {key}"
                    checked += 1
                sent |= set(keys)
            arguments = node.args.args + node.args.kwonlyargs
            for argument in arguments:
                if argument.arg in _NOT_SENT:
                    continue
                assert _wire_name(argument.arg) in sent or argument.arg == "id", (
                    f"{module}:{node.name} takes {argument.arg} but does not send it"
                )
    assert checked > 50
