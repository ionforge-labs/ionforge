"""Resources and the model/run conveniences, against the fake engine."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from ionforge.desktop import (
    BadRequestError,
    ConflictError,
    EngineTimeout,
    Model,
    ModelWithCounts,
    NotFoundError,
    Page,
    Run,
    RunDetail,
    RunFailed,
    RunListEntry,
    RunListItem,
)
from ionforge.desktop.types import (
    BeamParams,
    GroupInput,
    ModelsRunsCreateParams,
    ProjectsCreateOutput,
    ProjectsGetOutput,
    TransmissionRule,
)
from ionforge.geometry import Geometry, RzRect

from .conftest import StartFake, transcript_errors

TEMPLATE = "template-einzel"


def _model(engine, name: str = "Einzel") -> Model:  # noqa: ANN001 - test helper
    project = engine.projects.create(name="Scripts")
    return engine.models.clone(template_id=TEMPLATE, project_id=project.id, name=name)


def test_readme_flow(start_fake: StartFake, tmp_path: Path, transcript: Path) -> None:
    engine = start_fake()
    templates = engine.models.list_templates()
    assert [t.id for t in templates] == [TEMPLATE]
    model = _model(engine)
    assert isinstance(model, Model)

    model.set_voltage("Focus Electrode", -1500.0)
    run = model.run().wait(timeout=30)
    assert isinstance(run, RunDetail)
    run.raise_for_status()
    result = run.result()
    assert result.summary["transmission"] == pytest.approx(0.82)

    exported = run.export_result_file("result", tmp_path / "result.json")
    data = (tmp_path / "result.json").read_bytes()
    assert exported.path == str(tmp_path / "result.json")
    assert exported.sha256 == hashlib.sha256(data).hexdigest()
    assert json.loads(data)["summary"]["transmission"] == pytest.approx(0.82)

    engine.close()
    assert transcript_errors(transcript) == []


def test_a_result_reads_the_detector_plane(
    start_fake: StartFake, transcript: Path
) -> None:
    engine = start_fake()
    run = _model(engine).run().wait(timeout=30)
    rule = run.result().transmission
    assert rule is not None and rule.detector_plane is not None
    assert rule.detector_plane.centre == [0.0, 0.0, 0.05]
    assert rule.detector_plane.normal == [0.0, 0.0, 1.0]
    engine.close()
    assert transcript_errors(transcript) == []


def test_a_transmission_rule_needs_its_detector_plane() -> None:
    rule = {"detector_plane_z": 0.05, "slit": None, "slit_at_last_point": False}
    with pytest.raises(ValidationError, match="detector_plane"):
        TransmissionRule.model_validate(rule)
    with pytest.raises(ValidationError, match="normal"):
        TransmissionRule.model_validate(
            rule | {"detector_plane": {"centre": [0.0, 0.0, 0.05]}}
        )


def test_a_group_can_be_transparent(start_fake: StartFake, transcript: Path) -> None:
    engine = start_fake()
    project = engine.projects.create(name="P")
    geo = Geometry(bounding_box=(0.04, 0.04, 0.06), symmetry="axisymmetric")
    geo.add(RzRect(r=(0.0, 0.015), z=(0.0, 0.0001), voltage=0.0, name="grid"))
    data = geo.to_serialized_geometry().model_dump(mode="json", by_alias=True)
    data["groups"][0]["transparent"] = True
    created = engine.geometries.create(
        project_id=project.id, name="grid", geometry_data=data
    )
    stored = engine.geometries.get(created.id)
    assert stored.geometry_data is not None
    assert [g.transparent for g in stored.geometry_data.groups] == [True]
    with pytest.raises(ValidationError, match="Transparent"):
        GroupInput.model_validate(data["groups"][0] | {"Transparent": True})
    engine.close()
    assert transcript_errors(transcript) == []


def test_projects_crud(start_fake: StartFake) -> None:
    engine = start_fake()
    created = engine.projects.create(name="A", description="first")
    assert isinstance(created, ProjectsCreateOutput)
    engine.projects.create(name="B")
    page = engine.projects.list(limit=1)
    assert isinstance(page, Page)
    assert page.total == 2 and len(page) == 1
    assert [p.name for p in engine.projects.list_autopaginate(page_size=1)] == [
        "B",
        "A",
    ]
    detail = engine.projects.get(created.id)
    assert isinstance(detail, ProjectsGetOutput)
    assert detail.model_count == 0
    assert engine.projects.update(created.id, name="A2").name == "A2"
    assert engine.projects.delete(created.id) is None
    with pytest.raises(NotFoundError):
        engine.projects.get(created.id)


def test_unknown_reply_fields_are_kept(start_fake: StartFake) -> None:
    engine = start_fake()
    project = engine.projects.create(name="P")
    geometry = engine.geometries.list(project_id=project.id)
    model = _model(engine)
    meta = engine.geometries.get(model.geometry_id or "", include_data=False)
    assert meta.geometry_data is None
    assert meta.model_extra == {"futureField": "ignored by older SDKs"}
    assert isinstance(geometry, Page)


@pytest.mark.parametrize(
    ("params", "key"),
    [
        ({"beam": {"E_nominal": 250.0}}, "E_nominal"),
        ({"beam": {"n_particle": 5}}, "n_particle"),
        ({"ensemble": {"exit_plane": "y_cross_zero"}}, "exit_plane"),
        (
            {
                "callbacks": {
                    "rf_drives": [
                        {
                            "electrode": "Focus Electrode",
                            "dc_offset_v": 0.0,
                            "amplitude_v": 1.0,
                            "freq_hz": 1e5,
                            "omega": 6.28e5,
                        }
                    ]
                }
            },
            "omega",
        ),
        (
            {
                "magneticField": {
                    "coils": [
                        {
                            "type": "helmholtz",
                            "centre": [0.0, 0.0, 0.0],
                            "axis": [0.0, 0.0, 1.0],
                            "radius": 0.01,
                            "current_a": 1.0,
                            "spacing": 0.01,
                            "N": 50,
                        }
                    ]
                }
            },
            "N",
        ),
        ({"beams": {}}, "beams"),
    ],
)
def test_params_models_refuse_an_unknown_key(params: dict, key: str) -> None:
    with pytest.raises(ValidationError, match=key):
        ModelsRunsCreateParams.model_validate(params)


def test_a_params_model_refuses_an_unknown_keyword() -> None:
    with pytest.raises(ValidationError, match="E_nominal"):
        BeamParams(E_nominal=250.0)
    assert BeamParams(energy_ev=250.0).energy_ev == 250.0


def test_geometry_from_the_builder(start_fake: StartFake) -> None:
    engine = start_fake()
    project = engine.projects.create(name="P")
    geo = Geometry(bounding_box=(0.04, 0.04, 0.06), symmetry="axisymmetric")
    for name, z0, volts in [("in", -0.011, 0.0), ("mid", -0.003, -700.0)]:
        geo.add(RzRect(r=(0.005, 0.015), z=(z0, z0 + 0.005), voltage=volts, name=name))
    created = engine.geometries.create(
        project_id=project.id, name="lens", geometry_data=geo
    )
    assert created.group_count == 2
    stored = engine.geometries.get(created.id)
    assert stored.geometry_data is not None
    assert {g.name for g in stored.geometry_data.groups} == {"in", "mid"}
    renamed = engine.geometries.update(created.id, name="lens 2")
    assert renamed.name == "lens 2"
    engine.geometries.delete(created.id)
    with pytest.raises(NotFoundError):
        engine.geometries.get(created.id)


def test_set_voltage_changes_the_group(start_fake: StartFake) -> None:
    engine = start_fake()
    model = _model(engine)
    model.set_voltage("Focus Electrode", -2500.0)
    model.set_voltage("g-entry", None)
    geometry = engine.geometries.get(model.geometry_id or "")
    assert geometry.geometry_data is not None
    voltages = {g.name: g.voltage for g in geometry.geometry_data.groups}
    assert voltages == {
        "Entry Electrode": None,
        "Focus Electrode": -2500.0,
        "Exit Electrode": 0.0,
    }
    with pytest.raises(KeyError, match="Focus Electrode"):
        model.set_voltage("nope", 1.0)


def test_model_crud_and_params(start_fake: StartFake) -> None:
    engine = start_fake()
    project = engine.projects.create(name="P")
    model = engine.models.create(
        project_id=project.id,
        name="M",
        params=ModelsRunsCreateParams.model_validate({"beam": {"energy_ev": 250.0}}),
    )
    assert model.params == {"beam": {"energy_ev": 250.0}}
    updated = engine.models.update(model.id, params={"beam": {"n_particles": 10}})
    assert updated.params == {"beam": {"n_particles": 10}}
    got = engine.models.get(model.id)
    assert isinstance(got, ModelWithCounts)
    assert got.run_count == 0
    assert [m.id for m in engine.models.list(project_id=project.id)] == [model.id]
    engine.models.delete(model.id)
    with pytest.raises(NotFoundError):
        engine.models.get(model.id)


def test_inputs_are_checked_against_the_schema(start_fake: StartFake) -> None:
    engine = start_fake()
    with pytest.raises(ValueError, match="name"):
        engine.projects.create(name="")
    with pytest.raises(ValueError):
        engine.projects.list(limit=500)


def test_run_wait_wakes_on_events(start_fake: StartFake) -> None:
    engine = start_fake("run-seconds=0.5")
    model = _model(engine)
    run = model.run()
    assert isinstance(run, Run)
    started = time.monotonic()
    done = run.wait(timeout=30, poll_interval=60)
    assert time.monotonic() - started < 10
    assert done.status == "completed"
    stats = engine.call("fake.stats")
    assert stats["runs.get"] <= 4


def test_run_wait_falls_back_to_polling(start_fake: StartFake) -> None:
    engine = start_fake("no-events", "run-seconds=0.3")
    model = _model(engine)
    done = model.run().wait(timeout=30, poll_interval=0.2)
    assert done.status == "completed"
    assert not [e for e in engine.events if e.name == "run://updated"]
    stats = engine.call("fake.stats")
    assert 2 <= stats["runs.get"] <= 40


def test_run_wait_timeout(start_fake: StartFake) -> None:
    engine = start_fake("run-seconds=30")
    run = _model(engine).run()
    with pytest.raises(EngineTimeout, match="still"):
        run.wait(timeout=0.3, poll_interval=0.1)
    run.cancel()


def test_cancel(start_fake: StartFake) -> None:
    engine = start_fake("run-seconds=30")
    run = _model(engine).run()
    cancelled = run.cancel()
    assert cancelled.status == "cancelled"
    final = run.wait(timeout=10)
    assert final.status == "cancelled"
    with pytest.raises(RunFailed, match="cancelled"):
        final.raise_for_status()
    with pytest.raises(RunFailed):
        final.result()


def test_failed_run_reports_its_error_message(start_fake: StartFake) -> None:
    engine = start_fake("run-fails")
    final = _model(engine).run().wait(timeout=30)
    assert final.status == "failed"
    with pytest.raises(RunFailed) as info:
        final.raise_for_status()
    assert info.value.error_message == "the beam left the domain"
    assert info.value.status == "failed"


def test_run_lists_return_runs_with_methods(start_fake: StartFake) -> None:
    engine = start_fake()
    model = _model(engine)
    model.run().wait(timeout=30)
    entries = engine.runs.list()
    assert isinstance(entries.items[0], RunListEntry)
    assert entries.items[0].transmission is not None
    items = engine.models.runs(model.id).list()
    assert isinstance(items.items[0], RunListItem)
    assert items.items[0].result().summary["n_launched"] == 50
    assert [r.id for r in engine.runs.list_autopaginate(page_size=1)] == [
        entries.items[0].id
    ]


def test_run_notes_files_and_delete(start_fake: StartFake, tmp_path: Path) -> None:
    engine = start_fake()
    run = _model(engine).run().wait(timeout=30)
    assert engine.runs.set_note(run.id, "baseline").note == "baseline"
    assert engine.runs.set_note(run.id, None).note is None
    files = run.result_files()
    assert [f.name for f in files] == ["result", "field"]
    assert files[1].size_bytes is None and files[1].sha256 is None

    target = tmp_path / "field.npz"
    run.export_result_file("field", target)
    with pytest.raises(ConflictError) as info:
        run.export_result_file("field", target)
    assert info.value.data == {"fileTaken": True}
    run.export_result_file("field", target, overwrite=True)

    engine.runs.delete_files(run.id)
    with pytest.raises(NotFoundError):
        engine.runs.result_files(run.id)
    engine.runs.delete(run.id)
    with pytest.raises(NotFoundError):
        engine.runs.get(run.id)


def test_relative_paths_are_made_absolute(
    start_fake: StartFake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = start_fake()
    run = _model(engine).run().wait(timeout=30)
    monkeypatch.chdir(tmp_path)
    exported = run.export_result_file("result", "relative.json")
    assert exported.path == str(tmp_path / "relative.json")


def test_export_errors_map_to_exceptions(start_fake: StartFake, tmp_path: Path) -> None:
    engine = start_fake()
    run = _model(engine).run().wait(timeout=30)
    with pytest.raises(BadRequestError):
        run.export_result_file("result", tmp_path / "missing" / "x.json")


def test_export_and_import_a_model(start_fake: StartFake, tmp_path: Path) -> None:
    engine = start_fake()
    model = _model(engine, name="Exported")
    bundle = model.export(tmp_path / "lens.ionforge")
    assert Path(bundle.path).is_file()
    assert bundle.size_bytes > 0
    with pytest.raises(ConflictError):
        model.export(tmp_path / "lens.ionforge")
    other = engine.projects.create(name="Other")
    imported = engine.import_model(tmp_path / "lens.ionforge", project_id=other.id)
    assert isinstance(imported, ModelWithCounts)
    assert imported.name == "Exported"
    assert imported.project_id == other.id
    assert imported.id != model.id


def test_events_are_typed(start_fake: StartFake) -> None:
    engine = start_fake()
    run = _model(engine).run().wait(timeout=30)
    names = [e.name for e in engine.events]
    assert {"solver://started", "solver://exited", "run://updated"} <= set(names)
    exited = next(e for e in engine.events if e.name == "solver://exited")
    assert exited.payload.run_id == run.id
    assert exited.payload.outcome == "succeeded"


def test_params_read_from_the_engine_round_trip(start_fake: StartFake) -> None:
    engine = start_fake()
    model = _model(engine)
    fetched = engine.models.get(model.id)
    updated = engine.models.update(model.id, params=fetched.params)
    assert updated.params == fetched.params
    run = engine.models.runs(model.id).create(params=fetched.params)
    assert run.wait(timeout=30).status == "completed"


def test_keys_outside_the_protocol_are_not_sent(start_fake: StartFake) -> None:
    engine = start_fake()
    model = _model(engine)
    before = engine.call("fake.stats").get("models.update", 0)
    with pytest.raises(ValueError, match="not_a_protocol_key"):
        engine.models.update(model.id, params={"beam": {"not_a_protocol_key": 1}})
    with pytest.raises(TypeError):
        engine.models.update(model.id, not_a_protocol_key=1)  # type: ignore[call-arg]  # wrong on purpose
    assert engine.call("fake.stats").get("models.update", 0) == before
    raw = {"id": model.id, "params": {"beam": {"not_a_protocol_key": 1}}}
    with pytest.raises(BadRequestError, match="not_a_protocol_key"):
        engine.call("models.update", raw)


def test_built_in_templates_are_read_only(start_fake: StartFake) -> None:
    engine = start_fake()
    template = engine.models.list_templates()[0]
    with pytest.raises(BadRequestError, match="clone"):
        engine.models.update(template.id, name="mine")
    with pytest.raises(BadRequestError, match="clone"):
        template.run()
    assert engine.models.get(template.id).name == template.name
