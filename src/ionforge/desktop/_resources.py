"""The resources of an engine: projects, models, runs and particle lists.

Each method calls one engine procedure of the same name, sends SI values and
returns the reply. Lengths are metres, angles radians, voltages volts,
energies electronvolts and times seconds.
"""

from __future__ import annotations

import builtins
import os
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Generic, Literal, TypeVar
from uuid import uuid4

from pydantic import BaseModel, ValidationError

from . import _generated as gen
from ._exceptions import (
    ProtocolError,
    RunFailed,
    UnusableResult,
    absent_result,
    short_reason,
)
from ._handles import (
    USABLE_STATES,
    Model,
    ModelWithCounts,
    Result,
    Run,
    RunDetail,
    RunListEntry,
    wait_for_run,
)
from ._timeouts import DEFAULT, TimeoutArg, _Default
from .beam import Beam, Species

if TYPE_CHECKING:
    from ._engine import Engine

T = TypeVar("T")
M = TypeVar("M", bound=BaseModel)

_HANDLES = (Model, ModelWithCounts, Run, RunDetail, RunListEntry)


@dataclass(frozen=True)
class Page(Generic[T]):
    """One page of a list."""

    items: list[T]
    """The records of this page."""
    total: int
    """The number of records in the whole list."""
    next_offset: int | None = None
    """The ``offset`` of the next page, or ``None`` on the last page."""

    def __iter__(self) -> Iterator[T]:
        return iter(self.items)

    def __len__(self) -> int:
        return len(self.items)


def _path(path: str | os.PathLike[str]) -> str:
    return os.path.abspath(os.path.expanduser(os.fspath(path)))


def _request_id(client_request_id: str | None) -> str:
    return str(uuid4()) if client_request_id is None else client_request_id


def _given(**fields: Any) -> dict[str, Any]:
    return {key: value for key, value in fields.items() if value is not None}


def _geometry(value: Any) -> Any:
    """Write a :mod:`ionforge.geometry` geometry in the engine's geometry form."""
    from ionforge.geometry import Geometry, SerializedGeometry

    if isinstance(value, Geometry):
        value = value.to_serialized_geometry()
    if not isinstance(value, SerializedGeometry):
        if isinstance(value, BaseModel):
            return value.model_dump(mode="json", exclude_unset=True)
        return value
    if value.bounding_box.voltage != 0:
        raise ValueError(
            f"the geometry's domain has a voltage of {value.bounding_box.voltage} V. "
            "The engine takes no domain voltage: set it to 0, and choose what "
            "lies past the field grid with params.solver.outer_boundary"
        )
    geometry: dict[str, Any] = {
        "format_version": 2,
        "symmetry": str(value.symmetry or "none"),
        "domain": {"size_m": value.bounding_box.size},
        "vertices": [{"id": v.id, "position_m": v.position} for v in value.vertices],
        "edges": [
            {
                "id": e.id,
                "start_vertex_id": e.v0,
                "end_vertex_id": e.v1,
                "face_ids": e.face_ids or [],
            }
            for e in value.edges
        ],
        "faces": [
            {"id": f.id, "vertex_ids": f.vertex_ids, "edge_ids": f.edge_ids}
            for f in value.faces
        ],
        "electrodes": [
            {
                "id": g.id,
                "name": g.name,
                "color": g.color,
                "voltage_v": g.voltage,
                "face_ids": g.face_ids or [],
                "edge_ids": g.edge_ids or [],
            }
            for g in value.groups
        ],
        "electrode_order": value.group_order,
    }
    if value.import_source is not None:
        source = value.import_source
        geometry["import_source"] = {
            "kind": source.kind,
            "file_name": source.filename,
            "unit_length_m": source.unit_scale_meters,
            "n_components": source.component_count,
        }
    return geometry


def _params(value: Mapping[str, Any] | BaseModel | None) -> Any:
    """Write a ``beam`` given as a :class:`~ionforge.desktop.beam.Beam` in wire form."""
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json", by_alias=True, exclude_unset=True)
    if isinstance(value, Mapping) and isinstance(value.get("beam"), Beam):
        return {**value, "beam": value["beam"].to_model()}
    return value


def _parse(procedure: str, cls: type[M], value: Any) -> M:
    try:
        return cls.model_validate(value)
    except ValidationError as exc:
        raise ProtocolError(procedure, short_reason(exc)) from exc


class _Resource:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def _bind(self, record: M) -> M:
        if isinstance(record, _HANDLES):
            record._engine = self._engine
        return record

    def _read(
        self,
        procedure: str,
        cls: type[M],
        fields: dict[str, Any],
        timeout: TimeoutArg = DEFAULT,
    ) -> M:
        value = self._engine._invoke(procedure, fields, timeout)
        return self._bind(_parse(procedure, cls, value))

    def _rebind(self, procedure: str, cls: type[M], record: BaseModel) -> M:
        return self._bind(_parse(procedure, cls, record.model_dump()))


def _autopaginate(
    procedure: str, fetch: Callable[[int], Page[T]], offset: int
) -> Iterator[T]:
    while True:
        page = fetch(offset)
        yield from page.items
        if page.next_offset is None:
            return
        if page.next_offset <= offset:
            raise ProtocolError(procedure, "next_offset did not advance")
        offset = page.next_offset


class Projects(_Resource):
    """The projects of the library: ``engine.projects``."""

    def create(
        self,
        *,
        name: str,
        description: str | None = None,
        client_request_id: str | None = None,
    ) -> gen.ProjectsCreateOutput:
        """Create a project and return it.

        :param client_request_id: An id of your own for this request. By
            default the SDK makes a new one for each call.
        """
        fields = _given(name=name, description=description)
        fields["client_request_id"] = _request_id(client_request_id)
        return self._read("projects.create", gen.ProjectsCreateOutput, fields)

    def list(
        self, *, search: str | None = None, limit: int = 25, offset: int = 0
    ) -> Page[gen.ProjectsListItem]:
        """Return one page of projects.

        :param search: Only projects whose name contains this text.
        :param limit: The page size, 1 to 100.
        :param offset: How many projects to skip.
        """
        fields = _given(search=search, limit=limit, offset=offset)
        page = self._read("projects.list", gen.ProjectsListOutput, fields)
        return Page(page.items, page.total, page.next_offset)

    def list_autopaginate(
        self, *, search: str | None = None, page_size: int = 25, offset: int = 0
    ) -> Iterator[gen.ProjectsListItem]:
        """Iterate over every project, reading one page at a time."""
        return _autopaginate(
            "projects.list",
            lambda at: self.list(search=search, limit=page_size, offset=at),
            offset,
        )

    def get(self, id: str) -> gen.ProjectsGetOutput:
        """Return one project, with the number of its models."""
        return self._read("projects.get", gen.ProjectsGetOutput, {"id": id})

    def update(
        self,
        id: str,
        *,
        name: str | None = None,
        description: str | None | _Default = DEFAULT,
    ) -> gen.ProjectsUpdateOutput:
        """Change a project and return it. An argument left out is not changed.

        :param description: The new description. ``None`` clears it.
        """
        fields = _given(id=id, name=name)
        if not isinstance(description, _Default):
            fields["description"] = description
        return self._read("projects.update", gen.ProjectsUpdateOutput, fields)

    def delete(self, id: str) -> None:
        """Delete a project."""
        self._read("projects.delete", gen.ProjectsDeleteOutput, {"id": id})


class Models(_Resource):
    """The models of the library: ``engine.models``."""

    def create(
        self,
        *,
        project_id: str,
        name: str,
        description: str | None = None,
        geometry: Any = None,
        params: Mapping[str, Any] | None = None,
        client_request_id: str | None = None,
    ) -> Model:
        """Create a model and return it.

        A geometry belongs to one model: give it here, or later with
        :meth:`set_geometry`.

        :param geometry: A :class:`ionforge.geometry.Geometry`, a
            :class:`ionforge.geometry.SerializedGeometry`, or the engine's
            geometry object: the ``geometry`` that :meth:`get_geometry`
            returns, or a mapping (``format_version``, ``symmetry``,
            ``domain``, ``vertices``, ``edges``, ``faces``, ``electrodes``).
            Lengths are metres.
        :param params: The run settings. The ``beam`` can be a
            :class:`~ionforge.desktop.beam.Beam`. Every key is snake_case
            with its SI unit in its name, such as ``max_time_s``.
        :param client_request_id: An id of your own for this request. By
            default the SDK makes a new one for each call.
        """
        fields = _given(project_id=project_id, name=name, description=description)
        if geometry is not None:
            fields["geometry"] = _geometry(geometry)
        if params is not None:
            fields["params"] = _params(params)
        fields["client_request_id"] = _request_id(client_request_id)
        return self._read("models.create", Model, fields)

    def list(
        self,
        *,
        project_id: str | None = None,
        search: str | None = None,
        template: bool = False,
        limit: int = 25,
        offset: int = 0,
    ) -> Page[Model]:
        """Return one page of models.

        :param project_id: Only the models of this project.
        :param search: Only models whose name contains this text.
        :param template: List the built-in templates in place of the
            library's models. Copy a template with :meth:`copy`.
        :param limit: The page size, 1 to 100.
        :param offset: How many models to skip.
        """
        fields = _given(
            project_id=project_id,
            search=search,
            template=template,
            limit=limit,
            offset=offset,
        )
        page = self._read("models.list", gen.ModelsListOutput, fields)
        items = [self._rebind("models.list", Model, item) for item in page.items]
        return Page(items, page.total, page.next_offset)

    def list_autopaginate(
        self,
        *,
        project_id: str | None = None,
        search: str | None = None,
        template: bool = False,
        page_size: int = 25,
        offset: int = 0,
    ) -> Iterator[Model]:
        """Iterate over every model, reading one page at a time."""
        return _autopaginate(
            "models.list",
            lambda at: self.list(
                project_id=project_id,
                search=search,
                template=template,
                limit=page_size,
                offset=at,
            ),
            offset,
        )

    def get(self, id: str) -> ModelWithCounts:
        """Return one model, with its run counts.

        ``notices`` lists what an update of the app changed in the model. A
        ``removed_setting`` notice stops the model from running until it is
        dismissed: see :meth:`update`.
        """
        return self._read("models.get", ModelWithCounts, {"id": id})

    def update(
        self,
        id: str,
        *,
        name: str | None = None,
        description: str | None | _Default = DEFAULT,
        params: Mapping[str, Any] | None = None,
        notices: builtins.list[Mapping[str, Any]] | None = None,
        preview: Mapping[str, Any] | None = None,
        expected_revision: str | None = None,
    ) -> Model:
        """Change a model and return it. An argument left out is not changed.

        *params* is a patch of the stored ``params``. The engine applies it:
        a key you send replaces the stored value, an object you send changes
        only the keys in it, and a key you leave out keeps its stored value.
        A list, such as ``beam.groups``, replaces the stored list as a whole.
        ``None`` for a key clears it or sets it back to its default value,
        where the protocol allows it. To replace all of ``params``, use
        :meth:`set_params`.

        :param description: The new description. ``None`` clears it.
        :param params: The patch. The ``beam`` can be a
            :class:`~ionforge.desktop.beam.Beam`.
        :param notices: The notices to keep, each ``{"kind": ...}``. An update
            can only drop notices: ``[]`` dismisses them all.
        :param preview: A patch of the model's preview settings.
        :param expected_revision: The ``revision`` of the model as you read
            it. The engine then refuses the change when another writer
            changed the model since. Without it, the last write wins.
        :raises RevisionConflict: when *expected_revision* is not the model's
            revision. Nothing was saved.
        """
        fields = _given(id=id, name=name, expected_revision=expected_revision)
        if not isinstance(description, _Default):
            fields["description"] = description
        if params is not None:
            fields["params"] = _params(params)
        if notices is not None:
            fields["notices"] = [dict(notice) for notice in notices]
        if preview is not None:
            fields["preview"] = dict(preview)
        return self._read("models.update", Model, fields)

    def set_params(
        self, id: str, *, params: Mapping[str, Any], expected_revision: str
    ) -> Model:
        """Replace all of a model's ``params`` and return the model.

        A section you leave out of *params* is removed from the model. To
        change some keys only, use :meth:`update`.

        :param expected_revision: The ``revision`` of the model as you read
            it. It is required.
        :raises RevisionConflict: when *expected_revision* is not the model's
            revision. Nothing was saved.
        """
        fields = {
            "id": id,
            "params": _params(params),
            "expected_revision": expected_revision,
        }
        return self._read("models.set_params", Model, fields)

    def delete(self, id: str) -> None:
        """Delete a model, its geometry and the files of its runs."""
        self._read("models.delete", gen.ModelsDeleteOutput, {"id": id})

    def copy(
        self,
        *,
        template_id: str,
        project_id: str,
        name: str,
        description: str | None = None,
        client_request_id: str | None = None,
    ) -> Model:
        """Copy a built-in template into a project and return the new model.

        The copy gets its own copy of the template's geometry. List the
        templates with ``engine.models.list(template=True)``.
        """
        fields = _given(
            template_id=template_id,
            project_id=project_id,
            name=name,
            description=description,
        )
        fields["client_request_id"] = _request_id(client_request_id)
        return self._read("models.copy", Model, fields)

    def copy_run_inputs(self, id: str, run_id: str, *, expected_revision: str) -> Model:
        """Copy a run's ``params`` and electrode voltages onto its model.

        It starts no run. The engine refuses, and changes nothing, when the
        model has no electrode of a name the run recorded.

        :param expected_revision: The ``revision`` of the model as you read it.
        """
        fields = {"id": id, "run_id": run_id, "expected_revision": expected_revision}
        return self._read("models.copy_run_inputs", Model, fields)

    def check(
        self,
        id: str,
        *,
        kind: gen.ModelsCheckKind | None = None,
        parent_run_id: str | None = None,
        params: Mapping[str, Any] | None = None,
        draft: Mapping[str, Any] | None = None,
        expected_revision: str | None = None,
    ) -> gen.ModelsCheckOutput:
        """Ask whether a run of a model would start, without starting it.

        The reply has ``refusal`` (``None`` when the run can start, else the
        error :meth:`Runs.start` would raise for the same input), ``checks``
        (problems that do not stop the run), ``cost`` and ``mesh``. It writes
        nothing, and it does not hold a place: a run started later is
        checked again.

        :param kind: The run kind, as for :meth:`Runs.start`.
        :param parent_run_id: As for :meth:`Runs.start`.
        :param params: A patch for the run, as for :meth:`Runs.start`.
        :param draft: ``{"geometry": ..., "params": ...}``, both whole, to
            check in place of the saved ones.
        :param expected_revision: The ``revision`` of the model as you read it.
        """
        fields = _given(
            id=id,
            kind=kind,
            parent_run_id=parent_run_id,
            expected_revision=expected_revision,
        )
        if params is not None:
            fields["params"] = _params(params)
        if draft is not None:
            checked = dict(draft)
            if "geometry" in checked:
                checked["geometry"] = _geometry(checked["geometry"])
            if "params" in checked:
                checked["params"] = _params(checked["params"])
            fields["draft"] = checked
        return self._read("models.check", gen.ModelsCheckOutput, fields)

    def get_geometry(self, id: str) -> gen.ModelsGetGeometryOutput:
        """Return the geometry a model has now, with the model's ``revision``.

        ``geometry.electrodes`` gives each electrode with its ``voltage_v``.
        """
        fields = {"id": id}
        return self._read("models.get_geometry", gen.ModelsGetGeometryOutput, fields)

    def set_geometry(
        self,
        id: str,
        *,
        geometry: Any,
        expected_revision: str,
        params: Mapping[str, Any] | None = None,
    ) -> Model:
        """Replace the geometry of a model and return the model.

        :param geometry: As for :meth:`create`.
        :param expected_revision: The ``revision`` of the model as you read
            it. It is required.
        :param params: The whole ``params`` to save with the geometry.
        :raises RevisionConflict: when *expected_revision* is not the model's
            revision. Nothing was saved.
        """
        fields = {
            "id": id,
            "geometry": _geometry(geometry),
            "expected_revision": expected_revision,
        }
        if params is not None:
            fields["params"] = _params(params)
        return self._read("models.set_geometry", Model, fields)

    def set_voltage(
        self,
        id: str,
        *,
        voltage_v: float | None,
        electrode_name: str | None = None,
        electrode_id: str | None = None,
        expected_revision: str | None = None,
    ) -> gen.ModelsSetVoltageOutput:
        """Set the voltage of one electrode of a model's geometry.

        Name the electrode by *electrode_name* or by *electrode_id*.

        :param voltage_v: The voltage in volts, or ``None`` for no voltage.
        :param expected_revision: The ``revision`` of the model as you read
            it. Without it, the last write wins.
        :returns: The model's new ``revision``, and the names of the
            electrodes that have no voltage.
        """
        fields = _given(
            id=id,
            electrode_name=electrode_name,
            electrode_id=electrode_id,
            expected_revision=expected_revision,
        )
        fields["voltage_v"] = None if voltage_v is None else float(voltage_v)
        return self._read("models.set_voltage", gen.ModelsSetVoltageOutput, fields)

    def import_geometry(
        self,
        id: str,
        path: str | os.PathLike[str],
        *,
        expected_revision: str,
        timeout: TimeoutArg = DEFAULT,
    ) -> Model:
        """Read a geometry file into a model and return the model.

        :param path: The file. A relative path is made absolute.
        :param expected_revision: The ``revision`` of the model as you read it.
        """
        fields = {"id": id, "path": _path(path), "expected_revision": expected_revision}
        return self._read("models.import_geometry", Model, fields, timeout)

    def export_scene(
        self,
        id: str,
        path: str | os.PathLike[str],
        *,
        overwrite: bool = False,
        n_segments: int | None = None,
        sweep_rad: float | None = None,
        depth_m: float | None = None,
        timeout: TimeoutArg = DEFAULT,
    ) -> gen.ModelsExportSceneOutput:
        """Write the geometry of a model as a 3D scene, a glTF binary file.

        :param path: The destination. It must end in ``.glb``.
        :param n_segments: Facets of a full turn of an axisymmetric geometry.
        :param sweep_rad: The angle an axisymmetric geometry is turned by, in
            radians. By default a full turn.
        :param depth_m: The depth a planar geometry is extruded by, in metres.
        """
        fields = _given(
            id=id,
            path=_path(path),
            overwrite=overwrite,
            n_segments=n_segments,
            sweep_rad=sweep_rad,
            depth_m=depth_m,
        )
        return self._read(
            "models.export_scene", gen.ModelsExportSceneOutput, fields, timeout
        )

    def export_file(
        self,
        model_id: str,
        path: str | os.PathLike[str],
        *,
        include: builtins.list[Literal["runs", "field"]] | None = None,
        overwrite: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> gen.ModelsExportFileOutput:
        """Export a model to a ``.ionforge`` file the desktop app can open.

        :param path: The destination, outside the library folder. A relative
            path is made absolute.
        :param include: ``["runs"]`` adds every ended run with its inputs and
            results. ``["runs", "field"]`` adds the solved field of each run
            too. By default the file holds the model and its geometry only.
        :param overwrite: Replace a file that is already at *path*.
        """
        fields = _given(
            model_id=model_id, path=_path(path), include=include, overwrite=overwrite
        )
        return self._read(
            "models.export_file", gen.ModelsExportFileOutput, fields, timeout
        )

    def import_file(
        self,
        path: str | os.PathLike[str],
        *,
        project_id: str,
        client_request_id: str | None = None,
        timeout: TimeoutArg = DEFAULT,
    ) -> gen.ModelsImportFileOutput:
        """Import a ``.ionforge`` file into a project.

        :returns: ``imported``, with the new model's ``model_id``, its
            ``name`` and the number of its runs. :meth:`Engine.import_model`
            returns the model itself.
        """
        fields = {
            "path": _path(path),
            "project_id": project_id,
            "client_request_id": _request_id(client_request_id),
        }
        return self._read(
            "models.import_file", gen.ModelsImportFileOutput, fields, timeout
        )


class Runs(_Resource):
    """The runs of the library: ``engine.runs``."""

    def start(
        self,
        model_id: str,
        *,
        params: Mapping[str, Any] | None = None,
        kind: gen.RunsStartKind | None = None,
        parent_run_id: str | None = None,
        reproduce_run_id: str | None = None,
        expected_revision: str | None = None,
        client_request_id: str | None = None,
    ) -> Run:
        """Start a run of a model and return it without waiting.

        The run takes its electrode voltages from the model's geometry and
        its settings from the model's ``params``.

        :param params: A patch for this run only, applied by the engine to
            the model's ``params`` by the rules of :meth:`Models.update`. The
            model keeps its own ``params``. The ``beam`` can be a
            :class:`~ionforge.desktop.beam.Beam`; a beam is always sent whole.
        :param kind: ``"full"``, ``"field_only"`` or ``"trace_only"``. By
            default the engine decides whether the run solves a field.
        :param parent_run_id: With ``kind="trace_only"``: a completed run of
            the same model whose solved field the new run traces on.
        :param reproduce_run_id: An earlier run of the same model. The new
            run replays the inputs that run recorded. Send it alone.
        :param expected_revision: The ``revision`` of the model as you read
            it. The engine then starts no run when the model has another
            revision.
        :param client_request_id: An id of your own for this request. By
            default the SDK makes a new one for each call.
        :raises RevisionConflict: when *expected_revision* is not the model's
            revision. No run started.
        """
        fields = _given(
            model_id=model_id,
            kind=kind,
            parent_run_id=parent_run_id,
            reproduce_run_id=reproduce_run_id,
            expected_revision=expected_revision,
        )
        if params is not None:
            fields["params"] = _params(params)
        fields["client_request_id"] = _request_id(client_request_id)
        return self._read("runs.start", Run, fields)

    def list(
        self,
        *,
        project_id: str | None = None,
        model_id: str | None = None,
        statuses: builtins.list[str] | None = None,
        search: str | None = None,
        limit: int = 25,
        offset: int = 0,
        allow_unusable: bool = False,
    ) -> Page[RunListEntry]:
        """Return one page of runs.

        Each entry has the run's ``verdict_state``. Its ``n_launched`` and
        ``n_transmitted`` raise :class:`UnusableResult` when that state is
        not usable, unless *allow_unusable* is true.

        :param project_id: Only the runs of this project.
        :param model_id: Only the runs of this model.
        :param statuses: Only runs with one of these statuses.
        :param search: Only runs that match this text.
        :param limit: The page size, 1 to 100.
        :param offset: How many runs to skip.
        """
        fields = _given(
            project_id=project_id,
            model_id=model_id,
            statuses=statuses,
            search=search,
            limit=limit,
            offset=offset,
        )
        page = self._read("runs.list", gen.RunsListOutput, fields)
        items = []
        for item in page.items:
            entry = self._rebind("runs.list", RunListEntry, item)
            entry._allow_unusable = allow_unusable
            items.append(entry)
        return Page(items, page.total, page.next_offset)

    def list_autopaginate(
        self,
        *,
        project_id: str | None = None,
        model_id: str | None = None,
        statuses: builtins.list[str] | None = None,
        search: str | None = None,
        page_size: int = 25,
        offset: int = 0,
        allow_unusable: bool = False,
    ) -> Iterator[RunListEntry]:
        """Iterate over every run, reading one page at a time."""
        return _autopaginate(
            "runs.list",
            lambda at: self.list(
                project_id=project_id,
                model_id=model_id,
                statuses=statuses,
                search=search,
                limit=page_size,
                offset=at,
                allow_unusable=allow_unusable,
            ),
            offset,
        )

    def get(self, id: str) -> RunDetail:
        """Return one run: its status, its error, its verdict and more.

        The numbers of the run are in its result: see :meth:`get_result`.
        """
        return self._read("runs.get", RunDetail, {"id": id})

    def wait(
        self, id: str, *, timeout: float | None = None, poll_interval: float = 2.0
    ) -> RunDetail:
        """Wait until a run ends and return its final state.

        See :meth:`Run.wait`.
        """
        return wait_for_run(
            self._engine, id, timeout=timeout, poll_interval=poll_interval
        )

    def cancel(self, id: str) -> Run:
        """Cancel a queued or running run and return its new state."""
        return self._read("runs.cancel", Run, {"id": id})

    def update(self, id: str, *, note: str | None | _Default = DEFAULT) -> Run:
        """Change the note of a run and return the run.

        :param note: The new note. ``None`` clears it.
        """
        fields: dict[str, Any] = {"id": id}
        if not isinstance(note, _Default):
            fields["note"] = note
        return self._read("runs.update", Run, fields)

    def delete(self, id: str) -> None:
        """Delete a run and its files."""
        self._read("runs.delete", gen.RunsDeleteOutput, {"id": id})

    def delete_files(self, id: str, *, include_inputs: bool = False) -> Run:
        """Delete the files of a run to free disk space; return the run.

        The run keeps its record, and :meth:`get_result` still reads its
        summary, its distributions and its verdict. Exports are then refused.

        :param include_inputs: Delete the inputs the run recorded too. The
            run can then not be reproduced.
        """
        fields = {"id": id, "include_inputs": include_inputs}
        return self._read("runs.delete_files", Run, fields)

    def get_result(self, run_id: str, *, allow_unusable: bool = False) -> Result:
        """Return the result of a completed run.

        The result's ``verdict`` and ``warnings`` can always be read. Its
        numbers (``summary``, ``distributions`` and the rest) raise
        :class:`UnusableResult` when the verdict state is not ``usable`` or
        ``usable_with_warnings``. The engine decides the verdict.

        :param allow_unusable: Also give the numbers of a result that is not
            usable, for inspection. They are not a measurement.
        :raises ResultNotRequested: when the run made no result, as a
            ``field_only`` run.
        :raises ResultDeleted: when the result was deleted.
        :raises ResultMissing: when the run should have a result and has none.
        :raises RunFailed: when the run has no result because it did not
            complete, and the engine answered with no result.
        :raises ConflictError: when the engine refuses for another reason,
            such as a run that has not completed.
        """
        fields = {"run_id": run_id, "limit": 1}
        page = self._read("runs.get_result", gen.RunsGetResultOutput, fields)
        if not page.items:
            run = self.get(run_id)
            if run.status != "completed":
                raise RunFailed(run.id, str(run.status), run.error)
            raise absent_result("runs.get_result", run.id, run.result_state)
        return Result(page.items[0], allow_unusable=allow_unusable)

    def list_files(self, id: str) -> builtins.list[gen.RunsListFilesItem]:
        """List the files a run has: ``result``, ``field`` and ``state``."""
        return self._read("runs.list_files", gen.RunsListFilesOutput, {"id": id}).items

    def _check_usable(self, id: str, allow_unusable: bool, timeout: TimeoutArg) -> None:
        """Refuse an export of a run whose result has a verdict that is not usable.

        A run with no verdict goes on to the engine, which refuses with its
        own text when the run has nothing to export.
        """
        if allow_unusable:
            return
        run = self._read("runs.get", RunDetail, {"id": id}, timeout)
        verdict = run.verdict
        if verdict is not None and verdict.state not in USABLE_STATES:
            raise UnusableResult(
                run.id, verdict.state, verdict.reasons, run.warning_summary
            )

    def export_result(
        self,
        id: str,
        path: str | os.PathLike[str],
        *,
        overwrite: bool = False,
        allow_unusable: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> gen.RunsExportResultOutput:
        """Write the result file of a completed run to *path*.

        The file is JSON: the summary, each particle and the trajectories.

        :param path: The destination, outside the library folder. A relative
            path is made absolute.
        :param overwrite: Replace a file that is already at *path*.
        :param allow_unusable: Also export a result whose verdict is not
            usable. By default the SDK reads the run first and raises
            :class:`UnusableResult` for such a result.
        """
        self._check_usable(id, allow_unusable, timeout)
        fields = {"id": id, "path": _path(path), "overwrite": overwrite}
        return self._read(
            "runs.export_result", gen.RunsExportResultOutput, fields, timeout
        )

    def export_field(
        self,
        id: str,
        path: str | os.PathLike[str],
        *,
        overwrite: bool = False,
        allow_unusable: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> gen.RunsExportFieldOutput:
        """Write the solved field of a run to *path*, as a NumPy ``.npz`` file.

        All values are SI: metres, volts, volts per metre. See
        :meth:`export_result` for the parameters.
        """
        self._check_usable(id, allow_unusable, timeout)
        fields = {"id": id, "path": _path(path), "overwrite": overwrite}
        return self._read(
            "runs.export_field", gen.RunsExportFieldOutput, fields, timeout
        )

    def export_particles(
        self,
        id: str,
        path: str | os.PathLike[str],
        kind: gen.RunsExportParticlesKind,
        *,
        overwrite: bool = False,
        allow_unusable: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> gen.RunsExportParticlesOutput:
        """Write the particles of a completed run to *path*.

        :param kind: ``"final"``: the final state of every launched particle.
            ``"exit"``: the same table with only the transmitted particles.
            ``"continuation"``: the transmitted particles as a particle list,
            which :meth:`ParticleLists.import_file` reads as the source of a
            next run.

        See :meth:`export_result` for the other parameters.
        """
        self._check_usable(id, allow_unusable, timeout)
        fields = {"id": id, "kind": kind, "path": _path(path), "overwrite": overwrite}
        return self._read(
            "runs.export_particles", gen.RunsExportParticlesOutput, fields, timeout
        )

    def export_scene(
        self,
        id: str,
        path: str | os.PathLike[str],
        *,
        overwrite: bool = False,
        n_segments: int | None = None,
        sweep_rad: float | None = None,
        depth_m: float | None = None,
        max_trajectories: int | None = None,
        trajectories: bool = True,
        field: bool = False,
        field_slice: str | None = None,
        allow_unusable: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> gen.RunsExportSceneOutput:
        """Write a run as a 3D scene, a glTF binary file.

        The scene has the geometry the run solved, its detector and its
        stored trajectories.

        :param path: The destination. It must end in ``.glb``.
        :param n_segments: Facets of a full turn of an axisymmetric geometry.
        :param sweep_rad: The angle an axisymmetric geometry is turned by, in
            radians. By default a full turn.
        :param depth_m: The depth a planar geometry is extruded by, in metres.
        :param max_trajectories: Keep at most this many trajectories.
        :param trajectories: ``False`` writes the electrodes only.
        :param field: Add the run's solved potential as a mesh.
        :param field_slice: For a 3D run with *field*: the plane to draw, as
            ``"x=<metres>"``, ``"y=<metres>"`` or ``"z=<metres>"``.
        :param allow_unusable: As for :meth:`export_result`.
        """
        self._check_usable(id, allow_unusable, timeout)
        fields = _given(
            id=id,
            path=_path(path),
            overwrite=overwrite,
            n_segments=n_segments,
            sweep_rad=sweep_rad,
            depth_m=depth_m,
            max_trajectories=max_trajectories,
            trajectories=trajectories,
            field=field,
            field_slice=field_slice,
        )
        return self._read(
            "runs.export_scene", gen.RunsExportSceneOutput, fields, timeout
        )


class ParticleLists(_Resource):
    """The particle lists of the library: ``engine.particle_lists``.

    A particle list is a table of particles that a beam group launches as its
    source. A list is kept by the SHA-256 of its particles: importing the
    same particles twice gives one list.
    """

    def list(
        self, *, limit: int = 25, offset: int = 0
    ) -> Page[gen.ParticleListsListItem]:
        """Return one page of particle lists."""
        fields = {"limit": limit, "offset": offset}
        page = self._read("particle_lists.list", gen.ParticleListsListOutput, fields)
        return Page(page.items, page.total, page.next_offset)

    def list_autopaginate(
        self, *, page_size: int = 25, offset: int = 0
    ) -> Iterator[gen.ParticleListsListItem]:
        """Iterate over every particle list, reading one page at a time."""
        return _autopaginate(
            "particle_lists.list",
            lambda at: self.list(limit=page_size, offset=at),
            offset,
        )

    def get(self, id: str) -> gen.ParticleListsGetOutput:
        """Return one particle list."""
        return self._read("particle_lists.get", gen.ParticleListsGetOutput, {"id": id})

    def import_file(
        self,
        path: str | os.PathLike[str],
        *,
        name: str | None = None,
        species: Species | Mapping[str, Any] | None = None,
        timeout: TimeoutArg = DEFAULT,
    ) -> gen.ParticleListsImportFileOutput:
        """Read a particle list file into the library.

        :param path: The file. A relative path is made absolute.
        :param name: The name of the list. By default, the file's name.
        :param species: The species of a file that has no species columns: a
            :class:`~ionforge.desktop.beam.Species`, or
            ``{"mass_amu": ..., "charge_number": ...}`` (the mass in u).
        :returns: ``particle_list``, the library entry, and ``created``,
            which is false when the library already had these particles.
        """
        fields = _given(path=_path(path), name=name)
        if isinstance(species, Species):
            fields["species"] = {
                "mass_amu": species.mass_u,
                "charge_number": species.charge_number,
            }
        elif species is not None:
            fields["species"] = dict(species)
        return self._read(
            "particle_lists.import_file",
            gen.ParticleListsImportFileOutput,
            fields,
            timeout,
        )

    def export_file(
        self,
        id: str,
        path: str | os.PathLike[str],
        *,
        overwrite: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> gen.ParticleListsExportFileOutput:
        """Write a particle list of the library to *path*."""
        fields = {"id": id, "path": _path(path), "overwrite": overwrite}
        return self._read(
            "particle_lists.export_file",
            gen.ParticleListsExportFileOutput,
            fields,
            timeout,
        )
