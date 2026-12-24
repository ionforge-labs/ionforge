"""The README flow against a real IonForge engine.

Skipped unless ``IONFORGE_ENGINE`` names the app executable. Every reply is
checked against the vendored protocol file. Run it with a library folder of
its own: the test makes a temporary one.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import pytest

from ionforge.desktop import BadRequestError, Engine, NotFoundError, RevisionConflict
from ionforge.geometry import AnnularDisk, Cylinder, Geometry, RzRect

from .schema_check import errors, load_protocol

pytestmark = pytest.mark.skipif(
    not os.environ.get("IONFORGE_ENGINE"),
    reason="set IONFORGE_ENGINE to the IonForge app executable",
)


def _rz_lens() -> Geometry:
    geo = Geometry(bounding_box=(0.04, 0.04, 0.06), symmetry="axisymmetric")
    for name, z0, volts in [("in", -0.011, 0.0), ("mid", -0.003, -700.0)]:
        geo.add(RzRect(r=(0.005, 0.015), z=(z0, z0 + 0.005), voltage=volts, name=name))
    geo.add(RzRect(r=(0.005, 0.015), z=(0.005, 0.010), voltage=0.0, name="out"))
    return geo


def _mesh_lens() -> Geometry:
    geo = Geometry(bounding_box=(0.1, 0.1, 0.2), symmetry="axisymmetric")
    geo.add(Cylinder(r=0.01, length=0.05, voltage=100, name="tube"))
    geo.add(AnnularDisk(inner_radius=0.004, outer_radius=0.01, voltage=0), z=0.06)
    return geo


def test_readme_flow_against_the_real_engine(tmp_path: Path) -> None:
    spec = load_protocol()
    library = tmp_path / "library"
    library.mkdir()
    replies: list[tuple[str, Any]] = []

    with Engine(library, timeout=120) as engine:
        real_call = engine.call

        def recording(path: str, input: Any = None, **kwargs: Any) -> Any:
            value = real_call(path, input, **kwargs)
            replies.append((path, value))
            return value

        engine.call = recording  # type: ignore[method-assign]  # record replies

        hello = engine.call("engine.hello")
        assert not errors(hello, spec["hello"]["output"])
        replies.pop()

        project = engine.projects.create(name="SDK contract")
        einzel = [
            t for t in engine.models.list_templates() if "einzel" in t.name.lower()
        ]
        assert einzel, "the app ships an einzel lens template"
        model = engine.models.clone(
            template_id=einzel[0].id, project_id=project.id, name="Einzel"
        )
        stale = engine.models.get(model.id)
        model = model.update(description="SDK contract")
        with pytest.raises(RevisionConflict):
            stale.update(name="stale")
        assert engine.models.get(model.id).name == "Einzel"
        geometry = engine.geometries.get(model.geometry_id or "")
        assert geometry.geometry_data is not None
        group = next(
            g for g in geometry.geometry_data.groups if g.voltage not in (None, 0.0)
        )
        model.set_voltage(group.name, group.voltage)

        run = model.run().wait(timeout=600)
        run.raise_for_status()
        result = run.result()
        assert result.summary is not None
        assert 0.0 <= result.summary.transmission <= 1.0
        assert [g.name for g in result.summary.groups]

        files = run.result_files()
        assert {f.name for f in files} >= {"result", "field", "state"}
        exported = run.export_result_file("result", tmp_path / "result.json")
        digest = hashlib.sha256((tmp_path / "result.json").read_bytes()).hexdigest()
        assert exported.sha256 == digest

        bundle = model.export(tmp_path / "einzel.ionforge")
        assert Path(bundle.path).is_file()
        imported = engine.import_model(bundle.path, project_id=project.id)
        assert imported.id != model.id

        params = dict(model.params or {})
        params["integrator"] = dict(params.get("integrator") or {}, t_max=2e-6)
        groups = params["beam"]["groups"]
        params["beam"] = {"groups": [{**groups[0], "colour": "green"}, *groups[1:]]}
        built = engine.geometries.create(
            project_id=project.id, name="R-Z lens", geometry_data=_rz_lens()
        )
        rz_model = engine.models.create(
            project_id=project.id, name="R-Z", geometry_id=built.id, params=params
        )
        assert rz_model.params["beam"]["groups"][0]["colour"] == "green"
        rz_model.set_voltage("mid", -1500.0)
        rz_run = rz_model.run().wait(timeout=600)
        rz_run.raise_for_status()
        rz_summary = rz_run.result().summary
        assert rz_summary is not None and rz_summary.transmission == 1

        mesh = engine.geometries.create(
            project_id=project.id, name="mesh", geometry_data=_mesh_lens()
        )
        mesh_model = engine.models.create(
            project_id=project.id, name="mesh", geometry_id=mesh.id, params=params
        )
        with pytest.raises(BadRequestError):
            mesh_model.run()

        with pytest.raises(NotFoundError):
            engine.runs.get("no-such-run")

        for event in engine.events:
            payload = event.payload
            if hasattr(payload, "model_dump"):
                payload = payload.model_dump(mode="json", by_alias=True)
            assert not errors(payload, spec["events"][event.name]), event.name

    assert engine.returncode == 0
    found = [
        f"{path}: {problem}"
        for path, value in replies
        for problem in errors(value, spec["procedures"][path]["output"])
    ]
    assert found == []
    assert len(replies) > 10
