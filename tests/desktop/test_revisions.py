"""Two writers on one model: revisions and the stale-write refusal."""

from __future__ import annotations

from typing import Any

import pytest

from ionforge.desktop import ConflictError, Model, ModelWithCounts, RevisionConflict
from ionforge.desktop import _generated as gen

from .conftest import StartFake
from .schema_check import load_protocol

TEMPLATE = "template-einzel"


def _model(engine: Any) -> Model:
    project = engine.projects.create(name="Scripts")
    return engine.models.clone(template_id=TEMPLATE, project_id=project.id, name="E")


def _focus(engine: Any, geometry_id: str) -> float | None:
    geometry = engine.geometries.get(geometry_id)
    return next(
        g.voltage for g in geometry.geometry_data.groups if g.name == "Focus Electrode"
    )


def test_the_protocol_has_model_revisions() -> None:
    procedures = load_protocol()["procedures"]
    update = procedures["models.update"]
    assert update["input"]["properties"]["expectedRevision"] == {"type": "string"}
    assert "revision" in update["output"]["required"]
    assert "revision" in procedures["models.get"]["output"]["required"]
    assert "expectedRevision" in procedures["geometries.update"]["input"]["properties"]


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


def test_a_voltage_changes_the_geometry_revision_not_the_model_revision(
    start_fake: StartFake,
) -> None:
    engine = start_fake()
    model = _model(engine)
    before = engine.geometries.get(model.geometry_id)
    updated = model.set_voltage("Focus Electrode", -2500.0)
    assert updated.revision != before.revision
    assert engine.models.get(model.id).revision == model.revision


def test_model_update_sends_the_revision_it_read(start_fake: StartFake) -> None:
    engine = start_fake()
    model = _model(engine)
    seen: list[Any] = []
    real_call = engine.call

    def recording(path: str, input: Any = None, **kwargs: Any) -> Any:
        if path == "models.update":
            seen.append(input.model_dump(by_alias=True, exclude_unset=True))
        return real_call(path, input, **kwargs)

    engine.call = recording  # type: ignore[method-assign]  # record inputs
    fresh = engine.models.get(model.id)
    fresh.update(name="E3")
    assert seen == [{"id": model.id, "name": "E3", "expectedRevision": fresh.revision}]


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
    assert isinstance(error, ConflictError)
    assert error.code == "CONFLICT" and error.status == 409
    assert error.path == "models.update"
    assert "another writer" in error.message
    assert str(error) == (
        "models.update: CONFLICT: another writer changed the model since it "
        "was read, so nothing was saved. Read the model again, then make the "
        "change."
    )
    stored = engine.models.get(mine.id)
    assert stored.name == "E"
    assert stored.description == "changed by the other writer"

    again = stored.update(name="mine")
    assert again.name == "mine"
    assert again.description == "changed by the other writer"


def test_force_writes_without_the_revision_check(start_fake: StartFake) -> None:
    engine = start_fake()
    mine = _model(engine)
    engine.models.get(mine.id).update(description="other")
    forced = mine.update(name="mine", force=True)
    assert forced.name == "mine"


def test_models_update_sends_a_revision_only_when_given(
    start_fake: StartFake,
) -> None:
    engine = start_fake()
    model = _model(engine)
    engine.models.update(model.id, description="other")
    assert engine.models.update(model.id, name="last write wins").name == (
        "last write wins"
    )
    with pytest.raises(RevisionConflict):
        engine.models.update(model.id, name="x", expected_revision=model.revision)
    current = engine.models.get(model.id).revision
    assert engine.models.update(model.id, name="y", expected_revision=current)


def test_a_stale_geometry_write_is_refused(start_fake: StartFake) -> None:
    engine = start_fake()
    model = _model(engine)
    read = engine.geometries.get(model.geometry_id)
    model.set_voltage("Focus Electrode", -2500.0)
    with pytest.raises(RevisionConflict) as info:
        engine.geometries.update(read.id, name="stale", expected_revision=read.revision)
    assert str(info.value).startswith(
        "geometries.update: CONFLICT: another writer changed the geometry"
    )
    assert engine.geometries.get(read.id).name == read.name


def test_set_voltage_refuses_a_write_between_its_read_and_its_save(
    start_fake: StartFake, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = start_fake()
    model = _model(engine)
    real_get = engine.geometries.get

    def get_then_other_writer(id: str, **kwargs: Any) -> Any:
        read = real_get(id, **kwargs)
        data = read.geometry_data.model_dump(mode="json", by_alias=True)
        for group in data["groups"]:
            if group["name"] == "Exit Electrode":
                group["voltage"] = 42.0
        engine.call("geometries.update", {"id": id, "geometryData": data})
        return read

    monkeypatch.setattr(engine.geometries, "get", get_then_other_writer)
    with pytest.raises(RevisionConflict):
        model.set_voltage("Focus Electrode", -2500.0)
    monkeypatch.setattr(engine.geometries, "get", real_get)
    assert _focus(engine, model.geometry_id) != -2500.0

    model.set_voltage("Focus Electrode", -2500.0)
    assert _focus(engine, model.geometry_id) == -2500.0


def test_set_voltage_with_force_overwrites(
    start_fake: StartFake, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = start_fake()
    model = _model(engine)
    real_get = engine.geometries.get

    def get_then_other_writer(id: str, **kwargs: Any) -> Any:
        read = real_get(id, **kwargs)
        engine.call("geometries.update", {"id": id, "name": "renamed"})
        data = read.geometry_data.model_dump(mode="json", by_alias=True)
        data["groups"][0]["voltage"] = 7.0
        engine.call("geometries.update", {"id": id, "geometryData": data})
        return read

    monkeypatch.setattr(engine.geometries, "get", get_then_other_writer)
    model.set_voltage("Focus Electrode", -2500.0, force=True)
    monkeypatch.setattr(engine.geometries, "get", real_get)
    assert _focus(engine, model.geometry_id) == -2500.0


@pytest.mark.parametrize(
    ("message", "cls"),
    [
        (
            "The model was changed by another writer since it was read.",
            RevisionConflict,
        ),
        ("The geometry of the model was changed by another writer.", RevisionConflict),
        ("run r1 is running", ConflictError),
    ],
)
def test_only_a_stale_revision_conflict_is_a_revision_conflict(
    start_fake: StartFake, message: str, cls: type[ConflictError]
) -> None:
    engine = start_fake()
    with pytest.raises(ConflictError) as info:
        engine.call("fake.error", {"code": "CONFLICT", "message": message})
    assert type(info.value) is cls
    assert info.value.message == message


def test_the_revision_fields_are_generated() -> None:
    assert "revision" in gen.ModelsGetOutput.model_fields
    assert "expected_revision" in gen.ModelsUpdateInput.model_fields
    assert "expected_revision" in gen.GeometriesUpdateInput.model_fields
