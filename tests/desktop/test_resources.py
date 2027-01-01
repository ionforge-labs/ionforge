"""Every public method at the subprocess boundary: the request it sends, the
reply it reads, and the results that stay closed when they are not usable.

Each wire case runs on a fresh fake engine. It checks the exact input of the
request the method sends, reads the reply, and checks every line the fake
wrote against the vendored protocol file.
"""

from __future__ import annotations

import ast
import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from ionforge.desktop import (
    ConflictError,
    Engine,
    InvalidError,
    Model,
    ParticleLists,
    Projects,
    ResultDeleted,
    ResultMissing,
    ResultNotRequested,
    Run,
    RunFailed,
    Runs,
    UnusableResult,
    mm,
)
from ionforge.desktop import Models as ModelsResource
from ionforge.desktop.beam import Species
from ionforge.geometry import Geometry, RzRect

from .conftest import StartFake, transcript_errors
from .schema_check import load_protocol

ROOT = Path(__file__).resolve().parents[2]
SPEC = load_protocol()
TEMPLATE = "template-einzel"
FOCUS = "Focus Electrode"


def requests(transcript: Path) -> list[tuple[str, dict[str, Any]]]:
    frames = [json.loads(line) for line in transcript.read_text().splitlines()]
    return [(f["in"]["path"], f["in"].get("input", {})) for f in frames if "in" in f]


@dataclass
class Lab:
    """A fake engine with a project, a copy of the template, and a folder."""

    engine: Engine
    transcript: Path
    folder: Path
    project_id: str
    model: Model
    saved: dict[str, Any] = field(default_factory=dict)
    _run: Run | None = None

    @property
    def run(self) -> Run:
        """A completed run of the model, made on first use."""
        if self._run is None:
            self._run = self.model.run().wait(timeout=20)
            self.model = self.engine.models.get(self.model.id)
        return self._run

    @property
    def revision(self) -> str:
        return self.engine.models.get(self.model.id).revision

    def raw_geometry(self) -> Any:
        return self.engine.call("models.get_geometry", {"id": self.model.id})[
            "geometry"
        ]

    def file(self, name: str, text: str = "") -> Path:
        path = self.folder / name
        path.write_text(text, encoding="utf-8")
        return path

    def keep(self, key: str, value: Any) -> Any:
        self.saved[key] = value
        return value


@pytest.fixture
def make_lab(start_fake: StartFake, transcript: Path, tmp_path: Path) -> Any:
    def make(*flags: str) -> Lab:
        engine = start_fake("lists", *flags)
        project = engine.projects.create(name="Lab")
        model = engine.models.copy(
            template_id=TEMPLATE, project_id=project.id, name="Einzel"
        )
        folder = tmp_path / "files"
        folder.mkdir()
        return Lab(engine, transcript, folder, project.id, model)

    return make


@dataclass(frozen=True)
class Case:
    """One public method: what to call, the request it sends, what it returns."""

    act: Callable[[Lab], Any]
    path: str
    sent: Callable[[Lab], dict[str, Any]]
    check: Callable[[Lab, Any], bool] = lambda lab, value: value is not None


def _first_list(lab: Lab) -> dict[str, Any]:
    return lab.engine.particle_lists.list().items[0].model_dump(mode="json")


SPECIES_FILE = (
    "# ionforge-particles 1\n# record: source\n# units: m, m/s, s\n"
    "# columns: x,y,z,vx,vy,vz,t\n0,0,-1.5e-2,0,0,6.9e4,0\n"
)


def _built_lens() -> Geometry:
    geo = Geometry(bounding_box=(30 * mm, 30 * mm, 40 * mm), symmetry="axisymmetric")
    geo.add(RzRect(r=(5 * mm, 15 * mm), z=(-3 * mm, 2 * mm), voltage=-50, name="mid"))
    return geo


CASES: dict[str, Case] = {
    # -- Engine ------------------------------------------------------------
    "Engine.get_protocol": Case(
        lambda lab: lab.engine.get_protocol(),
        "engine.get_protocol",
        lambda lab: {},
        lambda lab, value: value == SPEC,
    ),
    "Engine.import_model": Case(
        lambda lab: lab.engine.import_model(
            lab.model.export_file(lab.folder / "m.ionforge").path,
            project_id=lab.project_id,
        ),
        "models.import_file",
        lambda lab: {
            "path": str(lab.folder / "m.ionforge"),
            "project_id": lab.project_id,
            "client_request_id": requests(lab.transcript)[-2][1]["client_request_id"],
        },
        lambda lab, value: value.name == "Einzel" and value.id != lab.model.id,
    ),
    # -- Projects ----------------------------------------------------------
    "Projects.create": Case(
        lambda lab: lab.engine.projects.create(
            name="Optics", description="lenses", client_request_id="req-1"
        ),
        "projects.create",
        lambda lab: {
            "name": "Optics",
            "description": "lenses",
            "client_request_id": "req-1",
        },
        lambda lab, value: (value.name, value.description) == ("Optics", "lenses"),
    ),
    "Projects.list": Case(
        lambda lab: lab.engine.projects.list(search="la", limit=5, offset=0),
        "projects.list",
        lambda lab: {"search": "la", "limit": 5, "offset": 0},
        lambda lab, value: [p.name for p in value] == ["Lab"] and value.total == 1,
    ),
    "Projects.list_autopaginate": Case(
        lambda lab: list(lab.engine.projects.list_autopaginate(page_size=3)),
        "projects.list",
        lambda lab: {"limit": 3, "offset": 0},
        lambda lab, value: [p.id for p in value] == [lab.project_id],
    ),
    "Projects.get": Case(
        lambda lab: lab.engine.projects.get(lab.project_id),
        "projects.get",
        lambda lab: {"id": lab.project_id},
        lambda lab, value: value.n_models == 1,
    ),
    "Projects.update": Case(
        lambda lab: lab.engine.projects.update(lab.project_id, name="Renamed"),
        "projects.update",
        lambda lab: {"id": lab.project_id, "name": "Renamed"},
        lambda lab, value: value.name == "Renamed",
    ),
    "Projects.update (clear description)": Case(
        lambda lab: lab.engine.projects.update(lab.project_id, description=None),
        "projects.update",
        lambda lab: {"id": lab.project_id, "description": None},
        lambda lab, value: value.description is None and value.name == "Lab",
    ),
    "Projects.delete": Case(
        lambda lab: lab.engine.projects.delete(
            lab.keep("id", lab.engine.projects.create(name="Empty").id)
        ),
        "projects.delete",
        lambda lab: {"id": lab.saved["id"]},
        lambda lab, value: value is None,
    ),
    # -- Models ------------------------------------------------------------
    "Models.create": Case(
        lambda lab: lab.engine.models.create(
            project_id=lab.project_id,
            name="Copy",
            description="from a read geometry",
            geometry=lab.keep("read", lab.model.get_geometry()).geometry,
            params={"integrator": {"max_time_s": 1e-6}},
            client_request_id="req-2",
        ),
        "models.create",
        lambda lab: {
            "project_id": lab.project_id,
            "name": "Copy",
            "description": "from a read geometry",
            "geometry": lab.raw_geometry(),
            "params": {"integrator": {"max_time_s": 1e-6}},
            "client_request_id": "req-2",
        },
        lambda lab, value: value.symmetry == "axisymmetric",
    ),
    "Models.create (geometry builder)": Case(
        lambda lab: lab.engine.models.create(
            project_id=lab.project_id,
            name="Built",
            geometry=_built_lens(),
            client_request_id="req-3",
        ),
        "models.create",
        lambda lab: {
            "project_id": lab.project_id,
            "name": "Built",
            "geometry": requests(lab.transcript)[-1][1]["geometry"],
            "client_request_id": "req-3",
        },
        lambda lab, value: (
            [
                (e.name, e.voltage_v)
                for e in lab.engine.models.get_geometry(value.id).geometry.electrodes
            ]
            == [("mid", -50.0)]
        ),
    ),
    "Models.list": Case(
        lambda lab: lab.engine.models.list(
            project_id=lab.project_id, search="einz", limit=10, offset=0
        ),
        "models.list",
        lambda lab: {
            "project_id": lab.project_id,
            "search": "einz",
            "template": False,
            "limit": 10,
            "offset": 0,
        },
        lambda lab, value: [m.id for m in value] == [lab.model.id],
    ),
    "Models.list_autopaginate": Case(
        lambda lab: list(
            lab.engine.models.list_autopaginate(template=True, page_size=2)
        ),
        "models.list",
        lambda lab: {"template": True, "limit": 2, "offset": 0},
        lambda lab, value: [m.name for m in value] == ["Einzel Lens"],
    ),
    "Models.get": Case(
        lambda lab: lab.engine.models.get(lab.model.id),
        "models.get",
        lambda lab: {"id": lab.model.id},
        lambda lab, value: value.n_runs == 0 and value.revision == lab.model.revision,
    ),
    "Models.update": Case(
        lambda lab: lab.engine.models.update(
            lab.model.id,
            name="Lens",
            description="patched",
            params={"integrator": {"max_steps": 10}},
            notices=[],
            preview={"n_particles": 10},
            expected_revision=lab.model.revision,
        ),
        "models.update",
        lambda lab: {
            "id": lab.model.id,
            "name": "Lens",
            "description": "patched",
            "params": {"integrator": {"max_steps": 10}},
            "notices": [],
            "preview": {"n_particles": 10},
            "expected_revision": lab.model.revision,
        },
        lambda lab, value: (
            value.params["integrator"]
            == {**lab.model.params["integrator"], "max_steps": 10}
        ),
    ),
    "Models.set_params": Case(
        lambda lab: lab.engine.models.set_params(
            lab.model.id,
            params={"integrator": {"max_steps": 10}},
            expected_revision=lab.model.revision,
        ),
        "models.set_params",
        lambda lab: {
            "id": lab.model.id,
            "params": {"integrator": {"max_steps": 10}},
            "expected_revision": lab.model.revision,
        },
        lambda lab, value: value.params == {"integrator": {"max_steps": 10}},
    ),
    "Models.delete": Case(
        lambda lab: lab.engine.models.delete(lab.model.id),
        "models.delete",
        lambda lab: {"id": lab.model.id},
        lambda lab, value: (
            value is None and lab.engine.projects.get(lab.project_id).n_models == 0
        ),
    ),
    "Models.copy": Case(
        lambda lab: lab.engine.models.copy(
            template_id=TEMPLATE,
            project_id=lab.project_id,
            name="Second",
            description="copied",
            client_request_id="req-4",
        ),
        "models.copy",
        lambda lab: {
            "template_id": TEMPLATE,
            "project_id": lab.project_id,
            "name": "Second",
            "description": "copied",
            "client_request_id": "req-4",
        },
        lambda lab, value: value.template is False and value.name == "Second",
    ),
    "Models.copy_run_inputs": Case(
        lambda lab: lab.engine.models.copy_run_inputs(
            lab.model.id, lab.run.id, expected_revision=lab.revision
        ),
        "models.copy_run_inputs",
        lambda lab: {
            "id": lab.model.id,
            "run_id": lab.run.id,
            "expected_revision": lab.model.revision,
        },
    ),
    "Models.check": Case(
        lambda lab: lab.engine.models.check(
            lab.model.id,
            kind="full",
            params={"integrator": {"max_steps": 10}},
            expected_revision=lab.model.revision,
        ),
        "models.check",
        lambda lab: {
            "id": lab.model.id,
            "kind": "full",
            "params": {"integrator": {"max_steps": 10}},
            "expected_revision": lab.model.revision,
        },
        lambda lab, value: value.refusal is None,
    ),
    "Models.check (draft)": Case(
        lambda lab: lab.engine.models.check(
            lab.model.id,
            draft={
                "geometry": lab.model.get_geometry().geometry,
                "params": lab.model.params,
            },
        ),
        "models.check",
        lambda lab: {
            "id": lab.model.id,
            "draft": {"geometry": lab.raw_geometry(), "params": lab.model.params},
        },
        lambda lab, value: value.refusal is None,
    ),
    "Models.get_geometry": Case(
        lambda lab: lab.engine.models.get_geometry(lab.model.id),
        "models.get_geometry",
        lambda lab: {"id": lab.model.id},
        lambda lab, value: (
            value.revision == lab.model.revision and value.n_electrodes == 3
        ),
    ),
    "Models.set_geometry": Case(
        lambda lab: lab.engine.models.set_geometry(
            lab.model.id,
            geometry=lab.model.get_geometry().geometry,
            params={"integrator": {"max_steps": 10}},
            expected_revision=lab.model.revision,
        ),
        "models.set_geometry",
        lambda lab: {
            "id": lab.model.id,
            "geometry": lab.raw_geometry(),
            "params": {"integrator": {"max_steps": 10}},
            "expected_revision": lab.model.revision,
        },
        lambda lab, value: value.params == {"integrator": {"max_steps": 10}},
    ),
    "Models.set_voltage": Case(
        lambda lab: lab.engine.models.set_voltage(
            lab.model.id,
            voltage_v=-100,
            electrode_name=FOCUS,
            expected_revision=lab.model.revision,
        ),
        "models.set_voltage",
        lambda lab: {
            "id": lab.model.id,
            "electrode_name": FOCUS,
            "expected_revision": lab.model.revision,
            "voltage_v": -100.0,
        },
        lambda lab, value: (
            value.revision == lab.revision and value.electrodes_without_voltage == []
        ),
    ),
    "Models.set_voltage (no voltage, by id)": Case(
        lambda lab: lab.engine.models.set_voltage(
            lab.model.id, voltage_v=None, electrode_id="g-focus"
        ),
        "models.set_voltage",
        lambda lab: {"id": lab.model.id, "electrode_id": "g-focus", "voltage_v": None},
        lambda lab, value: value.electrodes_without_voltage == [FOCUS],
    ),
    "Models.import_geometry": Case(
        lambda lab: lab.engine.models.import_geometry(
            lab.model.id,
            lab.file("lens.stl", "solid lens\nendsolid lens\n"),
            expected_revision=lab.model.revision,
        ),
        "models.import_geometry",
        lambda lab: {
            "id": lab.model.id,
            "path": str(lab.folder / "lens.stl"),
            "expected_revision": lab.model.revision,
        },
        lambda lab, value: value.revision != lab.model.revision,
    ),
    "Models.export_scene": Case(
        lambda lab: lab.engine.models.export_scene(
            lab.model.id, lab.folder / "m.glb", n_segments=48, sweep_rad=math.pi
        ),
        "models.export_scene",
        lambda lab: {
            "id": lab.model.id,
            "path": str(lab.folder / "m.glb"),
            "overwrite": False,
            "n_segments": 48,
            "sweep_rad": math.pi,
        },
        lambda lab, value: Path(value.path).is_file() and len(value.electrodes) == 3,
    ),
    "Models.export_file": Case(
        lambda lab: lab.engine.models.export_file(
            lab.model.id, lab.folder / "m.ionforge", include=["runs"], overwrite=True
        ),
        "models.export_file",
        lambda lab: {
            "model_id": lab.model.id,
            "path": str(lab.folder / "m.ionforge"),
            "include": ["runs"],
            "overwrite": True,
        },
        lambda lab, value: Path(value.path).stat().st_size == value.size_bytes,
    ),
    "Models.import_file": Case(
        lambda lab: lab.engine.models.import_file(
            lab.model.export_file(lab.folder / "m.ionforge").path,
            project_id=lab.project_id,
            client_request_id="req-5",
        ),
        "models.import_file",
        lambda lab: {
            "path": str(lab.folder / "m.ionforge"),
            "project_id": lab.project_id,
            "client_request_id": "req-5",
        },
        lambda lab, value: value.imported.name == "Einzel",
    ),
    # -- Runs --------------------------------------------------------------
    "Runs.start": Case(
        lambda lab: lab.engine.runs.start(
            lab.model.id,
            params={"integrator": {"max_steps": 10}},
            kind="full",
            expected_revision=lab.model.revision,
            client_request_id="req-6",
        ),
        "runs.start",
        lambda lab: {
            "model_id": lab.model.id,
            "kind": "full",
            "expected_revision": lab.model.revision,
            "params": {"integrator": {"max_steps": 10}},
            "client_request_id": "req-6",
        },
        lambda lab, value: (
            value.params["integrator"]["max_steps"] == 10
            and lab.engine.models.get(lab.model.id).params == lab.model.params
        ),
    ),
    "Runs.start (trace on a parent)": Case(
        lambda lab: lab.engine.runs.start(
            lab.model.id,
            kind="trace_only",
            parent_run_id=lab.run.id,
            client_request_id="req-7",
        ),
        "runs.start",
        lambda lab: {
            "model_id": lab.model.id,
            "kind": "trace_only",
            "parent_run_id": lab.run.id,
            "client_request_id": "req-7",
        },
        lambda lab, value: value.parent_run_id == lab.run.id,
    ),
    "Runs.start (reproduce)": Case(
        lambda lab: lab.engine.runs.start(
            lab.model.id, reproduce_run_id=lab.run.id, client_request_id="req-8"
        ),
        "runs.start",
        lambda lab: {
            "model_id": lab.model.id,
            "reproduce_run_id": lab.run.id,
            "client_request_id": "req-8",
        },
        lambda lab, value: value.reproduce_run_id == lab.run.id,
    ),
    "Runs.list": Case(
        lambda lab: lab.engine.runs.list(
            project_id=lab.project_id,
            model_id=lab.run.model_id,
            statuses=["completed"],
            search="1",
            limit=5,
            offset=0,
        ),
        "runs.list",
        lambda lab: {
            "project_id": lab.project_id,
            "model_id": lab.model.id,
            "statuses": ["completed"],
            "search": "1",
            "limit": 5,
            "offset": 0,
        },
        lambda lab, value: [(r.id, r.n_launched) for r in value] == [(lab.run.id, 50)],
    ),
    "Runs.list_autopaginate": Case(
        lambda lab: list(
            lab.engine.runs.list_autopaginate(model_id=lab.run.model_id, page_size=4)
        ),
        "runs.list",
        lambda lab: {"model_id": lab.model.id, "limit": 4, "offset": 0},
        lambda lab, value: [r.n_transmitted for r in value] == [41],
    ),
    "Runs.get": Case(
        lambda lab: lab.engine.runs.get(lab.run.id),
        "runs.get",
        lambda lab: {"id": lab.run.id},
        lambda lab, value: (
            value.verdict is not None and value.result_state == "available"
        ),
    ),
    "Runs.wait": Case(
        lambda lab: lab.engine.runs.wait(lab.run.id, timeout=20),
        "runs.get",
        lambda lab: {"id": lab.run.id},
        lambda lab, value: value.status == "completed",
    ),
    "Runs.cancel": Case(
        lambda lab: lab.engine.runs.cancel(
            lab.keep("id", lab.model.run(params={"integrator": {"max_steps": 9}}).id)
        ),
        "runs.cancel",
        lambda lab: {"id": lab.saved["id"]},
        lambda lab, value: value.status in ("cancelled", "completed"),
    ),
    "Runs.update": Case(
        lambda lab: lab.engine.runs.update(lab.run.id, note="best so far"),
        "runs.update",
        lambda lab: {"id": lab.run.id, "note": "best so far"},
        lambda lab, value: value.note == "best so far",
    ),
    "Runs.update (clear note)": Case(
        lambda lab: lab.engine.runs.update(lab.run.id, note=None),
        "runs.update",
        lambda lab: {"id": lab.run.id, "note": None},
        lambda lab, value: value.note is None,
    ),
    "Runs.delete": Case(
        lambda lab: lab.engine.runs.delete(lab.run.id),
        "runs.delete",
        lambda lab: {"id": lab.run.id},
        lambda lab, value: (
            value is None and lab.engine.runs.list(model_id=lab.model.id).total == 0
        ),
    ),
    "Runs.delete_files": Case(
        lambda lab: lab.engine.runs.delete_files(lab.run.id),
        "runs.delete_files",
        lambda lab: {"id": lab.run.id, "include_inputs": False},
        lambda lab, value: value.files_deleted_at is not None,
    ),
    "Runs.get_result": Case(
        lambda lab: lab.engine.runs.get_result(lab.run.id),
        "runs.get_result",
        lambda lab: {"run_id": lab.run.id, "limit": 1},
        lambda lab, value: value.summary.n_transmitted == 41 and value.usable,
    ),
    "Runs.list_files": Case(
        lambda lab: lab.engine.runs.list_files(lab.run.id),
        "runs.list_files",
        lambda lab: {"id": lab.run.id},
        lambda lab, value: [f.name for f in value] == ["result", "field", "state"],
    ),
    "Runs.export_result": Case(
        lambda lab: lab.engine.runs.export_result(lab.run.id, lab.folder / "r.json"),
        "runs.export_result",
        lambda lab: {
            "id": lab.run.id,
            "path": str(lab.folder / "r.json"),
            "overwrite": False,
        },
        lambda lab, value: (
            json.loads(Path(value.path).read_text())["run_id"] == lab.run.id
        ),
    ),
    "Runs.export_field": Case(
        lambda lab: lab.engine.runs.export_field(
            lab.run.id, lab.folder / "f.npz", overwrite=True
        ),
        "runs.export_field",
        lambda lab: {
            "id": lab.run.id,
            "path": str(lab.folder / "f.npz"),
            "overwrite": True,
        },
        lambda lab, value: value.media_type == "application/x-npz",
    ),
    "Runs.export_particles": Case(
        lambda lab: lab.engine.runs.export_particles(
            lab.run.id, lab.folder / "exit.csv", "exit"
        ),
        "runs.export_particles",
        lambda lab: {
            "id": lab.run.id,
            "kind": "exit",
            "path": str(lab.folder / "exit.csv"),
            "overwrite": False,
        },
        lambda lab, value: value.n_particles == 41,
    ),
    "Runs.export_scene": Case(
        lambda lab: lab.engine.runs.export_scene(
            lab.run.id, lab.folder / "r.glb", max_trajectories=5, field_slice="z=0"
        ),
        "runs.export_scene",
        lambda lab: {
            "id": lab.run.id,
            "path": str(lab.folder / "r.glb"),
            "overwrite": False,
            "max_trajectories": 5,
            "trajectories": True,
            "field": False,
            "field_slice": "z=0",
        },
        lambda lab, value: value.trajectories.n_written == 5,
    ),
    # -- Particle lists ----------------------------------------------------
    "ParticleLists.list": Case(
        lambda lab: lab.engine.particle_lists.list(limit=1, offset=1),
        "particle_lists.list",
        lambda lab: {"limit": 1, "offset": 1},
        lambda lab, value: (
            [p.name for p in value] == ["Measured beam"]
            and value.total == 2
            and value.next_offset is None
        ),
    ),
    "ParticleLists.list_autopaginate": Case(
        lambda lab: list(lab.engine.particle_lists.list_autopaginate(page_size=1)),
        "particle_lists.list",
        lambda lab: {"limit": 1, "offset": 0},
        lambda lab, value: [p.n_particles for p in value] == [11, 2000],
    ),
    "ParticleLists.get": Case(
        lambda lab: lab.engine.particle_lists.get(_first_list(lab)["id"]),
        "particle_lists.get",
        lambda lab: {"id": _first_list(lab)["id"]},
        lambda lab, value: value.model_dump(mode="json") == _first_list(lab),
    ),
    "ParticleLists.import_file": Case(
        lambda lab: lab.engine.particle_lists.import_file(
            lab.file("one.csv", SPECIES_FILE),
            name="One ion",
            species=Species(mass_u=39.948, charge_number=1),
        ),
        "particle_lists.import_file",
        lambda lab: {
            "path": str(lab.folder / "one.csv"),
            "name": "One ion",
            "species": {"mass_amu": 39.948, "charge_number": 1},
        },
        lambda lab, value: value.created and value.particle_list.n_particles == 1,
    ),
    "ParticleLists.import_file (species mapping)": Case(
        lambda lab: lab.engine.particle_lists.import_file(
            lab.file("one.csv", SPECIES_FILE),
            species={"mass_amu": 4.0026, "charge_number": 2},
        ),
        "particle_lists.import_file",
        lambda lab: {
            "path": str(lab.folder / "one.csv"),
            "species": {"mass_amu": 4.0026, "charge_number": 2},
        },
        lambda lab, value: value.particle_list.name == "one",
    ),
    "ParticleLists.export_file": Case(
        lambda lab: lab.engine.particle_lists.export_file(
            _first_list(lab)["id"], lab.folder / "fan.ifp.csv"
        ),
        "particle_lists.export_file",
        lambda lab: {
            "id": _first_list(lab)["id"],
            "path": str(lab.folder / "fan.ifp.csv"),
            "overwrite": False,
        },
        lambda lab, value: value.sha256 == _first_list(lab)["sha256"],
    ),
    # -- A model's methods ---------------------------------------------------
    "Model.run": Case(
        lambda lab: lab.model.run(expected_revision=lab.model.revision),
        "runs.start",
        lambda lab: {
            "model_id": lab.model.id,
            "expected_revision": lab.model.revision,
            "client_request_id": requests(lab.transcript)[-1][1]["client_request_id"],
        },
        lambda lab, value: value.model_id == lab.model.id,
    ),
    "Model.check": Case(
        lambda lab: lab.model.check(kind="field_only"),
        "models.check",
        lambda lab: {"id": lab.model.id, "kind": "field_only"},
        lambda lab, value: value.refusal is None,
    ),
    "Model.update": Case(
        lambda lab: lab.model.update(name="Renamed"),
        "models.update",
        lambda lab: {
            "id": lab.model.id,
            "name": "Renamed",
            "expected_revision": lab.model.revision,
        },
        lambda lab, value: (
            value.name == "Renamed" and value.description == lab.model.description
        ),
    ),
    "Model.set_params": Case(
        lambda lab: lab.model.set_params({"solver": {"kind": "fd"}}),
        "models.set_params",
        lambda lab: {
            "id": lab.model.id,
            "params": {"solver": {"kind": "fd"}},
            "expected_revision": lab.model.revision,
        },
        lambda lab, value: value.params == {"solver": {"kind": "fd"}},
    ),
    "Model.get_geometry": Case(
        lambda lab: lab.model.get_geometry(),
        "models.get_geometry",
        lambda lab: {"id": lab.model.id},
        lambda lab, value: (
            value.geometry.model_dump(mode="json", exclude_unset=True)
            == lab.raw_geometry()
        ),
    ),
    "Model.set_geometry": Case(
        lambda lab: lab.model.set_geometry(lab.model.get_geometry().geometry),
        "models.set_geometry",
        lambda lab: {
            "id": lab.model.id,
            "geometry": lab.raw_geometry(),
            "expected_revision": lab.model.revision,
        },
        lambda lab, value: value.revision == lab.model.revision,
    ),
    "Model.set_voltage": Case(
        lambda lab: (
            lab.keep("before", lab.model.revision)
            and lab.model.set_voltage(FOCUS, -1500)
        ),
        "models.set_voltage",
        lambda lab: {
            "id": lab.model.id,
            "electrode_name": FOCUS,
            "expected_revision": lab.saved["before"],
            "voltage_v": -1500.0,
        },
        lambda lab, value: lab.model.revision == value.revision == lab.revision,
    ),
    "Model.export_file": Case(
        lambda lab: lab.model.export_file(lab.folder / "m.ionforge"),
        "models.export_file",
        lambda lab: {
            "model_id": lab.model.id,
            "path": str(lab.folder / "m.ionforge"),
            "overwrite": False,
        },
    ),
    "Model.export_scene": Case(
        lambda lab: lab.model.export_scene(lab.folder / "m.glb", overwrite=True),
        "models.export_scene",
        lambda lab: {
            "id": lab.model.id,
            "path": str(lab.folder / "m.glb"),
            "overwrite": True,
        },
    ),
    # -- A run's methods -----------------------------------------------------
    "Run.refresh": Case(
        lambda lab: lab.run.refresh(),
        "runs.get",
        lambda lab: {"id": lab.run.id},
        lambda lab, value: value.status == "completed",
    ),
    "Run.wait": Case(
        lambda lab: lab.run.wait(timeout=20),
        "runs.get",
        lambda lab: {"id": lab.run.id},
        lambda lab, value: value.status == "completed",
    ),
    "Run.cancel": Case(
        lambda lab: lab.run.cancel(),
        "runs.cancel",
        lambda lab: {"id": lab.run.id},
        lambda lab, value: value.status == "completed",
    ),
    "Run.result": Case(
        lambda lab: lab.run.result(),
        "runs.get_result",
        lambda lab: {"run_id": lab.run.id, "limit": 1},
        lambda lab, value: value.run_id == lab.run.id,
    ),
    "Run.list_files": Case(
        lambda lab: lab.run.list_files(),
        "runs.list_files",
        lambda lab: {"id": lab.run.id},
    ),
    "Run.update": Case(
        lambda lab: lab.run.update(note="kept"),
        "runs.update",
        lambda lab: {"id": lab.run.id, "note": "kept"},
        lambda lab, value: value.note == "kept",
    ),
    "Run.delete_files": Case(
        lambda lab: lab.run.delete_files(include_inputs=True),
        "runs.delete_files",
        lambda lab: {"id": lab.run.id, "include_inputs": True},
    ),
    "Run.export_result": Case(
        lambda lab: lab.run.export_result(lab.folder / "r.json", allow_unusable=True),
        "runs.export_result",
        lambda lab: {
            "id": lab.run.id,
            "path": str(lab.folder / "r.json"),
            "overwrite": False,
        },
    ),
    "Run.export_field": Case(
        lambda lab: lab.run.export_field(lab.folder / "f.npz"),
        "runs.export_field",
        lambda lab: {
            "id": lab.run.id,
            "path": str(lab.folder / "f.npz"),
            "overwrite": False,
        },
    ),
    "Run.export_particles": Case(
        lambda lab: lab.run.export_particles(
            lab.folder / "next.ifp.csv", "continuation"
        ),
        "runs.export_particles",
        lambda lab: {
            "id": lab.run.id,
            "kind": "continuation",
            "path": str(lab.folder / "next.ifp.csv"),
            "overwrite": False,
        },
        lambda lab, value: value.n_particles == 41,
    ),
    "Run.export_scene": Case(
        lambda lab: lab.run.export_scene(lab.folder / "r.glb", trajectories=False),
        "runs.export_scene",
        lambda lab: {
            "id": lab.run.id,
            "path": str(lab.folder / "r.glb"),
            "overwrite": False,
            "trajectories": False,
            "field": False,
        },
        lambda lab, value: value.trajectories.n_written == 0,
    ),
}

NOT_ON_THE_WIRE = {"Run.raise_for_status"}
NOT_WRAPPED = {"licence.get"}


@pytest.mark.parametrize("name", CASES)
def test_method_sends_its_exact_request_and_reads_the_reply(
    make_lab: Callable[..., Lab], name: str
) -> None:
    lab = make_lab()
    case = CASES[name]
    if name.startswith(("Run.", "Runs.")) or name == "Models.copy_run_inputs":
        assert lab.run
    before = len(requests(lab.transcript))
    value = case.act(lab)
    sent = [i for p, i in requests(lab.transcript)[before:] if p == case.path]
    assert sent, f"{name} sent no {case.path}"
    assert sent[0] == case.sent(lab)
    assert case.check(lab, value)
    assert transcript_errors(lab.transcript) == []


def _public_methods(cls: type) -> set[str]:
    return {
        name
        for name, value in vars(cls).items()
        if callable(value) and not name.startswith("_")
    }


def _actions(cls: type) -> type:
    """The class of methods a handle adds to its generated model."""
    return next(
        c
        for c in cls.__mro__
        if c not in (cls, object) and not issubclass(c, BaseModel)
    )


def test_every_public_method_has_a_wire_case() -> None:
    owners: dict[str, type] = {
        "Projects": Projects,
        "Models": ModelsResource,
        "Runs": Runs,
        "ParticleLists": ParticleLists,
        "Model": _actions(Model),
        "Run": _actions(Run),
    }
    methods = {
        f"{owner}.{method}"
        for owner, cls in owners.items()
        for method in _public_methods(cls)
    }
    covered = {name.split(" ")[0] for name in CASES}
    assert methods - covered - NOT_ON_THE_WIRE == set()
    assert covered - methods <= {"Engine.get_protocol", "Engine.import_model"}


def test_every_protocol_procedure_is_wrapped() -> None:
    wrapped = {case.path for case in CASES.values()}
    assert set(SPEC["procedures"]) - wrapped == NOT_WRAPPED
    assert len(SPEC["procedures"]) == 40


def _procedure_names_in_source() -> set[str]:
    groups = {"engine", "projects", "models", "runs", "particle_lists"}
    found: set[str] = set()
    for module in (ROOT / "src/ionforge/desktop").glob("*.py"):
        if module.name in ("_generated.py", "types.py"):
            continue
        for node in ast.walk(ast.parse(module.read_text("utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                match = re.fullmatch(r"([a-z_]+)\.[a-z_]+", node.value)
                if match and match.group(1) in groups:
                    found.add(node.value)
    return found


def test_the_sdk_calls_no_procedure_the_protocol_does_not_have() -> None:
    names = _procedure_names_in_source()
    assert {"runs.get_result", "models.update", "engine.get_protocol"} <= names
    assert names - set(SPEC["procedures"]) == {"engine.hello"}


def test_a_request_id_is_made_for_each_call_and_a_repeat_is_answered_once(
    make_lab: Callable[..., Lab],
) -> None:
    lab = make_lab()
    first = lab.engine.projects.create(name="A")
    second = lab.engine.projects.create(name="A")
    ids = [
        i["client_request_id"]
        for i in _requests_after("projects.create", lab.transcript)
    ][-2:]
    assert first.id != second.id and ids[0] != ids[1]
    assert len(ids[0]) == 36

    again = lab.engine.projects.create(name="B", client_request_id="once")
    assert lab.engine.projects.create(name="B", client_request_id="once") == again
    with pytest.raises(InvalidError) as info:
        lab.engine.projects.create(name="C", client_request_id="once")
    assert info.value.reason == "input.invalid.request_id_reused"
    assert info.value.path == "client_request_id"
    assert transcript_errors(lab.transcript) == []


def _requests_after(path: str, transcript: Path) -> list[dict[str, Any]]:
    return [i for p, i in requests(transcript) if p == path]


def test_auto_pages_follow_next_offset(make_lab: Callable[..., Lab]) -> None:
    lab = make_lab()
    for name in ("B", "C", "D", "E"):
        lab.engine.projects.create(name=name)
    names = [p.name for p in lab.engine.projects.list_autopaginate(page_size=2)]
    assert names == ["E", "D", "C", "B", "Lab"]
    sent = _requests_after("projects.list", lab.transcript)
    assert [(i["offset"], i["limit"]) for i in sent] == [(0, 2), (2, 2), (4, 2)]


def test_a_geometry_with_a_domain_voltage_is_refused_before_the_call(
    make_lab: Callable[..., Lab],
) -> None:
    lab = make_lab()
    geo = Geometry(
        bounding_box=(30 * mm, 30 * mm, 40 * mm),
        bounding_box_voltage=5,
        symmetry="axisymmetric",
    )
    geo.add(RzRect(r=(5 * mm, 15 * mm), z=(-3 * mm, 2 * mm), voltage=-50, name="mid"))
    with pytest.raises(ValueError, match="domain has a voltage of 5"):
        lab.engine.models.create(project_id=lab.project_id, name="X", geometry=geo)
    assert _requests_after("models.create", lab.transcript) == []


def test_an_unknown_key_is_refused_by_the_engine_with_its_path(
    make_lab: Callable[..., Lab],
) -> None:
    lab = make_lab()
    with pytest.raises(InvalidError) as info:
        lab.engine.call(
            "models.update",
            {"id": lab.model.id, "params": {"integrator": {"tmax": 1}}},
        )
    assert info.value.reason == "input.unknown_key"
    assert info.value.path == "params.integrator.tmax"


# -- Results that stay closed ---------------------------------------------------

EXPORTS: dict[str, Callable[[Run, Path], Any]] = {
    "runs.export_result": lambda run, folder: run.export_result(folder / "r.json"),
    "runs.export_field": lambda run, folder: run.export_field(folder / "f.npz"),
    "runs.export_particles": lambda run, folder: run.export_particles(
        folder / "p.csv", "final"
    ),
    "runs.export_scene": lambda run, folder: run.export_scene(folder / "r.glb"),
}


@pytest.mark.parametrize("state", ["not_usable", "a_later_state"])
def test_numbers_of_a_result_that_is_not_usable_stay_closed(
    make_lab: Callable[..., Lab], state: str
) -> None:
    lab = make_lab(f"verdict={state}")
    run = lab.run
    result = run.result()
    assert result.verdict.state == state
    assert not result.usable
    assert [r.reason for r in result.verdict.reasons] == [
        "result.not_within_tolerance.space_charge"
    ]
    assert result.warnings[0].severity == "severe"
    assert result.run_id == run.id
    for name in ("summary", "distributions", "termination_counts", "detector"):
        with pytest.raises(UnusableResult) as info:
            getattr(result, name)
        assert info.value.state == state
        assert info.value.run_id == run.id
    opened = run.result(allow_unusable=True)
    assert opened.summary is not None and opened.summary.n_launched == 50

    entry = lab.engine.runs.list(model_id=lab.model.id).items[0]
    assert entry.verdict_state == state
    with pytest.raises(UnusableResult):
        _ = entry.n_launched
    loose = lab.engine.runs.list(model_id=lab.model.id, allow_unusable=True)
    assert loose.items[0].n_transmitted == 41

    for path, export in EXPORTS.items():
        with pytest.raises(UnusableResult):
            export(run, lab.folder)
        assert _requests_after(path, lab.transcript) == []
    written = run.export_result(lab.folder / "r.json", allow_unusable=True)
    assert written.notes and "not usable" in written.notes[0]
    if state == "not_usable":
        assert transcript_errors(lab.transcript) == []


@pytest.mark.parametrize("state", ["usable", "usable_with_warnings"])
def test_usable_results_read_normally(make_lab: Callable[..., Lab], state: str) -> None:
    lab = make_lab(f"verdict={state}")
    result = lab.run.result()
    assert result.usable and result.verdict.state == state
    assert result.summary is not None and result.summary.transmission == 0.82
    assert len(result.warnings) == (state != "usable")
    entry = lab.engine.runs.list(model_id=lab.model.id).items[0]
    assert (entry.n_launched, entry.n_transmitted) == (50, 41)
    for export in EXPORTS.values():
        assert export(lab.run, lab.folder).notes == []
    assert transcript_errors(lab.transcript) == []


def test_a_field_only_run_has_no_result(make_lab: Callable[..., Lab]) -> None:
    lab = make_lab()
    run = lab.model.run(kind="field_only").wait(timeout=20)
    assert run.result_state == "not_requested" and run.verdict is None
    with pytest.raises(ResultNotRequested) as info:
        run.result()
    assert info.value.reason == "run.wrong_state.result_not_requested"
    assert info.value.code == "conflict"
    assert [f.name for f in run.list_files()] == ["field"]
    assert run.export_field(lab.folder / "f.npz").notes == []
    with pytest.raises(ResultNotRequested):
        run.export_result(lab.folder / "r.json")
    assert transcript_errors(lab.transcript) == []


@pytest.mark.parametrize(
    ("flags", "deleted", "error"),
    [
        (("absent-results",), False, ResultNotRequested),
        (("absent-results",), True, ResultDeleted),
        (("result-missing",), False, ResultMissing),
        (("run-fails",), False, RunFailed),
    ],
)
def test_an_empty_result_page_is_explained_by_the_run(
    make_lab: Callable[..., Lab],
    flags: tuple[str, ...],
    deleted: bool,
    error: type[Exception],
) -> None:
    lab = make_lab(*flags)
    kind = "field_only" if error is ResultNotRequested else None
    run = lab.model.run(kind=kind).wait(timeout=20)
    if deleted:
        run.delete_files()
    with pytest.raises(error):
        lab.engine.runs.get_result(run.id)
    sent = [p for p, _ in requests(lab.transcript)]
    assert sent[-2:] == ["runs.get_result", "runs.get"]
    assert transcript_errors(lab.transcript) == []


def test_deleted_files_leave_a_readable_result_and_refuse_exports(
    make_lab: Callable[..., Lab],
) -> None:
    lab = make_lab()
    run = lab.run
    run.delete_files()
    detail = run.refresh()
    assert detail.result_state == "deleted" and detail.files_deleted_at is not None
    assert run.result().summary.n_transmitted == 41
    for export in EXPORTS.values():
        with pytest.raises(ConflictError) as info:
            export(run, lab.folder)
        assert info.value.reason == "run.wrong_state.files_deleted"
    with pytest.raises(ConflictError):
        run.list_files()
    assert transcript_errors(lab.transcript) == []


def test_an_export_into_the_library_or_over_a_file_is_refused(
    make_lab: Callable[..., Lab],
) -> None:
    lab = make_lab()
    with pytest.raises(InvalidError) as inside:
        lab.run.export_result(lab.engine.library / "r.json")
    assert inside.value.reason == "input.invalid.path"
    taken = lab.file("taken.json", "{}")
    with pytest.raises(ConflictError) as exists:
        lab.run.export_result(taken)
    assert exists.value.reason == "path.exists"
    assert lab.run.export_result(taken, overwrite=True).size_bytes > 2
    assert transcript_errors(lab.transcript) == []
