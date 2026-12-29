"""Resources and the model/run conveniences, against the fake engine."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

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
from ionforge.desktop.beam import (
    FWHM_PER_SIGMA,
    Asset,
    Beam,
    BeamError,
    Distribution,
    FixedEnergy,
    FixedTime,
    Frame,
    Parallel,
    ParticleListSource,
    Point,
    Separable,
    Species,
    ray_fan,
)
from ionforge.desktop.beam import Group as BeamGroup
from ionforge.desktop.types import (
    BeamGroups,
    GroupInput,
    GroupSourceDistribution,
    GroupSourceParticleList,
    GroupSummary,
    ModelsRunsCreateParams,
    ParticleList,
    ParticleListsExportFileOutput,
    ParticleListsImportFileOutput,
    ProjectsCreateOutput,
    ProjectsGetOutput,
    ResultSummary,
    RunsExportParticlesOutput,
    TransmissionRule,
)
from ionforge.geometry import Geometry, RzRect
from ionforge.particles import ParticleList as ParticleFile

from .conftest import StartFake, transcript_errors

TEMPLATE = "template-einzel"


def _group(group_id: str = "g1", name: str = "Ar+", **source: object) -> dict:
    """A full model group: argon ions from a point, in an (r, z) model."""
    return {
        "id": group_id,
        "name": name,
        "source": {
            "kind": "distribution",
            "species": {"mass_amu": 39.948, "charge_number": 1},
            "n_particles": 20,
            "seed": 1,
            "frame": {"origin": [0.0, -0.015], "axis": [0.0, 1.0]},
            "transverse": {
                "kind": "separable",
                "position": {"kind": "point"},
                "direction": {"kind": "parallel"},
            },
            "energy": {"kind": "fixed", "value_ev": 250.0},
            "time": {"kind": "fixed", "t_s": 0.0},
        }
        | source,
    }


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
    assert result.summary is not None
    assert result.summary.transmission == pytest.approx(0.82)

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
        ({"beam": {"groups": [], "E_nominal": 250.0}}, "E_nominal"),
        ({"beam": {"groups": [_group(n_particle=5)]}}, "n_particle"),
        ({"ensemble": {"exit_plane": "y_cross_zero"}}, "exit_plane"),
        (
            {
                "callbacks": {
                    "rf_drives": [
                        {
                            "group_id": "g-focus",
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
        BeamGroups(groups=[], E_nominal=250.0)
    assert BeamGroups(groups=[]).groups == []


def test_a_beam_parses_into_one_class_for_each_kind() -> None:
    listed = _group("g2", "list")
    listed["source"] = {
        "kind": "particle_list",
        "asset": {"sha256": "ab" * 32, "n_particles": 3},
    }
    beam = BeamGroups.model_validate({"groups": [_group(), listed]})
    first, second = (g.source for g in beam.groups)
    assert isinstance(first, GroupSourceDistribution)
    assert isinstance(second, GroupSourceParticleList)
    assert type(first.transverse).__name__ == "TransverseSeparable"
    assert type(first.energy).__name__ == "EnergyDistributionFixed"


def test_a_union_error_names_the_field_of_the_chosen_kind() -> None:
    with pytest.raises(ValidationError) as info:
        BeamGroups.model_validate({"groups": [_group(n_particles=0)]})
    places = [".".join(map(str, e["loc"])) for e in info.value.errors()]
    assert places == ["groups.0.source.distribution.n_particles"]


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
        params=ModelsRunsCreateParams.model_validate({"beam": {"groups": [_group()]}}),
    )
    assert model.params == {"beam": {"groups": [_group()]}}
    two = {"groups": [_group(), _group("g2", "Kr+", n_particles=10)]}
    updated = engine.models.update(model.id, params={"beam": two})
    assert updated.params == {"beam": two}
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


def test_a_run_not_within_tolerance_is_not_a_success(
    start_fake: StartFake, tmp_path: Path
) -> None:
    engine = start_fake("run-not-within-tolerance")
    final = _model(engine).run().wait(timeout=30)
    assert final.status == "not_within_tolerance"
    with pytest.raises(RunFailed) as info:
        final.raise_for_status()
    assert info.value.status == "not_within_tolerance"
    with pytest.raises(RunFailed):
        final.result()

    kept = engine.runs.results(final.id).list().items[0]
    assert kept.space_charge is not None
    assert kept.space_charge.status == "not_within_tolerance"
    assert kept.space_charge.reason

    particles = final.export_particles(tmp_path / "final.csv", "final")
    result = final.export_result_file("result", tmp_path / "result.json")
    for written in (particles, result):
        assert len(written.notes) == 1
        assert "is not within tolerance" in written.notes[0]


def test_a_completed_run_has_no_space_charge_mark_and_no_notes(
    start_fake: StartFake, tmp_path: Path
) -> None:
    engine = start_fake()
    run = _model(engine).run().wait(timeout=30).raise_for_status()
    assert run.result().space_charge is None
    assert run.export_particles(tmp_path / "final.csv", "final").notes == []


def test_run_lists_return_runs_with_methods(start_fake: StartFake) -> None:
    engine = start_fake()
    model = _model(engine)
    model.run().wait(timeout=30)
    entries = engine.runs.list()
    assert isinstance(entries.items[0], RunListEntry)
    assert entries.items[0].transmission is not None
    items = engine.models.runs(model.id).list()
    assert isinstance(items.items[0], RunListItem)
    summary = items.items[0].result().summary
    assert summary is not None and summary.n_launched == 50
    assert [r.id for r in engine.runs.list_autopaginate(page_size=1)] == [
        entries.items[0].id
    ]


def test_run_notes_files_and_delete(start_fake: StartFake, tmp_path: Path) -> None:
    engine = start_fake()
    run = _model(engine).run().wait(timeout=30)
    assert engine.runs.set_note(run.id, "baseline").note == "baseline"
    assert engine.runs.set_note(run.id, None).note is None
    files = run.result_files()
    assert [f.name for f in files] == ["result", "field", "state"]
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
        engine.models.update(
            model.id, params={"beam": {"groups": [], "not_a_protocol_key": 1}}
        )
    with pytest.raises(TypeError):
        engine.models.update(model.id, not_a_protocol_key=1)  # type: ignore[call-arg]  # wrong on purpose
    assert engine.call("fake.stats").get("models.update", 0) == before
    raw = {
        "id": model.id,
        "params": {"beam": {"groups": [], "not_a_protocol_key": 1}},
    }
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


def _beam() -> Beam:
    def source(mass_amu: float) -> Distribution:
        return Distribution(
            species=Species(mass_amu=mass_amu, charge_number=1),
            n_particles=100,
            frame=Frame(origin=[0.0, -0.015], axis=[0.0, 1.0]),
            transverse=Separable(position=Point(), direction=Parallel()),
            energy=FixedEnergy(value_ev=1000.0),
            time=FixedTime(t_s=0.0),
        )

    return Beam(
        [
            BeamGroup(id="ar", name="Ar+", source=source(39.948)),
            BeamGroup(id="kr", name="Kr+", source=source(83.798)),
        ]
    )


def test_a_beam_builder_goes_to_a_model_and_to_a_run(start_fake: StartFake) -> None:
    engine = start_fake()
    model = _model(engine)
    beam = _beam()
    updated = engine.models.update(model.id, params={"beam": beam})
    assert updated.params["beam"] == beam.to_model()
    assert [g["source"]["seed"] for g in updated.params["beam"]["groups"]] == [0, 1]
    assert Beam.from_model(updated.params["beam"]).to_model() == beam.to_model()

    one = Beam([beam.groups[1]])
    run = updated.run(params={"beam": one}).wait(timeout=30)
    assert run.params["beam"] == one.to_model()
    created = engine.models.create(
        project_id=model.project_id or "", name="M", params={"beam": beam}
    )
    assert created.params == {"beam": beam.to_model()}
    assert engine.models.get(model.id).params["beam"] == beam.to_model()


def test_a_beam_without_group_ids_is_refused_before_the_call(
    start_fake: StartFake,
) -> None:
    engine = start_fake()
    model = _model(engine)
    before = engine.call("fake.stats").get("models.update", 0)
    group = BeamGroup(name="no id", source=_beam().groups[0].source)
    with pytest.raises(BeamError) as info:
        engine.models.update(model.id, params={"beam": Beam([group])})
    assert info.value.path == "groups[0].id"
    assert engine.call("fake.stats").get("models.update", 0) == before


def test_a_sparse_beam_override_is_refused_before_the_call(
    start_fake: StartFake,
) -> None:
    engine = start_fake()
    model = _model(engine)
    before = engine.call("fake.stats").get("models.runs.create", 0)
    with pytest.raises(ValidationError, match="groups"):
        model.run(params={"beam": {"n_particles": 7}})
    partial = _group()
    del partial["source"]["seed"]
    with pytest.raises(ValidationError, match="seed"):
        model.run(params={"beam": {"groups": [partial]}})
    assert engine.call("fake.stats").get("models.runs.create", 0) == before
    with pytest.raises(BadRequestError, match="n_particles"):
        engine.call(
            "models.runs.create",
            {"modelId": model.id, "params": {"beam": {"n_particles": 7}}},
        )


def test_a_result_has_statistics_and_histograms_for_each_group(
    start_fake: StartFake, transcript: Path
) -> None:
    engine = start_fake()
    model = engine.models.update(_model(engine).id, params={"beam": _beam()})
    result = model.run().wait(timeout=30).result()
    summary = result.summary
    assert isinstance(summary, ResultSummary)
    assert summary.domain == "axisym"
    assert (summary.n_launched, summary.n_transmitted) == (200, 164)
    assert [g.name for g in summary.groups] == ["Ar+", "Kr+"]
    for group in summary.groups:
        assert isinstance(group, GroupSummary)
        assert (group.n_launched, group.n_transmitted) == (100, 82)
        assert group.transmission == pytest.approx(0.82)
        assert group.spot_fwhm_m is not None and group.spot_std_m is not None
        assert group.spot_fwhm_m == pytest.approx(FWHM_PER_SIGMA * group.spot_std_m)
        assert group.termination_by_reason == {
            "passed_detector": 82,
            "hit_electrode": 18,
        }
        assert group.launched_current_a is None
    distributions = result.distributions
    assert distributions is not None
    assert distributions.input_energies_ev is not None
    assert distributions.input_energies_ev.count == 200
    assert distributions.exit_times_s is None
    assert [g.name for g in distributions.groups] == ["Ar+", "Kr+"]
    for histograms in distributions.groups:
        assert histograms.exit_positions_m is not None
        assert histograms.exit_positions_m.count == 82
        assert sum(histograms.exit_positions_m.bins) == 82
        assert len(histograms.exit_positions_m.bins) == 25
        assert histograms.exit_times_s is None
    engine.close()
    assert transcript_errors(transcript) == []


def _requests(transcript: Path, path: str) -> list[dict[str, Any]]:
    """The inputs of the calls to one procedure, as the engine read them."""
    entries = [
        json.loads(line) for line in transcript.read_text(encoding="utf-8").splitlines()
    ]
    return [e["in"]["input"] for e in entries if e.get("in", {}).get("path") == path]


def _fan() -> ParticleFile:
    return ray_fan(
        origin=[0.0, 0.0, -0.015],
        axis=[0.0, 0.0, 1.0],
        u=[1.0, 0.0, 0.0],
        half_angle_deg=2.0,
        n_rays=11,
        energy_ev=1000.0,
        mass_amu=39.948,
        charge_number=1,
    )


def test_export_particles_final_is_the_state_table(
    start_fake: StartFake, tmp_path: Path, transcript: Path
) -> None:
    engine = start_fake()
    model = engine.models.update(_model(engine).id, params={"beam": _beam()})
    run = model.run().wait(timeout=30)
    target = tmp_path / "final.state.csv"
    written = run.export_particles(target, "final")
    assert isinstance(written, RunsExportParticlesOutput)
    assert (written.kind, written.n_particles) == ("final", 200)
    assert written.path == str(target)
    data = target.read_bytes()
    assert written.sha256 == hashlib.sha256(data).hexdigest()
    assert written.size_bytes == len(data)
    lines = data.decode("utf-8").splitlines()
    assert lines[:2] == ["# ionforge-particles 1", "# record: state"]
    assert lines[3].startswith("# columns: particle_id,group,termination,transmitted,")
    rows = [line.split(",") for line in lines[4:]]
    assert len(rows) == 200 and all(len(row) == 16 for row in rows)
    assert [int(row[0]) for row in rows] == list(range(200))
    assert sum(int(row[3]) for row in rows if row[1] == "1") == 82

    same = tmp_path / "state.csv"
    run.export_result_file("state", same)
    assert same.read_bytes() == data

    with pytest.raises(ConflictError, match="overwrite: true") as taken:
        engine.runs.export_particles(run.id, target, "final")
    assert taken.value.data == {"particleList": {"code": "target_exists"}}
    again = engine.runs.export_particles(run.id, target, "final", overwrite=True)
    assert again.sha256 == written.sha256
    with pytest.raises(BadRequestError, match="inside the library folder"):
        run.export_particles(engine.library / "inside.csv", "final")
    with pytest.raises(BadRequestError, match="does not exist"):
        run.export_particles(tmp_path / "no-folder" / "x.csv", "final")
    with pytest.raises(ValidationError, match="kind"):
        run.export_particles(tmp_path / "x.csv", "everything")  # ty: ignore[invalid-argument-type]
    with pytest.raises(NotFoundError):
        engine.runs.export_particles("run-missing", tmp_path / "x.csv", "final")
    engine.close()
    assert _requests(transcript, "runs.exportParticles")[:2] == [
        {"id": run.id, "kind": "final", "path": str(target), "overwrite": False},
        {"id": run.id, "kind": "final", "path": str(target), "overwrite": False},
    ]
    assert transcript_errors(transcript) == []


def test_export_particles_transmitted_and_continuation(
    start_fake: StartFake, tmp_path: Path
) -> None:
    engine = start_fake()
    model = engine.models.update(_model(engine).id, params={"beam": _beam()})
    run = model.run().wait(timeout=30)
    transmitted = run.export_particles(tmp_path / "t.csv", "transmitted")
    assert (transmitted.kind, transmitted.n_particles) == ("transmitted", 164)
    rows = [
        line.split(",")
        for line in (tmp_path / "t.csv").read_text("utf-8").splitlines()[4:]
    ]
    assert len(rows) == 164 and {row[3] for row in rows} == {"1"}

    continuation = run.export_particles(tmp_path / "c.ifp.csv", "continuation")
    assert (continuation.kind, continuation.n_particles) == ("continuation", 164)
    particles = ParticleFile.read(tmp_path / "c.ifp.csv")
    assert len(particles) == 164
    assert particles[0].mass_amu == pytest.approx(39.948)


def test_export_particles_refusals_keep_the_engine_message(
    start_fake: StartFake, tmp_path: Path
) -> None:
    engine = start_fake("run-seconds=30")
    running = _model(engine).run()
    with pytest.raises(ConflictError, match=running.id):
        running.export_particles(tmp_path / "early.csv", "final")
    engine.close()


def test_export_particles_needs_a_transmitted_particle(
    start_fake: StartFake, tmp_path: Path
) -> None:
    quick = start_fake()
    source = dataclasses.replace(_beam().groups[0].source, n_particles=1)
    one = Beam([BeamGroup(id="one", name="one", source=source)])
    run = _model(quick).run(params={"beam": one}).wait(timeout=30)
    assert run.export_particles(tmp_path / "f.csv", "final").n_particles == 1
    for kind in ("transmitted", "continuation"):
        with pytest.raises(BadRequestError) as info:
            run.export_particles(tmp_path / f"{kind}.csv", kind)
        assert info.value.message == "The run has no transmitted particle to export"
        assert not (tmp_path / f"{kind}.csv").exists()


def test_a_list_file_is_imported_and_exported(
    start_fake: StartFake, tmp_path: Path, transcript: Path
) -> None:
    engine = start_fake()
    source = tmp_path / "ray-fan.ifp.csv"
    fan = _fan()
    fan.write(source)

    imported = engine.particle_lists.import_file(source, name="Fan")
    assert isinstance(imported, ParticleListsImportFileOutput)
    assert imported.created is True
    entry = imported.list
    assert isinstance(entry, ParticleList)
    assert (entry.name, entry.n_particles, entry.origin) == (
        "Fan",
        11,
        "ray-fan.ifp.csv",
    )
    assert engine.particle_lists.get(entry.id) == entry
    assert engine.particle_lists.list() == [entry]

    again = engine.particle_lists.import_file(source, name="Other name")
    assert again.created is False
    assert again.list == entry
    assert len(engine.particle_lists.list()) == 1

    target = tmp_path / "out.ifp.csv"
    written = engine.particle_lists.export_file(entry.id, target)
    assert isinstance(written, ParticleListsExportFileOutput)
    assert written.path == str(target)
    data = target.read_bytes()
    assert (written.size_bytes, written.sha256) == (
        len(data),
        hashlib.sha256(data).hexdigest(),
    )
    assert ParticleFile.read(target) == fan

    with pytest.raises(ConflictError, match="overwrite: true") as taken:
        engine.particle_lists.export_file(entry.id, target)
    assert taken.value.data == {"particleList": {"code": "target_exists"}}
    engine.particle_lists.export_file(entry.id, target, overwrite=True)
    with pytest.raises(NotFoundError):
        engine.particle_lists.export_file("lst-missing", tmp_path / "x.csv")
    with pytest.raises(BadRequestError, match="inside the library folder"):
        engine.particle_lists.export_file(entry.id, engine.library / "x.csv")
    with pytest.raises(BadRequestError, match="does not exist"):
        engine.particle_lists.export_file(entry.id, tmp_path / "none" / "x.csv")
    engine.close()
    assert _requests(transcript, "particleLists.importFile") == [
        {"path": str(source), "name": "Fan"},
        {"path": str(source), "name": "Other name"},
    ]
    assert _requests(transcript, "particleLists.exportFile")[0] == {
        "id": entry.id,
        "path": str(target),
        "overwrite": False,
    }
    assert transcript_errors(transcript) == []


def test_a_list_file_without_a_name_or_species_columns(
    start_fake: StartFake, tmp_path: Path, transcript: Path
) -> None:
    engine = start_fake()
    bare = tmp_path / "bare.ifp.csv"
    bare.write_text(
        "# ionforge-particles 1\n# record: source\n# units: m, m/s, s\n"
        "# columns: x,y,z,vx,vy,vz,t\n0,0,0,0,0,1,0\n1,0,0,0,0,1,0\n",
        encoding="utf-8",
    )
    with pytest.raises(BadRequestError, match="no species columns") as missing:
        engine.particle_lists.import_file(bare)
    assert missing.value.data == {
        "particleList": {"code": "species_missing", "part": "species"}
    }
    species = Species(mass_amu=4.002602, charge_number=1)
    imported = engine.particle_lists.import_file(bare, species=species)
    assert (imported.list.name, imported.list.n_particles) == ("bare", 2)
    as_mapping = engine.particle_lists.import_file(
        bare, species={"mass_amu": 4.002602, "charge_number": 1}
    )
    assert as_mapping.created is False
    with pytest.raises(ValidationError, match="mass_amu"):
        engine.particle_lists.import_file(bare, species={"mass_amu": 0})
    engine.close()
    assert _requests(transcript, "particleLists.importFile")[1] == {
        "path": str(bare),
        "species": {"mass_amu": 4.002602, "charge_number": 1},
    }


def test_a_relative_path_is_made_absolute_before_the_call(
    start_fake: StartFake,
    tmp_path: Path,
    transcript: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = start_fake()
    _fan().write(tmp_path / "fan.ifp.csv")
    monkeypatch.chdir(tmp_path)
    entry = engine.particle_lists.import_file("fan.ifp.csv").list
    engine.particle_lists.export_file(entry.id, "copy.ifp.csv")
    run = _model(engine).run().wait(timeout=30)
    run.export_particles("next.ifp.csv", "continuation")
    engine.close()
    folder = os.path.abspath(".")
    for procedure, name in (
        ("particleLists.importFile", "fan.ifp.csv"),
        ("particleLists.exportFile", "copy.ifp.csv"),
        ("runs.exportParticles", "next.ifp.csv"),
    ):
        assert _requests(transcript, procedure)[0]["path"] == os.path.join(folder, name)


def test_list_file_refusals_come_through_with_message_and_data(
    start_fake: StartFake, tmp_path: Path
) -> None:
    engine = start_fake()
    with pytest.raises(BadRequestError) as none:
        engine.particle_lists.import_file(tmp_path / "none.ifp.csv")
    assert none.value.message == f"No file at {tmp_path / 'none.ifp.csv'}"

    not_a_list = tmp_path / "notes.txt"
    not_a_list.write_text("hello\n", encoding="utf-8")
    with pytest.raises(BadRequestError, match="line 1, header") as bad:
        engine.particle_lists.import_file(not_a_list)
    assert bad.value.data == {
        "particleList": {"code": "bad_format", "line": 1, "part": "header"}
    }

    run = _model(engine).run().wait(timeout=30)
    state = run.export_particles(tmp_path / "state.csv", "final")
    with pytest.raises(BadRequestError, match="state table") as table:
        engine.particle_lists.import_file(state.path)
    assert table.value.data is not None
    assert table.value.data["particleList"]["code"] == "state_record"

    _fan().write(tmp_path / "fan.ifp.csv")
    with pytest.raises(BadRequestError, match="states its own species"):
        engine.particle_lists.import_file(
            tmp_path / "fan.ifp.csv", species=Species(mass_amu=1, charge_number=1)
        )
    with pytest.raises(BadRequestError, match="inside the library folder"):
        engine.particle_lists.import_file(engine.library / "fan.ifp.csv")
    assert engine.particle_lists.list() == []


@pytest.mark.parametrize("name", [" Fan", "Fan ", "a/b", "a\\b", "two\nlines", ""])
def test_a_list_name_the_app_refuses_gives_its_message(
    start_fake: StartFake, tmp_path: Path, name: str
) -> None:
    """The SDK sends the name as it is: the app decides."""
    engine = start_fake()
    _fan().write(tmp_path / "fan.ifp.csv")
    with pytest.raises(BadRequestError) as info:
        engine.particle_lists.import_file(tmp_path / "fan.ifp.csv", name=name)
    assert info.value.code == "BAD_REQUEST"
    assert info.value.message == (
        "name: expected one line of text with no space at either end, "
        'no control character, "/" or "\\"'
    )
    assert engine.particle_lists.list() == []


def test_a_list_goes_through_two_runs(start_fake: StartFake, tmp_path: Path) -> None:
    """Build, write, import, run, export continuation, import, run again."""
    engine = start_fake()
    _fan().write(tmp_path / "fan.ifp.csv")
    first = engine.particle_lists.import_file(tmp_path / "fan.ifp.csv", name="Fan")

    def launch(entry: ParticleList) -> Beam:
        source = ParticleListSource(asset=Asset.of(entry))
        return Beam([BeamGroup(id="list", name=entry.name, source=source)])

    model = _model(engine)
    run = model.run(params={"beam": launch(first.list)}).wait(timeout=30)
    summary = run.result().summary
    assert summary is not None
    assert (summary.n_launched, summary.n_transmitted) == (11, 9)

    written = run.export_particles(tmp_path / "stage-2.ifp.csv", "continuation")
    assert written.n_particles == 9
    second = engine.particle_lists.import_file(written.path, name="Stage 2")
    assert second.created is True
    assert second.list.n_particles == 9
    assert second.list.sha256 != first.list.sha256
    next_run = model.run(params={"beam": launch(second.list)}).wait(timeout=30)
    next_summary = next_run.result().summary
    assert next_summary is not None
    assert [(g.name, g.n_launched) for g in next_summary.groups] == [("Stage 2", 9)]


def test_particle_lists_are_listed_and_feed_a_group(
    start_fake: StartFake, transcript: Path
) -> None:
    engine = start_fake("lists")
    entries = engine.particle_lists.list()
    assert [(e.name, e.n_particles) for e in entries] == [
        ("Ray fan", 11),
        ("Measured beam", 2000),
    ]
    assert isinstance(entries[0], ParticleList)
    one = engine.particle_lists.get(entries[0].id)
    assert one == entries[0]
    with pytest.raises(NotFoundError):
        engine.particle_lists.get("lst-missing")

    listed = BeamGroup(
        id="fan", name=one.name, source=ParticleListSource(asset=Asset.of(one))
    )
    model = _model(engine)
    run = model.run(params={"beam": Beam([listed])}).wait(timeout=30)
    summary = run.result().summary
    assert summary is not None
    assert [(g.name, g.n_launched) for g in summary.groups] == [("Ray fan", 11)]

    missing = BeamGroup(
        id="gone",
        name="gone",
        source=ParticleListSource(asset=Asset(sha256="cd" * 32, n_particles=11)),
    )
    with pytest.raises(BadRequestError, match="gone"):
        model.run(params={"beam": Beam([missing])})
    engine.close()
    assert transcript_errors(transcript) == []


def test_an_empty_library_has_no_particle_lists(start_fake: StartFake) -> None:
    assert start_fake().particle_lists.list() == []


def test_a_group_colour_is_stored_and_read_back(start_fake: StartFake) -> None:
    engine = start_fake()
    model = _model(engine)
    stored = Beam.from_model(model.params["beam"])
    coloured = Beam(
        [dataclasses.replace(stored.groups[0], colour="sky_blue"), *stored.groups[1:]]
    )
    updated = model.update(params={**model.params, "beam": coloured})
    assert updated.params["beam"]["groups"][0]["colour"] == "sky_blue"
    read = engine.models.get(model.id)
    assert Beam.from_model(read.params["beam"]).groups[0].colour == "sky_blue"
