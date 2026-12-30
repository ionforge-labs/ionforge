"""The README flow against a real IonForge engine.

Skipped unless ``IONFORGE_ENGINE`` names the app executable. Every reply and
every event is checked against the vendored protocol file. Run it with a
library folder of its own: the test makes a temporary one.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import pytest

from ionforge.desktop import (
    Engine,
    InvalidError,
    NotFoundError,
    RevisionConflict,
    mm,
)
from ionforge.geometry import AnnularDisk, Cylinder, Geometry, RzRect

from .schema_check import errors, load_protocol

pytestmark = pytest.mark.skipif(
    not os.environ.get("IONFORGE_ENGINE"),
    reason="set IONFORGE_ENGINE to the IonForge app executable",
)


def _rz_lens() -> Geometry:
    geo = Geometry(bounding_box=(40 * mm, 40 * mm, 60 * mm), symmetry="axisymmetric")
    for name, z0, volts in [("in", -11, 0.0), ("mid", -3, -700.0), ("out", 5, 0.0)]:
        z = (z0 * mm, (z0 + 5) * mm)
        geo.add(RzRect(r=(5 * mm, 15 * mm), z=z, voltage=volts, name=name))
    return geo


def _mesh_lens() -> Geometry:
    geo = Geometry(bounding_box=(0.1, 0.1, 0.2), symmetry="axisymmetric")
    geo.add(Cylinder(r=0.01, length=0.05, voltage=100, name="tube"))
    geo.add(AnnularDisk(inner_radius=0.004, outer_radius=0.01, voltage=0), z=0.06)
    return geo


def test_readme_flow_against_the_real_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = load_protocol()
    library = tmp_path / "library"
    library.mkdir()
    replies: list[tuple[str, Any]] = []

    with Engine(library, timeout=120) as engine:
        assert not errors(engine.call("engine.hello"), spec["hello"]["output"])
        connection = engine._conn
        real_call = connection.call

        def recording(path: str, input: Any, timeout: float | None) -> Any:
            value = real_call(path, input, timeout)
            replies.append((path, value))
            return value

        monkeypatch.setattr(connection, "call", recording)

        assert engine.get_protocol()["protocol"] == spec["protocol"]
        project = engine.projects.create(name="SDK contract")
        templates = engine.models.list_autopaginate(template=True)
        einzel = [t for t in templates if t.name == "Einzel Lens"]
        assert einzel, "the app ships the Einzel Lens template"
        model = engine.models.copy(
            template_id=einzel[0].id, project_id=project.id, name="Einzel"
        )
        stale = engine.models.get(model.id)
        model = model.update(description="SDK contract")
        with pytest.raises(RevisionConflict):
            stale.update(name="stale")
        stored = engine.models.get(model.id)
        assert (stored.name, stored.description) == ("Einzel", "SDK contract")

        model = model.update(name="Einzel lens")
        assert engine.models.get(model.id).description == "SDK contract"

        read = model.get_geometry()
        assert read.geometry is not None
        electrode = next(
            e for e in read.geometry.electrodes if e.voltage_v not in (None, 0.0)
        )
        model.set_voltage(electrode.name, electrode.voltage_v)
        assert model.revision == engine.models.get(model.id).revision
        assert model.check(expected_revision=model.revision).refusal is None

        run = model.run(expected_revision=model.revision).wait(timeout=600)
        run.raise_for_status()
        result = run.result()
        assert result.usable
        assert result.summary is not None
        assert 0.0 <= result.summary.transmission <= 1.0
        assert [g.name for g in result.summary.groups]

        files = run.list_files()
        assert {f.name for f in files} >= {"result", "field", "state"}
        exported = run.export_result(tmp_path / "result.json")
        digest = hashlib.sha256((tmp_path / "result.json").read_bytes()).hexdigest()
        assert exported.sha256 == digest

        bundle = model.export_file(tmp_path / "einzel.ionforge")
        assert Path(bundle.path).is_file()
        imported = engine.import_model(bundle.path, project_id=project.id)
        assert imported.id != model.id

        fresh = engine.models.get(model.id)
        fresh.set_geometry(read.geometry)
        again = engine.models.get_geometry(model.id).geometry
        assert again is not None
        assert again.model_dump() == read.geometry.model_dump()

        params = dict(model.params)
        rz_model = engine.models.create(
            project_id=project.id, name="R-Z", geometry=_rz_lens(), params=params
        )
        rz_model.update(params={"integrator": {"max_time_s": 2e-6}})
        assert (
            engine.models.get(rz_model.id).params["integrator"]["max_steps"]
            == (params["integrator"]["max_steps"])
        )
        rz_run = rz_model.run().wait(timeout=600)
        rz_run.raise_for_status()
        rz_summary = rz_run.result().summary
        assert rz_summary is not None and rz_summary.transmission > 0

        mesh_model = engine.models.create(
            project_id=project.id, name="mesh", geometry=_mesh_lens(), params=params
        )
        with pytest.raises(InvalidError):
            mesh_model.run()

        with pytest.raises(NotFoundError) as missing:
            engine.runs.get("no-such-run")
        assert missing.value.reason.startswith("library.not_found")

        for event in engine.events:
            payload = event.payload
            if hasattr(payload, "model_dump"):
                payload = payload.model_dump(mode="json", by_alias=True)
            assert not errors(payload, spec["events"][event.name]), event.name

    assert engine.returncode == 0
    found = [
        f"{path}: {problem}"
        for path, value in replies
        if path in spec["procedures"]
        for problem in errors(value, spec["procedures"][path]["output"])
    ]
    assert found == []
    assert len(replies) > 15
