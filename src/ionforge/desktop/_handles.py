"""Engine replies for models and runs, with methods that act on them.

Each class here is the generated model of a reply plus methods. A reply is a
snapshot: a method that changes the item returns a new object.
"""

from __future__ import annotations

import os
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Self

from pydantic import PrivateAttr

from . import _generated as gen
from ._exceptions import EngineTimeout, NotFoundError, RunFailed
from ._timeouts import DEFAULT, TimeoutArg

if TYPE_CHECKING:
    from ._engine import Engine
    from ._generated import (
        GeometriesUpdateOutput,
        ModelsExportFileOutput,
        ModelsRunsCreateKind,
        ModelsRunsCreateParams,
        ResultsListItem,
        RunsExportResultFileName,
        RunsExportResultFileOutput,
        RunsResultFilesItem,
    )

ACTIVE_STATUSES = frozenset({"queued", "running"})
"""Run statuses that have not settled yet; every other status is final."""

_DEFAULT_POLL = 2.0


class _ModelActions:
    if TYPE_CHECKING:
        id: str
        geometry_id: str | None
        revision: str
        _engine: Engine

    def run(
        self,
        *,
        params: ModelsRunsCreateParams | dict[str, Any] | None = None,
        kind: ModelsRunsCreateKind | None = None,
        parent_run_id: str | None = None,
    ) -> Run:
        """Start a run of this model and return it without waiting.

        :param params: Parameter overrides for this run only. By default the
            run uses the model's parameters. A ``beam`` here replaces the
            whole beam for this run: see :meth:`ModelRuns.create`.
        :param kind: The run kind; the engine's default is a full simulation.
        :param parent_run_id: A completed run of this model. With
            ``kind="trace_only"``, the run re-traces particles on that run's
            solved field instead of solving the field again.
        """
        return self._engine.models.runs(self.id).create(
            params=params, kind=kind, parent_run_id=parent_run_id
        )

    def update(
        self,
        *,
        name: str | None = None,
        description: str | None = None,
        geometry_id: str | None = None,
        params: ModelsRunsCreateParams | Mapping[str, Any] | None = None,
        force: bool = False,
    ) -> Model:
        """Change this model and return its new state.

        Sends the ``revision`` of this snapshot, so the engine refuses the
        change when another writer changed the model since it was read. An
        argument left as ``None`` is not sent.

        Warning: *params* replaces the model's whole ``params``, so a
        section you leave out is removed. To change one value, send
        ``{**self.params, "<section>": ...}``; see :meth:`Models.update`.

        :param force: Save without the revision check: the last write wins.
        :raises RevisionConflict: when the model changed since this snapshot
            was read. Nothing was saved: read the model again with
            ``engine.models.get``, then make the change.
        """
        return self._engine.models.update(
            self.id,
            name=name,
            description=description,
            geometry_id=geometry_id,
            params=params,
            expected_revision=None if force else self.revision,
        )

    def set_voltage(
        self, group: str, voltage: float | None, *, force: bool = False
    ) -> GeometriesUpdateOutput:
        """Set the voltage of an electrode group of this model's geometry.

        *group* matches a group's name or id; every group that matches is set.
        The change is saved on the geometry, which every model that uses that
        geometry shares. A model made with ``models.clone`` gets its own copy
        of the geometry.

        Reads the geometry, changes the voltage and saves the geometry with
        the revision it read, so a change that another writer saves in
        between is not lost.

        :param group: The group name or id.
        :param voltage: The voltage in volts, or ``None`` for no voltage.
        :param force: Save without the revision check: the last write wins.
        :returns: The updated geometry.
        :raises ValueError: when the model has no geometry.
        :raises KeyError: when no group matches.
        :raises RevisionConflict: when another writer changed the geometry
            between the read and the save. Nothing was saved: call
            ``set_voltage`` again.
        """
        if self.geometry_id is None:
            raise ValueError(f"model {self.id} has no geometry")
        engine = self._engine
        geometry = engine.geometries.get(self.geometry_id, include_data=True)
        if geometry.geometry_data is None:
            raise ValueError(f"geometry {self.geometry_id} has no data")
        data = geometry.geometry_data.model_dump(
            mode="json", by_alias=True, exclude_unset=True
        )
        groups = data.get("groups", [])
        matched = [g for g in groups if group in (g.get("id"), g.get("name"))]
        if not matched:
            names = ", ".join(repr(g.get("name")) for g in groups)
            raise KeyError(
                f"no group {group!r} in the model's geometry; groups: {names}"
            )
        for item in matched:
            item["voltage"] = voltage
        return engine.geometries.update(
            self.geometry_id,
            geometry_data=data,
            expected_revision=None if force else geometry.revision,
        )

    def export(
        self,
        path: str | os.PathLike[str],
        *,
        include_runs: bool = True,
        include_fields: bool = False,
        overwrite: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> ModelsExportFileOutput:
        """Export this model to a ``.ionforge`` file the desktop app can open.

        See :meth:`Models.export` for the parameters.
        """
        return self._engine.models.export(
            self.id,
            path,
            include_runs=include_runs,
            include_fields=include_fields,
            overwrite=overwrite,
            timeout=timeout,
        )


class Model(gen.ModelsUpdateOutput, gen.ModelsCreateOutput, _ModelActions):
    """A model, with methods to run, change and export it.

    ``revision`` changes when the model's name, description, params or
    geometry id change; a change of the geometry's data, such as a voltage,
    changes the geometry's ``revision`` instead. ``geometry_revision`` is set
    only on the reply of :meth:`Models.update`.
    """

    _engine: Engine = PrivateAttr()


class ModelWithCounts(gen.ModelsGetOutput, _ModelActions):
    """A model with its run count, with methods to run, change and export it."""

    _engine: Engine = PrivateAttr()


class _RunActions:
    if TYPE_CHECKING:
        id: str
        status: str
        error_message: str | None
        _engine: Engine

    def refresh(self) -> RunDetail:
        """Read the run again and return its current state."""
        return self._engine.runs.get(self.id)

    def wait(
        self, timeout: float | None = None, *, poll_interval: float = _DEFAULT_POLL
    ) -> RunDetail:
        """Wait until the run settles and return its final state.

        Wakes on the engine's ``run://updated`` events. As a fallback for a
        missed event, it also reads the run every *poll_interval* seconds.

        :param timeout: Seconds to wait. ``None`` waits without a limit.
        :param poll_interval: Seconds between fallback reads.
        :raises EngineTimeout: when the run has not settled within *timeout*.
        :raises EngineExited: when the engine exits first.
        """
        return self._engine.runs.wait(
            self.id, timeout=timeout, poll_interval=poll_interval
        )

    def cancel(self) -> Run:
        """Cancel the run if it is queued or running; return its new state."""
        return self._engine.runs.cancel(self.id)

    def raise_for_status(self) -> Self:
        """Return this run if its status is ``completed``, else raise.

        This checks the status in this snapshot. Call :meth:`wait` first to
        get the final state. A run that ended ``not_within_tolerance`` raises
        too: its space-charge field did not reach the requested tolerance.
        Its result is kept, marked in ``space_charge``, and
        ``engine.runs.results(run.id).list()`` still reads it.

        :raises RunFailed: with the status and the engine's ``errorMessage``.
        """
        if self.status != "completed":
            raise RunFailed(self.id, str(self.status), self.error_message)
        return self

    def result(self) -> ResultsListItem:
        """Return the result of a completed run.

        ``result.summary`` has the statistics of all particles
        (``transmission``, ``spot_fwhm_m``, ``exit_energy_mean_ev`` and so
        on; a statistic with too few samples is ``None``) and
        ``result.summary.groups``, one entry for each beam group in beam
        order with the group's ``name`` and the same statistics.
        ``result.distributions`` has a histogram of each observable for all
        particles, and ``result.distributions.groups`` the same for each
        group; a histogram with no sample is ``None``. A width named FWHM is
        2.3548200450309493 times the standard deviation. The result also has
        the warnings and the transmission rule of the run.

        For a run that a version of the app before 0.2.0-pre.7 made,
        ``summary.domain`` is ``None`` and both ``groups`` lists are empty.

        :raises RunFailed: when this snapshot's status is not ``completed``,
            ``not_within_tolerance`` included (see :meth:`raise_for_status`).
        :raises NotFoundError: when the run has no result.
        """
        self.raise_for_status()
        page = self._engine.runs.results(self.id).list(limit=1)
        if not page.items:
            raise NotFoundError(
                f"run {self.id} has no result",
                path="results.list",
                code="NOT_FOUND",
                status=404,
            )
        return page.items[0]

    def result_files(self) -> list[RunsResultFilesItem]:
        """List the files of this run (see :meth:`Runs.result_files`)."""
        return self._engine.runs.result_files(self.id)

    def export_result_file(
        self,
        name: RunsExportResultFileName,
        path: str | os.PathLike[str],
        *,
        overwrite: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> RunsExportResultFileOutput:
        """Write one result file of this run to *path*.

        See :meth:`Runs.export_result_file` for the parameters.
        """
        return self._engine.runs.export_result_file(
            self.id, name, path, overwrite=overwrite, timeout=timeout
        )

    def export_particles(
        self,
        path: str | os.PathLike[str],
        kind: gen.RunsExportParticlesKind,
        *,
        overwrite: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> gen.RunsExportParticlesOutput:
        """Write the particles of this run to *path*.

        *kind* is ``"final"``, ``"transmitted"`` or ``"continuation"``. See
        :meth:`Runs.export_particles` for the files and the parameters.
        """
        return self._engine.runs.export_particles(
            self.id, path, kind, overwrite=overwrite, timeout=timeout
        )


class Run(gen.ModelsRunsCreateOutput, _RunActions):
    """A run, as a create, cancel or note call returns it, with methods."""

    _engine: Engine = PrivateAttr()


class RunDetail(gen.RunsGetOutput, _RunActions):
    """A run with its full detail (``runs.get``), with methods."""

    _engine: Engine = PrivateAttr()


class RunListEntry(gen.RunsListItem, _RunActions):
    """A run as :meth:`Runs.list` returns it, with methods."""

    _engine: Engine = PrivateAttr()


class RunListItem(gen.ModelsRunsListItem, _RunActions):
    """A run as :meth:`ModelRuns.list` returns it, with methods."""

    _engine: Engine = PrivateAttr()


def wait_for_run(
    engine: Engine,
    run_id: str,
    *,
    timeout: float | None,
    poll_interval: float,
) -> RunDetail:
    """Wait on ``run://updated`` events, with a slow polling fallback."""
    if poll_interval <= 0:
        raise ValueError("poll_interval must be > 0")
    conn = engine._conn
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        seen = conn.update_count(run_id)
        run = engine.runs.get(run_id)
        if run.status not in ACTIVE_STATUSES:
            return run
        step = poll_interval
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise EngineTimeout(
                    f"run {run_id} is still {run.status} after {timeout:g} s"
                )
            step = min(step, remaining)
        conn.wait_for_update(run_id, seen, step)
