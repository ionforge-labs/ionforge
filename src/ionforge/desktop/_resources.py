"""Resources of the engine: projects, geometries, models, runs, particle lists.

Method names follow :mod:`ionforge.client` where both offer the same action.
"""

from __future__ import annotations

import builtins
import os
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Generic, TypeVar

from pydantic import BaseModel, ValidationError

# Only path-derived names: definition names in the protocol file may change.
from ._exceptions import ProtocolError, short_reason
from ._generated import (
    PROCEDURES,
    GeometriesCreateOutput,
    GeometriesGetOutput,
    GeometriesListItem,
    GeometriesUpdateOutput,
    ModelsCreateSimulatorType,
    ModelsExportFileOutput,
    ModelsImportFileOutput,
    ModelsRunsCreateKind,
    ModelsRunsCreateParams,
    ParticleListsExportFileOutput,
    ParticleListsGetOutput,
    ParticleListsImportFileOutput,
    ParticleListsListItem,
    ParticleListsListOutput,
    ProjectsCreateOutput,
    ProjectsGetOutput,
    ProjectsListItem,
    ProjectsUpdateOutput,
    ResultsListItem,
    RunsExportParticlesKind,
    RunsExportParticlesOutput,
    RunsExportResultFileName,
    RunsExportResultFileOutput,
    RunsListStatus,
    RunsResultFilesItem,
    RunsResultFilesOutput,
)
from ._handles import (
    Model,
    ModelWithCounts,
    Run,
    RunDetail,
    RunListEntry,
    RunListItem,
    wait_for_run,
)
from ._timeouts import DEFAULT, TimeoutArg
from .beam import Beam, Species

if TYPE_CHECKING:
    from ionforge.geometry.builder import Geometry as GeometryBuilder
    from ionforge.geometry.models import SerializedGeometry

    from ._engine import Engine

T = TypeVar("T")
M = TypeVar("M", bound=BaseModel)
H = TypeVar("H", Model, ModelWithCounts, Run, RunDetail, RunListEntry, RunListItem)


@dataclass(frozen=True)
class Page(Generic[T]):
    """One page of a list call."""

    items: list[T]
    """The items on this page."""
    total: int
    """The number of items across all pages."""

    def __iter__(self) -> Iterator[T]:
        return iter(self.items)

    def __len__(self) -> int:
        return len(self.items)


@dataclass
class _PageIterator(Generic[T]):
    fetch: Callable[[int], Page[T]]
    page_size: int
    _offset: int = field(default=0, init=False)

    def __iter__(self) -> Iterator[T]:
        while True:
            page = self.fetch(self._offset)
            yield from page.items
            self._offset += len(page.items)
            if not page.items or self._offset >= page.total:
                return


def _parse(path: str, cls: type[M], value: Any) -> M:
    expected = PROCEDURES[path][1]
    if not issubclass(cls, expected):
        raise TypeError(f"{path} replies with {expected.__name__}, not {cls.__name__}")
    try:
        return cls.model_validate(value)
    except ValidationError as exc:
        raise ProtocolError(path, short_reason(exc)) from exc


def _bind(engine: Engine, cls: type[H], value: Any) -> H:
    item = cls.model_validate(value)
    item._engine = engine
    return item


def _page(path: str, cls: type[M], value: Any) -> Page[M]:
    # Validate the whole reply first; the items are then read from the raw value.
    _parse(path, PROCEDURES[path][1], value)
    return Page(
        items=[cls.model_validate(item) for item in value["items"]],
        total=value["total"],
    )


def _bound_page(engine: Engine, path: str, cls: type[H], value: Any) -> Page[H]:
    _parse(path, PROCEDURES[path][1], value)
    return Page(
        items=[_bind(engine, cls, item) for item in value["items"]],
        total=value["total"],
    )


def _given(**fields: Any) -> dict[str, Any]:
    return {key: value for key, value in fields.items() if value is not None}


def _params(params: Any) -> Any:
    """Parameters with a :class:`Beam` builder replaced by its model form."""
    if isinstance(params, Mapping) and isinstance(params.get("beam"), Beam):
        return {**params, "beam": params["beam"].to_model()}
    return params


def _absolute(path: str | os.PathLike[str]) -> str:
    return os.path.abspath(os.path.expanduser(os.fspath(path)))


def _geometry_payload(
    geometry: SerializedGeometry | GeometryBuilder | Mapping[str, Any] | BaseModel,
) -> Any:
    from ionforge.geometry.builder import Geometry as GeometryBuilder

    if isinstance(geometry, GeometryBuilder):
        geometry = geometry.to_serialized_geometry()
    if isinstance(geometry, BaseModel):
        return geometry.model_dump(mode="json", by_alias=True)
    return dict(geometry)


class _Resource:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine


class Projects(_Resource):
    """Projects in the engine's library."""

    def create(
        self, *, name: str, description: str | None = None
    ) -> ProjectsCreateOutput:
        """Create a project."""
        value = self._engine._invoke(
            "projects.create", _given(name=name, description=description)
        )
        return _parse("projects.create", ProjectsCreateOutput, value)

    def list(
        self, *, limit: int = 25, offset: int = 0, search: str | None = None
    ) -> Page[ProjectsListItem]:
        """List projects, newest first."""
        value = self._engine._invoke(
            "projects.list", _given(limit=limit, offset=offset, search=search)
        )
        return _page("projects.list", ProjectsListItem, value)

    def list_autopaginate(
        self, *, search: str | None = None, page_size: int = 25
    ) -> Iterator[ProjectsListItem]:
        """Iterate over every project, fetching pages as needed."""
        return iter(
            _PageIterator(
                lambda offset: self.list(limit=page_size, offset=offset, search=search),
                page_size,
            )
        )

    def get(self, id: str) -> ProjectsGetOutput:
        """Get a project with its model and geometry counts."""
        value = self._engine._invoke("projects.get", {"id": id})
        return _parse("projects.get", ProjectsGetOutput, value)

    def update(
        self, id: str, *, name: str | None = None, description: str | None = None
    ) -> ProjectsUpdateOutput:
        """Rename a project or change its description."""
        value = self._engine._invoke(
            "projects.update", _given(id=id, name=name, description=description)
        )
        return _parse("projects.update", ProjectsUpdateOutput, value)

    def delete(self, id: str) -> None:
        """Delete a project."""
        self._engine._invoke("projects.delete", {"id": id})


class Geometries(_Resource):
    """Geometries in the engine's library."""

    def create(
        self,
        *,
        project_id: str,
        name: str,
        geometry_data: SerializedGeometry
        | GeometryBuilder
        | Mapping[str, Any]
        | BaseModel,
        description: str | None = None,
    ) -> GeometriesCreateOutput:
        """Create a geometry from a builder, a serialised geometry or a dict.

        For an axisymmetric geometry the app's solver needs each electrode as
        its cross-section in the (r, z) half-plane: build it from
        :class:`~ionforge.geometry.RzRect`, :class:`~ionforge.geometry.RzLine`
        and :class:`~ionforge.geometry.RzPolygon`. A geometry of 3-D mesh
        primitives (such as :class:`~ionforge.geometry.Cylinder`) is stored,
        but the engine refuses a run on it with :class:`BadRequestError`.

        :param geometry_data: An :class:`ionforge.geometry.Geometry` builder,
            an :class:`ionforge.geometry.SerializedGeometry`, or the same as a
            dict with camelCase keys.
        """
        value = self._engine._invoke(
            "geometries.create",
            _given(
                project_id=project_id,
                name=name,
                description=description,
                geometry_data=_geometry_payload(geometry_data),
            ),
        )
        return _parse("geometries.create", GeometriesCreateOutput, value)

    def list(
        self,
        *,
        project_id: str | None = None,
        limit: int = 25,
        offset: int = 0,
        search: str | None = None,
    ) -> Page[GeometriesListItem]:
        """List geometries."""
        value = self._engine._invoke(
            "geometries.list",
            _given(project_id=project_id, limit=limit, offset=offset, search=search),
        )
        return _page("geometries.list", GeometriesListItem, value)

    def list_autopaginate(
        self,
        *,
        project_id: str | None = None,
        search: str | None = None,
        page_size: int = 25,
    ) -> Iterator[GeometriesListItem]:
        """Iterate over every geometry, fetching pages as needed."""
        return iter(
            _PageIterator(
                lambda offset: self.list(
                    project_id=project_id, limit=page_size, offset=offset, search=search
                ),
                page_size,
            )
        )

    def get(self, id: str, *, include_data: bool = True) -> GeometriesGetOutput:
        """Get a geometry; with *include_data*, also its mesh and groups."""
        value = self._engine._invoke(
            "geometries.get", {"id": id, "include_data": include_data}
        )
        return _parse("geometries.get", GeometriesGetOutput, value)

    def update(
        self,
        id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        geometry_data: SerializedGeometry
        | GeometryBuilder
        | Mapping[str, Any]
        | BaseModel
        | None = None,
        expected_revision: str | None = None,
    ) -> GeometriesUpdateOutput:
        """Rename a geometry, change its description, or replace its data.

        :param expected_revision: The ``revision`` of the geometry you read
            and changed. The engine then saves only if the geometry still has
            that revision. Without it, the last write wins.
        :raises RevisionConflict: when the geometry has another revision.
        """
        data = None if geometry_data is None else _geometry_payload(geometry_data)
        value = self._engine._invoke(
            "geometries.update",
            _given(
                id=id,
                name=name,
                description=description,
                geometry_data=data,
                expected_revision=expected_revision,
            ),
        )
        return _parse("geometries.update", GeometriesUpdateOutput, value)

    def delete(self, id: str) -> None:
        """Delete a geometry."""
        self._engine._invoke("geometries.delete", {"id": id})


class ModelRuns(_Resource):
    """Runs of one model."""

    def __init__(self, engine: Engine, model_id: str) -> None:
        super().__init__(engine)
        self._model_id = model_id

    def create(
        self,
        *,
        params: ModelsRunsCreateParams | Mapping[str, Any] | None = None,
        kind: ModelsRunsCreateKind | None = None,
        parent_run_id: str | None = None,
    ) -> Run:
        """Start a run of the model; it does not wait for the run to finish.

        :param params: Parameter overrides for this run only. A ``beam``
            here replaces the whole beam of the model for this run: give
            every group in full (a dict with ``groups``, or a
            :class:`~ionforge.desktop.beam.Beam` whose groups have ids). To
            change one group, see
            :func:`~ionforge.desktop.beam.replace_group`.
        :param kind: The run kind; the engine's default is a full simulation.
        :param parent_run_id: A completed run of this model. With
            ``kind="trace_only"``, the run re-traces particles on that run's
            solved field instead of solving the field again.
        """
        value = self._engine._invoke(
            "models.runs.create",
            _given(
                model_id=self._model_id,
                params=_params(params),
                kind=kind,
                parent_run_id=parent_run_id,
            ),
        )
        _parse("models.runs.create", Run, value)
        return _bind(self._engine, Run, value)

    def list(
        self, *, status: RunsListStatus | None = None, limit: int = 25, offset: int = 0
    ) -> Page[RunListItem]:
        """List the model's runs, newest first."""
        value = self._engine._invoke(
            "models.runs.list",
            _given(model_id=self._model_id, status=status, limit=limit, offset=offset),
        )
        return _bound_page(self._engine, "models.runs.list", RunListItem, value)

    def list_autopaginate(
        self, *, status: RunsListStatus | None = None, page_size: int = 25
    ) -> Iterator[RunListItem]:
        """Iterate over every run of the model, fetching pages as needed."""
        return iter(
            _PageIterator(
                lambda offset: self.list(status=status, limit=page_size, offset=offset),
                page_size,
            )
        )


class Models(_Resource):
    """Models in the engine's library."""

    def create(
        self,
        *,
        project_id: str,
        name: str,
        description: str | None = None,
        simulator_type: ModelsCreateSimulatorType | None = None,
        geometry_id: str | None = None,
        params: ModelsRunsCreateParams | Mapping[str, Any] | None = None,
    ) -> Model:
        """Create a model.

        :param params: The model's parameters. ``params["beam"]`` is a dict
            with ``groups`` or a :class:`~ionforge.desktop.beam.Beam` whose
            groups have ids.
        """
        value = self._engine._invoke(
            "models.create",
            _given(
                project_id=project_id,
                name=name,
                description=description,
                simulator_type=simulator_type,
                geometry_id=geometry_id,
                params=_params(params),
            ),
        )
        _parse("models.create", Model, value)
        return _bind(self._engine, Model, value)

    def list(
        self,
        *,
        project_id: str | None = None,
        limit: int = 25,
        offset: int = 0,
        search: str | None = None,
        simulator_type: ModelsCreateSimulatorType | None = None,
    ) -> Page[Model]:
        """List models."""
        value = self._engine._invoke(
            "models.list",
            _given(
                project_id=project_id,
                limit=limit,
                offset=offset,
                search=search,
                simulator_type=simulator_type,
            ),
        )
        return _bound_page(self._engine, "models.list", Model, value)

    def list_autopaginate(
        self,
        *,
        project_id: str | None = None,
        search: str | None = None,
        simulator_type: ModelsCreateSimulatorType | None = None,
        page_size: int = 25,
    ) -> Iterator[Model]:
        """Iterate over every model, fetching pages as needed."""
        return iter(
            _PageIterator(
                lambda offset: self.list(
                    project_id=project_id,
                    limit=page_size,
                    offset=offset,
                    search=search,
                    simulator_type=simulator_type,
                ),
                page_size,
            )
        )

    def get(self, id: str) -> ModelWithCounts:
        """Get a model with its run count."""
        value = self._engine._invoke("models.get", {"id": id})
        _parse("models.get", ModelWithCounts, value)
        return _bind(self._engine, ModelWithCounts, value)

    def update(
        self,
        id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        geometry_id: str | None = None,
        params: ModelsRunsCreateParams | Mapping[str, Any] | None = None,
        expected_revision: str | None = None,
    ) -> Model:
        """Change a model. An argument left as ``None`` is not sent.

        Warning: *params* replaces the model's whole ``params``: a
        section you leave out is removed, and a field you leave out of a
        section gets its default. To change one value, read the model,
        change the value and send all of its params:
        ``{**model.params, "<section>": ...}``.

        A ``beam`` in *params* replaces the whole beam: a dict with every
        group in full, or a :class:`~ionforge.desktop.beam.Beam` whose groups
        have ids.

        To change a model you read, use :meth:`Model.update`, which sends the
        revision it read.

        :param expected_revision: The ``revision`` of the model you read and
            changed. The engine then saves only if the model still has that
            revision. Without it, the last write wins.
        :raises RevisionConflict: when the model has another revision.
        """
        value = self._engine._invoke(
            "models.update",
            _given(
                id=id,
                name=name,
                description=description,
                geometry_id=geometry_id,
                params=_params(params),
                expected_revision=expected_revision,
            ),
        )
        _parse("models.update", Model, value)
        return _bind(self._engine, Model, value)

    def delete(self, id: str) -> None:
        """Delete a model."""
        self._engine._invoke("models.delete", {"id": id})

    def list_templates(
        self, *, search: str | None = None, limit: int = 50, offset: int = 0
    ) -> builtins.list[Model]:
        """List the template models that ship with the app."""
        value = self._engine._invoke(
            "models.listTemplates", _given(search=search, limit=limit, offset=offset)
        )
        return _bound_page(self._engine, "models.listTemplates", Model, value).items

    def clone(
        self,
        *,
        template_id: str,
        project_id: str,
        name: str,
        description: str | None = None,
    ) -> Model:
        """Copy a template model (or any model) into a project."""
        value = self._engine._invoke(
            "models.clone",
            _given(
                template_id=template_id,
                project_id=project_id,
                name=name,
                description=description,
            ),
        )
        _parse("models.clone", Model, value)
        return _bind(self._engine, Model, value)

    def runs(self, model_id: str) -> ModelRuns:
        """Access the runs of one model."""
        return ModelRuns(self._engine, model_id)

    def export(
        self,
        model_id: str,
        path: str | os.PathLike[str],
        *,
        include_runs: bool = True,
        include_fields: bool = False,
        overwrite: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> ModelsExportFileOutput:
        """Export a model to a ``.ionforge`` file the desktop app can open.

        :param path: The file to write. Its folder must exist, and it must be
            outside the library folder.
        :param include_runs: Also export the model's finished runs.
        :param include_fields: Also export the runs' solved fields.
        :param overwrite: Replace an existing file. Otherwise an existing file
            raises :class:`ConflictError`.
        """
        value = self._engine._invoke(
            "models.exportFile",
            {
                "model_id": model_id,
                "include_runs": include_runs,
                "include_fields": include_fields,
                "path": _absolute(path),
                "overwrite": overwrite,
            },
            timeout,
        )
        return _parse("models.exportFile", ModelsExportFileOutput, value)

    def import_from(
        self,
        path: str | os.PathLike[str],
        *,
        project_id: str,
        timeout: TimeoutArg = DEFAULT,
    ) -> ModelWithCounts:
        """Import a ``.ionforge`` file into a project and return the new model.

        :param path: The file. It must be outside the library folder.
        """
        value = self._engine._invoke(
            "models.importFile",
            {"project_id": project_id, "path": _absolute(path)},
            timeout,
        )
        imported = _parse("models.importFile", ModelsImportFileOutput, value)
        return self.get(imported.imported.model_id)


class RunResults(_Resource):
    """Results of one run."""

    def __init__(self, engine: Engine, run_id: str) -> None:
        super().__init__(engine)
        self._run_id = run_id

    def list(self, *, limit: int = 25, offset: int = 0) -> Page[ResultsListItem]:
        """List the run's results.

        A ``completed`` or ``not_within_tolerance`` run has one. Read its
        ``space_charge`` before you use its numbers: ``None`` when the run had
        no space charge, else a ``status`` (``within_tolerance`` or
        ``not_within_tolerance``) and a ``reason``.
        """
        value = self._engine._invoke(
            "results.list", _given(run_id=self._run_id, limit=limit, offset=offset)
        )
        return _page("results.list", ResultsListItem, value)


class Runs(_Resource):
    """Runs in the engine's library."""

    def list(
        self,
        *,
        project_id: str | None = None,
        status: RunsListStatus | None = None,
        statuses: builtins.list[RunsListStatus] | None = None,
        search: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> Page[RunListEntry]:
        """List runs across models, newest first."""
        value = self._engine._invoke(
            "runs.list",
            _given(
                project_id=project_id,
                status=status,
                statuses=statuses,
                search=search,
                limit=limit,
                offset=offset,
            ),
        )
        return _bound_page(self._engine, "runs.list", RunListEntry, value)

    def list_autopaginate(
        self,
        *,
        project_id: str | None = None,
        status: RunsListStatus | None = None,
        page_size: int = 25,
    ) -> Iterator[RunListEntry]:
        """Iterate over every run, fetching pages as needed."""
        return iter(
            _PageIterator(
                lambda offset: self.list(
                    project_id=project_id,
                    status=status,
                    limit=page_size,
                    offset=offset,
                ),
                page_size,
            )
        )

    def get(self, id: str) -> RunDetail:
        """Get a run. A failed run gives its reason in ``error_message``."""
        value = self._engine._invoke("runs.get", {"id": id})
        _parse("runs.get", RunDetail, value)
        return _bind(self._engine, RunDetail, value)

    def wait(
        self, id: str, *, timeout: float | None = None, poll_interval: float = 2.0
    ) -> RunDetail:
        """Wait until a run settles; see :meth:`RunDetail.wait`."""
        return wait_for_run(
            self._engine, id, timeout=timeout, poll_interval=poll_interval
        )

    def cancel(self, id: str) -> Run:
        """Cancel a queued or running run."""
        value = self._engine._invoke("runs.cancel", {"id": id})
        _parse("runs.cancel", Run, value)
        return _bind(self._engine, Run, value)

    def delete(self, id: str) -> None:
        """Delete a run that has ended, with its files and result."""
        self._engine._invoke("runs.delete", {"id": id})

    def delete_files(self, id: str) -> Run:
        """Delete a run's files to free disk space; the run stays listed."""
        value = self._engine._invoke("runs.deleteFiles", {"id": id})
        _parse("runs.deleteFiles", Run, value)
        return _bind(self._engine, Run, value)

    def set_note(self, id: str, note: str | None) -> Run:
        """Set or clear (``None``) the note of a run."""
        value = self._engine._invoke("runs.setNote", {"id": id, "note": note})
        _parse("runs.setNote", Run, value)
        return _bind(self._engine, Run, value)

    def results(self, run_id: str) -> RunResults:
        """Access the results of one run."""
        return RunResults(self._engine, run_id)

    def result_files(self, id: str) -> builtins.list[RunsResultFilesItem]:
        """List the files a ``completed`` or ``not_within_tolerance`` run has.

        ``result`` is the run's full result as JSON; ``field`` is the solved
        field as a NumPy ``.npz`` archive; ``state`` is the final state of
        every launched particle as a text table (see
        :meth:`export_particles`). The engine makes ``field`` when it is
        exported, so its size and sha256 are ``None`` here.
        """
        value = self._engine._invoke("runs.resultFiles", {"id": id})
        return _parse("runs.resultFiles", RunsResultFilesOutput, value).items

    def export_result_file(
        self,
        id: str,
        name: RunsExportResultFileName,
        path: str | os.PathLike[str],
        *,
        overwrite: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> RunsExportResultFileOutput:
        """Write one result file of a run to *path*.

        The run must be ``completed`` or ``not_within_tolerance``; any other
        status raises :class:`ConflictError`.

        :param name: ``"result"`` (JSON), ``"field"`` (NumPy ``.npz``) or
            ``"state"`` (the final state table, as text).
        :param path: The file to write. Its folder must exist, and it must be
            outside the library folder.
        :param overwrite: Replace an existing file. Otherwise an existing file
            raises :class:`ConflictError`.
        :returns: The written file's absolute path, size and sha256, and
            ``notes``: for a ``not_within_tolerance`` run, a line that says
            so; else empty.
        """
        value = self._engine._invoke(
            "runs.exportResultFile",
            {"id": id, "name": name, "path": _absolute(path), "overwrite": overwrite},
            timeout,
        )
        return _parse("runs.exportResultFile", RunsExportResultFileOutput, value)

    def export_particles(
        self,
        id: str,
        path: str | os.PathLike[str],
        kind: RunsExportParticlesKind,
        *,
        overwrite: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> RunsExportParticlesOutput:
        """Write the particles of a run to *path*.

        This calls the engine procedure ``runs.exportParticles``.
        ``"final"`` writes the same table that
        ``export_result_file(id, "state", path)`` writes.

        ``"final"`` and ``"transmitted"`` write a text table in the
        ``ionforge-particles 1`` format, record ``state``: four header lines
        that start with ``#``, then one comma-separated row for each
        particle, in ascending ``particle_id``. The columns are
        ``particle_id``, ``group`` (the index of the particle's group in the
        result's ``summary.groups``), ``termination`` (why the particle
        stopped), ``transmitted`` (1 or 0), the last position ``x, y, z``
        (m) and velocity ``vx, vy, vz`` (m/s), ``t`` (absolute time, s),
        ``t_birth`` (s), ``elapsed`` (flight duration, s), ``mass_amu``,
        ``charge_number`` and ``current_a`` (A, empty when no current is
        stated). For a transmitted particle the state is its state at the
        exit.

        ``"continuation"`` writes the transmitted particles as a particle
        list: the file that :meth:`ParticleLists.import_file` and
        :meth:`ionforge.particles.ParticleList.read` read, to launch them in
        a next run.

        The engine answers :class:`NotFoundError` for a run that has no final
        state table (a run made by an older version of the app),
        :class:`BadRequestError` for ``"transmitted"`` or ``"continuation"``
        when the run transmitted no particle, and :class:`ConflictError` for
        a run that is neither ``completed`` nor ``not_within_tolerance``.

        :param kind: ``"final"`` (every launched particle), ``"transmitted"``
            (the transmitted particles only) or ``"continuation"``.
        :param path: The file to write. A relative path is made absolute
            from the current folder before the call. Its folder must exist,
            and it must be outside the library folder.
        :param overwrite: Replace an existing file. Otherwise an existing file
            raises :class:`ConflictError`.
        :returns: The kind, the written file's absolute path, its number of
            particles, its size, its sha256, and ``notes``: for a
            ``not_within_tolerance`` run, a line that says so; else empty.
        """
        value = self._engine._invoke(
            "runs.exportParticles",
            {"id": id, "kind": kind, "path": _absolute(path), "overwrite": overwrite},
            timeout,
        )
        return _parse("runs.exportParticles", RunsExportParticlesOutput, value)


class ParticleLists(_Resource):
    """Particle lists in the engine's library.

    A particle list is a stored table of launch states (position, velocity,
    birth time, species and optional current of each particle). A beam group
    launches one through :class:`~ionforge.desktop.beam.ParticleListSource`::

        from ionforge.desktop.beam import Asset, Group, ParticleListSource

        entry = engine.particle_lists.list()[0]
        group = Group(
            id="measured",
            name=entry.name,
            source=ParticleListSource(asset=Asset.of(entry)),
        )

    :meth:`import_file` puts a particle list file into the library, and
    :meth:`export_file` writes a stored list to a file. The file format is
    the one :class:`ionforge.particles.ParticleList` writes and reads.
    """

    def list(self) -> builtins.list[ParticleListsListItem]:
        """List the particle lists of the library."""
        value = self._engine._invoke("particleLists.list", {})
        return _parse("particleLists.list", ParticleListsListOutput, value).items

    def get(self, id: str) -> ParticleListsGetOutput:
        """Get one particle list entry: its name, sha256 and row count."""
        value = self._engine._invoke("particleLists.get", {"id": id})
        return _parse("particleLists.get", ParticleListsGetOutput, value)

    def import_file(
        self,
        path: str | os.PathLike[str],
        *,
        name: str | None = None,
        species: Species | Mapping[str, Any] | None = None,
        timeout: TimeoutArg = DEFAULT,
    ) -> ParticleListsImportFileOutput:
        """Read a particle list file and put the list into the library.

        The reply has ``list``, the library entry (as :meth:`get` gives it),
        and ``created``. ``created`` is ``False`` when the library already
        has a list with the same particles: ``list`` is then that entry, and
        *name* is not used. Give the entry to
        :meth:`Asset.of <ionforge.desktop.beam.Asset.of>` to launch the list
        from a beam group.

        The engine checks the file and the name; the SDK does not. A file
        that is not a valid list, or a file the engine cannot read, raises
        :class:`BadRequestError`: the message names the line and the part,
        and ``error.data["particleList"]`` has ``code``, ``line``, ``part``
        and ``limit``. A name that the app does not take (for example a name
        with a leading or trailing space, a control character or a path
        separator) raises :class:`BadRequestError` with the app's message.

        :param path: The file. A relative path is made absolute from the
            current folder before the call. It must be outside the library
            folder.
        :param name: The name of the list. Without it the list takes the name
            of the file.
        :param species: The species of every particle
            (:class:`~ionforge.desktop.beam.Species`, or a mapping with
            ``mass_amu`` and ``charge_number``), for a file that has no
            species columns.
        """
        if isinstance(species, Species):
            species = species.to_wire()
        value = self._engine._invoke(
            "particleLists.importFile",
            _given(path=_absolute(path), name=name, species=species),
            timeout,
        )
        return _parse("particleLists.importFile", ParticleListsImportFileOutput, value)

    def export_file(
        self,
        id: str,
        path: str | os.PathLike[str],
        *,
        overwrite: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> ParticleListsExportFileOutput:
        """Write a particle list of the library to *path*.

        The file has the form the library stores, which
        :meth:`ionforge.particles.ParticleList.read` reads. An unknown *id*
        raises :class:`NotFoundError`.

        :param id: The id of the list (``entry.id``).
        :param path: The file to write. A relative path is made absolute
            from the current folder before the call. Its folder must exist,
            and it must be outside the library folder.
        :param overwrite: Replace an existing file. Otherwise an existing file
            raises :class:`ConflictError`.
        :returns: The written file's absolute path, size and sha256.
        """
        value = self._engine._invoke(
            "particleLists.exportFile",
            {"id": id, "path": _absolute(path), "overwrite": overwrite},
            timeout,
        )
        return _parse("particleLists.exportFile", ParticleListsExportFileOutput, value)
