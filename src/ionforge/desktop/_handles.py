"""Engine replies for models and runs, with methods that act on them.

Each class here is the generated model of a reply plus methods. A reply is a
snapshot: a method that changes the item returns a new object.
"""

from __future__ import annotations

import os
import time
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
            run uses the model's parameters.
        :param kind: The run kind; the engine's default is a full simulation.
        :param parent_run_id: A completed run of this model. With
            ``kind="trace_only"``, the run re-traces particles on that run's
            solved field instead of solving the field again.
        """
        return self._engine.models.runs(self.id).create(
            params=params, kind=kind, parent_run_id=parent_run_id
        )

    def set_voltage(self, group: str, voltage: float | None) -> GeometriesUpdateOutput:
        """Set the voltage of an electrode group of this model's geometry.

        *group* matches a group's name or id; every group that matches is set.
        The change is saved on the geometry, which every model that uses that
        geometry shares. A model made with ``models.clone`` gets its own copy
        of the geometry.

        :param group: The group name or id.
        :param voltage: The voltage in volts, or ``None`` for no voltage.
        :returns: The updated geometry.
        :raises ValueError: when the model has no geometry.
        :raises KeyError: when no group matches.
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
        return engine.geometries.update(self.geometry_id, geometry_data=data)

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


class Model(gen.ModelsCreateOutput, _ModelActions):
    """A model, with methods to run, change and export it."""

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
        get the final state.

        :raises RunFailed: with the status and the engine's ``errorMessage``.
        """
        if self.status != "completed":
            raise RunFailed(self.id, str(self.status), self.error_message)
        return self

    def result(self) -> ResultsListItem:
        """Return the result of a completed run.

        The result has the run's summary (``result.summary``, a dict of the
        solver's metrics, such as ``transmission``: each value is a number,
        ``None``, a list of numbers, or a dict of such lists), the warnings,
        and histograms of the particle distributions.

        :raises RunFailed: when this snapshot's status is not ``completed``.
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
        """List the files of a completed run (see :meth:`Runs.result_files`)."""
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
