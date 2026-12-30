"""Two writers on one model: revisions and the stale-write refusal."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ionforge.desktop import (
    ConflictError,
    EngineCallError,
    InvalidError,
    Model,
    ModelWithCounts,
    RevisionConflict,
)
from ionforge.desktop import _generated as gen

from .conftest import StartFake, transcript_errors
from .schema_check import load_protocol

TEMPLATE = "template-einzel"
FOCUS = "Focus Electrode"
EXIT = "Exit Electrode"


def _model(engine: Any) -> Model:
    project = engine.projects.create(name="Scripts")
    return engine.models.copy(template_id=TEMPLATE, project_id=project.id, name="E")


def _voltage(engine: Any, model_id: str, name: str) -> float | None:
    geometry = engine.models.get_geometry(model_id).geometry
    return next(e.voltage_v for e in geometry.electrodes if e.name == name)


def _requests(transcript: Path, path: str) -> list[dict[str, Any]]:
    lines = transcript.read_text(encoding="utf-8").splitlines()
    entries = [json.loads(line) for line in lines]
    return [
        e["in"].get("input", {})
        for e in entries
        if "in" in e and e["in"].get("path") == path
    ]


def _run_count(engine: Any, model_id: str) -> int:
    return engine.runs.list(model_id=model_id).total


def _assert_revision_conflict(error: RevisionConflict, procedure: str) -> None:
    assert isinstance(error, ConflictError)
    assert error.code == "conflict"
    assert error.reason == "model.revision_conflict"
    assert error.procedure == procedure
    assert error.matches("model") and error.matches("model.revision_conflict")
    assert not error.matches("model.rev")
    assert str(error).startswith(f"{procedure}: ")
    assert str(error).endswith("[model.revision_conflict]")


def test_the_protocol_has_model_revisions() -> None:
    procedures = load_protocol()["procedures"]
    update = procedures["models.update"]
    assert update["input"]["properties"]["expected_revision"] == {"type": "string"}
    assert "expected_revision" not in update["input"]["required"]
    assert "revision" in update["output"]["required"]
    for name in ("models.get", "models.get_geometry", "models.set_geometry"):
        assert "revision" in procedures[name]["output"]["required"], name
    assert "revision" in procedures["models.set_voltage"]["output"]["required"]
    for name in (
        "models.set_params",
        "models.set_geometry",
        "models.copy_run_inputs",
        "models.import_geometry",
    ):
        assert "expected_revision" in procedures[name]["input"]["required"], name
    for name in ("models.set_voltage", "runs.start", "models.check"):
        schema = procedures[name]["input"]
        assert "expected_revision" in schema["properties"], name
        assert "expected_revision" not in schema["required"], name
    assert not [name for name in procedures if name.startswith("geometries.")]


def test_the_revision_fields_are_generated() -> None:
    assert "revision" in gen.ModelsGetOutput.model_fields
    assert "revision" in gen.ModelsGetGeometryOutput.model_fields
    assert "revision" in gen.ModelsSetVoltageOutput.model_fields
    for input_model in (
        gen.ModelsUpdateInput,
        gen.ModelsSetParamsInput,
        gen.ModelsSetGeometryInput,
        gen.ModelsSetVoltageInput,
        gen.ModelsCopyRunInputsInput,
        gen.ModelsImportGeometryInput,
        gen.ModelsCheckInput,
        gen.RunsStartInput,
    ):
        assert "expected_revision" in input_model.model_fields, input_model.__name__
    assert not [name for name in vars(gen) if name.startswith("Geometries")]


def test_the_geometry_belongs_to_the_model(start_fake: StartFake) -> None:
    engine = start_fake()
    assert not hasattr(engine, "geometries")
    model = _model(engine)
    read = engine.models.get_geometry(model.id)
    assert read.revision == model.revision
    assert _voltage(engine, model.id, FOCUS) is not None


def test_every_model_reply_has_a_revision(start_fake: StartFake) -> None:
    engine = start_fake()
    model = _model(engine)
    got = engine.models.get(model.id)
    assert isinstance(got, ModelWithCounts)
    assert model.revision and got.revision == model.revision
    listed = engine.models.list(project_id=model.project_id).items
    assert [m.revision for m in listed] == [model.revision]
    renamed = model.update(name="E2")
    assert renamed.revision != model.revision
    assert engine.models.get(model.id).revision == renamed.revision


def test_a_voltage_changes_the_model_revision(start_fake: StartFake) -> None:
    engine = start_fake()
    model = _model(engine)
    before = model.revision
    reply = model.set_voltage(FOCUS, -2500.0)
    assert reply.revision != before
    assert model.revision == reply.revision
    assert engine.models.get(model.id).revision == reply.revision
    assert engine.models.get_geometry(model.id).revision == reply.revision
    assert _voltage(engine, model.id, FOCUS) == -2500.0


def test_model_update_sends_the_revision_it_read(
    start_fake: StartFake, transcript: Path
) -> None:
    engine = start_fake()
    model = _model(engine)
    fresh = engine.models.get(model.id)
    fresh.update(name="E3")
    [sent] = _requests(transcript, "models.update")
    assert sent["id"] == model.id
    assert sent["name"] == "E3"
    assert sent["expected_revision"] == fresh.revision
    assert transcript_errors(transcript) == []


def test_model_update_sends_only_the_arguments_given(
    start_fake: StartFake, transcript: Path
) -> None:
    engine = start_fake()
    model = _model(engine)
    fresh = engine.models.get(model.id)
    fresh.update(name="E3")
    assert _requests(transcript, "models.update") == [
        {"id": model.id, "name": "E3", "expected_revision": fresh.revision}
    ]


def test_models_update_sends_only_the_arguments_given(
    start_fake: StartFake, transcript: Path
) -> None:
    engine = start_fake()
    model = _model(engine)
    engine.models.update(model.id, name="E4")
    engine.models.update(model.id, description=None)
    assert _requests(transcript, "models.update") == [
        {"id": model.id, "name": "E4"},
        {"id": model.id, "description": None},
    ]


def test_a_stale_model_write_is_refused_and_saves_nothing(
    start_fake: StartFake,
) -> None:
    engine = start_fake()
    mine = _model(engine)
    theirs = engine.models.get(mine.id)
    theirs.update(description="changed by the other writer")

    with pytest.raises(RevisionConflict) as info:
        mine.update(name="mine")
    error = info.value
    _assert_revision_conflict(error, "models.update")
    assert error.path == "expected_revision"
    stored = engine.models.get(mine.id)
    assert stored.name == "E"
    assert stored.description == "changed by the other writer"

    again = stored.update(name="mine")
    assert again.name == "mine"
    assert again.description == "changed by the other writer"


def test_force_writes_without_the_revision_check(
    start_fake: StartFake, transcript: Path
) -> None:
    engine = start_fake()
    mine = _model(engine)
    engine.models.get(mine.id).update(description="other")
    forced = mine.update(name="mine", force=True)
    assert forced.name == "mine"
    assert forced.description == "other"
    assert "expected_revision" not in _requests(transcript, "models.update")[-1]


def test_models_update_sends_a_revision_only_when_given(
    start_fake: StartFake, transcript: Path
) -> None:
    engine = start_fake()
    model = _model(engine)
    engine.models.update(model.id, description="other")
    assert engine.models.update(model.id, name="last write wins").name == (
        "last write wins"
    )
    with pytest.raises(RevisionConflict):
        engine.models.update(model.id, name="x", expected_revision=model.revision)
    assert engine.models.get(model.id).name == "last write wins"
    current = engine.models.get(model.id).revision
    assert engine.models.update(model.id, name="y", expected_revision=current)
    sent = _requests(transcript, "models.update")
    assert [r.get("expected_revision") for r in sent] == [
        None,
        None,
        model.revision,
        current,
    ]


def test_update_params_is_a_patch_and_set_params_a_replacement(
    start_fake: StartFake,
) -> None:
    engine = start_fake()
    model = _model(engine)
    initial = model.set_params(
        {
            "solver": {"kind": "fd"},
            "integrator": {"max_time_s": 1e-6, "max_steps": 100},
        }
    )
    stored = engine.models.get(model.id).params
    assert stored["solver"]["kind"] == "fd"
    assert stored["integrator"]["max_steps"] == 100

    initial.update(params={"integrator": {"max_time_s": 2e-6}})
    patched = engine.models.get(model.id).params
    assert patched["solver"]["kind"] == "fd"
    assert patched["integrator"]["max_time_s"] == 2e-6
    assert patched["integrator"]["max_steps"] == 100

    current = engine.models.get(model.id)
    current.set_params({"integrator": {"max_steps": 20}})
    replaced = engine.models.get(model.id).params
    assert replaced["integrator"]["max_steps"] == 20
    assert "max_time_s" not in replaced["integrator"]
    assert "solver" not in replaced


def test_set_params_always_sends_the_revision(
    start_fake: StartFake, transcript: Path
) -> None:
    engine = start_fake()
    model = _model(engine)
    engine.models.update(model.id, name="other writer")
    with pytest.raises(RevisionConflict) as info:
        model.set_params({"integrator": {"max_steps": 20}})
    _assert_revision_conflict(info.value, "models.set_params")
    stored = engine.models.get(model.id)
    assert stored.params == model.params
    current = stored.revision
    engine.models.set_params(
        model.id, params={"integrator": {"max_steps": 20}}, expected_revision=current
    )
    assert engine.models.get(model.id).params == {"integrator": {"max_steps": 20}}
    sent = _requests(transcript, "models.set_params")
    assert [r["expected_revision"] for r in sent] == [model.revision, current]


def test_a_stale_geometry_write_is_refused(start_fake: StartFake) -> None:
    engine = start_fake()
    model = _model(engine)
    read = engine.models.get_geometry(model.id)
    engine.models.set_voltage(model.id, electrode_name=FOCUS, voltage_v=-100.0)
    with pytest.raises(RevisionConflict) as info:
        model.set_geometry(read.geometry)
    _assert_revision_conflict(info.value, "models.set_geometry")
    assert _voltage(engine, model.id, FOCUS) == -100.0

    fresh = engine.models.get(model.id)
    saved = fresh.set_geometry(read.geometry)
    assert saved.revision != fresh.revision
    assert read.geometry is not None
    original = next(e.voltage_v for e in read.geometry.electrodes if e.name == FOCUS)
    assert _voltage(engine, model.id, FOCUS) == original


def test_two_voltages_through_one_snapshot_both_save(
    start_fake: StartFake, transcript: Path
) -> None:
    engine = start_fake()
    model = _model(engine)
    start = model.revision
    first = model.set_voltage(FOCUS, -2500.0)
    second = model.set_voltage(EXIT, 10.0)
    assert second.revision != first.revision
    assert model.revision == second.revision
    assert engine.models.get(model.id).revision == second.revision
    assert _voltage(engine, model.id, FOCUS) == -2500.0
    assert _voltage(engine, model.id, EXIT) == 10.0
    sent = _requests(transcript, "models.set_voltage")
    assert sent == [
        {
            "id": model.id,
            "electrode_name": FOCUS,
            "voltage_v": -2500.0,
            "expected_revision": start,
        },
        {
            "id": model.id,
            "electrode_name": EXIT,
            "voltage_v": 10.0,
            "expected_revision": first.revision,
        },
    ]


def test_set_voltage_refuses_a_write_between_its_read_and_its_save(
    start_fake: StartFake,
) -> None:
    engine = start_fake()
    model = _model(engine)
    other = engine.models.get(model.id)
    other.set_voltage(EXIT, 42.0)

    with pytest.raises(RevisionConflict) as info:
        model.set_voltage(FOCUS, -2500.0)
    _assert_revision_conflict(info.value, "models.set_voltage")
    assert _voltage(engine, model.id, FOCUS) != -2500.0
    assert _voltage(engine, model.id, EXIT) == 42.0

    fresh = engine.models.get(model.id)
    fresh.set_voltage(FOCUS, -2500.0)
    assert _voltage(engine, model.id, FOCUS) == -2500.0


def test_set_voltage_with_force_overwrites(
    start_fake: StartFake, transcript: Path
) -> None:
    engine = start_fake()
    model = _model(engine)
    engine.models.update(model.id, name="renamed")
    engine.models.set_voltage(model.id, electrode_name=FOCUS, voltage_v=7.0)
    reply = model.set_voltage(FOCUS, -2500.0, force=True)
    assert model.revision == reply.revision
    assert _voltage(engine, model.id, FOCUS) == -2500.0
    assert "expected_revision" not in _requests(transcript, "models.set_voltage")[-1]


def test_a_stale_run_start_starts_no_run(
    start_fake: StartFake, transcript: Path
) -> None:
    engine = start_fake()
    model = _model(engine)
    engine.models.update(model.id, name="other writer")
    with pytest.raises(RevisionConflict) as info:
        model.run(expected_revision=model.revision)
    _assert_revision_conflict(info.value, "runs.start")
    assert info.value.path == "expected_revision"
    assert _run_count(engine, model.id) == 0

    fresh = engine.models.get(model.id)
    run = fresh.run(expected_revision=fresh.revision)
    assert run.model_id == model.id
    assert _run_count(engine, model.id) == 1
    sent = _requests(transcript, "runs.start")
    assert [r["expected_revision"] for r in sent] == [model.revision, fresh.revision]
    run.wait(timeout=20)


def test_a_run_without_a_revision_sends_none(
    start_fake: StartFake, transcript: Path
) -> None:
    engine = start_fake()
    model = _model(engine)
    engine.models.update(model.id, name="other writer")
    model.run().wait(timeout=20)
    assert "expected_revision" not in _requests(transcript, "runs.start")[0]


def test_a_stale_check_answers_with_the_refusal(
    start_fake: StartFake, transcript: Path
) -> None:
    engine = start_fake()
    model = _model(engine)
    engine.models.update(model.id, name="other writer")
    refusal = model.check(expected_revision=model.revision).refusal
    assert refusal is not None
    assert refusal.code == "conflict"
    assert refusal.reason == "model.revision_conflict"
    assert refusal.path == "expected_revision"
    fresh = engine.models.get(model.id)
    assert fresh.check(expected_revision=fresh.revision).refusal is None
    sent = _requests(transcript, "models.check")
    assert [r["expected_revision"] for r in sent] == [model.revision, fresh.revision]


def test_copy_run_inputs_refuses_a_stale_revision(start_fake: StartFake) -> None:
    engine = start_fake()
    model = _model(engine)
    run = model.run().wait(timeout=20)
    model.set_voltage(FOCUS, -1.0)
    stale = engine.models.get(model.id).revision
    engine.models.update(model.id, name="other writer")
    with pytest.raises(RevisionConflict) as info:
        engine.models.copy_run_inputs(model.id, run.id, expected_revision=stale)
    _assert_revision_conflict(info.value, "models.copy_run_inputs")
    assert _voltage(engine, model.id, FOCUS) == -1.0

    current = engine.models.get(model.id).revision
    copied = engine.models.copy_run_inputs(model.id, run.id, expected_revision=current)
    assert copied.revision != current
    assert _voltage(engine, model.id, FOCUS) != -1.0


def test_import_geometry_refuses_a_stale_revision(
    start_fake: StartFake, tmp_path: Path, transcript: Path
) -> None:
    engine = start_fake()
    model = _model(engine)
    before = engine.models.get_geometry(model.id)
    stale = model.revision
    engine.models.update(model.id, name="other writer")
    source = tmp_path / "lens.dxf"
    source.write_text("0\nEOF\n", encoding="utf-8")
    with pytest.raises(RevisionConflict) as info:
        engine.models.import_geometry(model.id, source, expected_revision=stale)
    _assert_revision_conflict(info.value, "models.import_geometry")
    after = engine.models.get_geometry(model.id)
    assert after.geometry == before.geometry
    assert _requests(transcript, "models.import_geometry") == [
        {"id": model.id, "path": str(source), "expected_revision": stale}
    ]


@pytest.mark.parametrize(
    ("code", "reason", "cls"),
    [
        ("conflict", "model.revision_conflict", RevisionConflict),
        (
            "conflict",
            "model.revision_conflict.changed_during_start",
            RevisionConflict,
        ),
        ("conflict", "model.revision", ConflictError),
        ("conflict", "run.wrong_state", ConflictError),
        ("invalid", "model.revision_conflict", InvalidError),
    ],
)
def test_only_a_revision_conflict_is_a_revision_conflict(
    start_fake: StartFake, code: str, reason: str, cls: type[EngineCallError]
) -> None:
    engine = start_fake()
    message = "The model was changed by another writer since it was read."
    with pytest.raises(EngineCallError) as info:
        engine.call("fake.error", {"code": code, "reason": reason, "message": message})
    assert type(info.value) is cls
    assert info.value.reason == reason
    assert info.value.message == message
