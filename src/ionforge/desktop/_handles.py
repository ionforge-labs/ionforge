"""Models and runs with methods, and the result of a run."""

from __future__ import annotations

import builtins
import os
import time
from collections.abc import Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal, Self

from pydantic import PrivateAttr, SerializerFunctionWrapHandler, model_serializer

from . import _generated as gen
from ._exceptions import EngineTimeout, RunFailed, UnusableResult
from ._timeouts import DEFAULT, TimeoutArg, _Default

if TYPE_CHECKING:
    from ._engine import Engine

ACTIVE_STATUSES = frozenset({"queued", "running"})
USABLE_STATES = frozenset({"usable", "usable_with_warnings"})
"""The verdict states whose numbers can be used. Any other state is not usable."""
_DEFAULT_POLL = 2.0
_RESULT_COUNTS = frozenset({"n_launched", "n_transmitted"})


class Result:
    """The result of one run, with its verdict.

    :attr:`verdict` and :attr:`warnings` can always be read. Every other
    accessor is a number of the run, and raises :class:`UnusableResult` when
    the verdict state is not ``usable`` or ``usable_with_warnings``. A state
    this SDK does not know counts as not usable. To read the numbers of such
    a result for inspection, get it with ``allow_unusable=True``.
    """

    def __init__(self, item: gen.RunsGetResultItem, *, allow_unusable: bool) -> None:
        self._item = item
        self._allow_unusable = allow_unusable

    @property
    def usable(self) -> bool:
        """Whether the verdict state is ``usable`` or ``usable_with_warnings``."""
        return self._item.verdict.state in USABLE_STATES

    @property
    def _numbers(self) -> gen.RunsGetResultItem:
        if not (self.usable or self._allow_unusable):
            verdict = self._item.verdict
            raise UnusableResult(
                self._item.run_id, verdict.state, verdict.reasons, self._item.warnings
            )
        return self._item

    @property
    def id(self) -> str:
        """The id of the result."""
        return self._item.id

    @property
    def run_id(self) -> str:
        """The id of the run."""
        return self._item.run_id

    @property
    def created_at(self) -> datetime:
        """When the result was stored."""
        return self._item.created_at

    @property
    def verdict(self) -> gen.RunsGetResultItemVerdict:
        """Whether the numbers can be used: ``state`` and ``reasons``."""
        return self._item.verdict

    @property
    def warnings(self) -> list[gen.RunsGetResultItemWarnings]:
        """The problems that limit the result, each with a reason and a message."""
        return self._item.warnings

    @property
    def summary(self) -> gen.RunsGetResultItemSummary | None:
        """The statistics of the run, such as ``transmission``.

        A statistic with too few particles is ``None``. ``summary.groups``
        has the same statistics for each beam group.
        """
        return self._numbers.summary

    @property
    def distributions(self) -> gen.RunsGetResultItemDistributions | None:
        """A histogram of each per-particle value, for all particles and per group."""
        return self._numbers.distributions

    @property
    def quantities(self) -> gen.RunsGetResultItemQuantities | None:
        """The quantities of the result, each with its label, unit and definition."""
        return self._numbers.quantities

    @property
    def termination_counts(self) -> gen.RunsGetResultItemTerminationCounts | None:
        """How many particles stopped for each reason."""
        return self._numbers.termination_counts

    @property
    def particle_ends(self) -> gen.RunsGetResultItemParticleEnds:
        """Where the particles ended."""
        return self._numbers.particle_ends

    @property
    def detector(self) -> gen.RunsGetResultItemDetector | None:
        """The rule that counted a particle as transmitted, when recorded."""
        return self._numbers.detector

    @property
    def layout(self) -> gen.RunsGetResultItemLayout | None:
        """The layout of the run that the result belongs to."""
        return self._numbers.layout

    @property
    def solver_metadata(self) -> Any:
        """What the solver recorded about the run."""
        return self._numbers.solver_metadata

    @property
    def size_bytes(self) -> int | None:
        """The size of the result file in bytes."""
        return self._numbers.size_bytes

    def __repr__(self) -> str:
        return f"Result(run_id={self.run_id!r}, verdict={self.verdict.state!r})"


class _ModelActions:
    if TYPE_CHECKING:
        id: str
        revision: str
        _engine: Engine

    def run(
        self,
        *,
        params: Mapping[str, Any] | None = None,
        kind: gen.RunsStartKind | None = None,
        parent_run_id: str | None = None,
        reproduce_run_id: str | None = None,
        expected_revision: str | None = None,
        client_request_id: str | None = None,
    ) -> Run:
        """Start a run of this model and return it without waiting.

        See :meth:`Runs.start` for the parameters. To start the run only if
        the model is still as this snapshot read it, pass
        ``expected_revision=model.revision``.
        """
        return self._engine.runs.start(
            self.id,
            params=params,
            kind=kind,
            parent_run_id=parent_run_id,
            reproduce_run_id=reproduce_run_id,
            expected_revision=expected_revision,
            client_request_id=client_request_id,
        )

    def check(
        self,
        *,
        kind: gen.ModelsCheckKind | None = None,
        parent_run_id: str | None = None,
        params: Mapping[str, Any] | None = None,
        draft: Mapping[str, Any] | None = None,
        expected_revision: str | None = None,
    ) -> gen.ModelsCheckOutput:
        """Ask whether a run of this model would start, without starting it.

        See :meth:`Models.check` for the parameters and the reply.
        """
        return self._engine.models.check(
            self.id,
            kind=kind,
            parent_run_id=parent_run_id,
            params=params,
            draft=draft,
            expected_revision=expected_revision,
        )

    def update(
        self,
        *,
        name: str | None = None,
        description: str | None | _Default = DEFAULT,
        params: Mapping[str, Any] | None = None,
        notices: builtins.list[Mapping[str, Any]] | None = None,
        force: bool = False,
    ) -> Model:
        """Change this model and return its new state.

        *params* is a patch: the engine changes only the keys you send. See
        :meth:`Models.update`. To replace all of ``params``, use
        :meth:`set_params`.

        Sends the ``revision`` of this snapshot, so the engine refuses the
        change when another writer changed the model since it was read. An
        argument left out is not sent.

        :param description: The new description. ``None`` clears it.
        :param force: Save without the revision check: the last write wins.
        :raises RevisionConflict: when the model changed since this snapshot
            was read. Nothing was saved: read the model again with
            ``engine.models.get``, then make the change.
        """
        return self._engine.models.update(
            self.id,
            name=name,
            description=description,
            params=params,
            notices=notices,
            expected_revision=None if force else self.revision,
        )

    def set_params(self, params: Mapping[str, Any]) -> Model:
        """Replace all of this model's ``params`` and return its new state.

        A section you leave out of *params* is removed from the model. Sends
        the ``revision`` of this snapshot: see :meth:`Models.set_params`.
        """
        return self._engine.models.set_params(
            self.id, params=params, expected_revision=self.revision
        )

    def get_geometry(self) -> gen.ModelsGetGeometryOutput:
        """Read the geometry this model has now, with the model's revision."""
        return self._engine.models.get_geometry(self.id)

    def set_geometry(
        self, geometry: Any, *, params: Mapping[str, Any] | None = None
    ) -> Model:
        """Replace this model's geometry and return the model's new state.

        Sends the ``revision`` of this snapshot: see
        :meth:`Models.set_geometry`.
        """
        return self._engine.models.set_geometry(
            self.id, geometry=geometry, params=params, expected_revision=self.revision
        )

    def set_voltage(
        self,
        electrode_name: str | None,
        voltage_v: float | None,
        *,
        electrode_id: str | None = None,
        force: bool = False,
    ) -> gen.ModelsSetVoltageOutput:
        """Set the voltage of one electrode of this model's geometry.

        Sends the ``revision`` of this snapshot, and then sets the snapshot's
        ``revision`` to the one the engine answers. So several changes through
        one snapshot work, and ``model.revision`` names the model as this
        script last wrote it.

        :param electrode_name: The electrode's name, or ``None`` with
            *electrode_id*.
        :param voltage_v: The voltage in volts, or ``None`` for no voltage.
        :param electrode_id: The electrode's id, in place of its name.
        :param force: Save without the revision check: the last write wins.
        :returns: The model's new ``revision``, and the names of the
            electrodes that have no voltage.
        :raises RevisionConflict: when the model changed since this snapshot
            was read. Nothing was saved.
        """
        reply = self._engine.models.set_voltage(
            self.id,
            electrode_name=electrode_name,
            electrode_id=electrode_id,
            voltage_v=voltage_v,
            expected_revision=None if force else self.revision,
        )
        self.revision = reply.revision
        return reply

    def export_file(
        self,
        path: str | os.PathLike[str],
        *,
        include: builtins.list[Literal["runs", "field"]] | None = None,
        overwrite: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> gen.ModelsExportFileOutput:
        """Export this model to a ``.ionforge`` file the desktop app can open.

        See :meth:`Models.export_file` for the parameters.
        """
        return self._engine.models.export_file(
            self.id, path, include=include, overwrite=overwrite, timeout=timeout
        )

    def export_scene(
        self,
        path: str | os.PathLike[str],
        *,
        overwrite: bool = False,
        n_segments: int | None = None,
        sweep_rad: float | None = None,
        depth_m: float | None = None,
        timeout: TimeoutArg = DEFAULT,
    ) -> gen.ModelsExportSceneOutput:
        """Write this model's geometry as a 3D scene (``.glb``).

        See :meth:`Models.export_scene` for the parameters.
        """
        return self._engine.models.export_scene(
            self.id,
            path,
            overwrite=overwrite,
            n_segments=n_segments,
            sweep_rad=sweep_rad,
            depth_m=depth_m,
            timeout=timeout,
        )


class Model(gen.ModelsCreateOutput, _ModelActions):
    """A model as the engine returned it, with methods.

    The fields are a snapshot: they do not change when the model changes in
    the library, except ``revision`` after :meth:`set_voltage`.
    """

    _engine: Engine = PrivateAttr()


class ModelWithCounts(gen.ModelsGetOutput, _ModelActions):
    """A model as ``models.get`` returns it: with its run counts, and methods."""

    _engine: Engine = PrivateAttr()


class _RunActions:
    if TYPE_CHECKING:
        id: str
        status: str
        error: Any
        _engine: Engine

    def refresh(self) -> RunDetail:
        """Read the run again and return its current state."""
        return self._engine.runs.get(self.id)

    def wait(
        self, timeout: float | None = None, *, poll_interval: float = _DEFAULT_POLL
    ) -> RunDetail:
        """Wait until the run ends and return its final state.

        Wakes on the engine's ``run.updated`` events. As a fallback for a
        missed event, it also reads the run every *poll_interval* seconds.

        :param timeout: Seconds to wait. ``None`` waits without a limit.
        :param poll_interval: Seconds between fallback reads.
        :raises EngineTimeout: when the run has not ended within *timeout*.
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
        get the final state. A status says how the run ended. Whether its
        numbers can be used is the verdict of its result: see :meth:`result`.

        :raises RunFailed: with the status and the run's error.
        """
        if self.status != "completed":
            raise RunFailed(self.id, str(self.status), self.error)
        return self

    def result(self, *, allow_unusable: bool = False) -> Result:
        """Return the result of a completed run.

        The verdict and the warnings of the result can always be read. Its
        numbers raise :class:`UnusableResult` when the verdict is not usable,
        unless *allow_unusable* is true. See :meth:`Runs.get_result`.

        :raises RunFailed: when this snapshot's status is not ``completed``.
        """
        self.raise_for_status()
        return self._engine.runs.get_result(self.id, allow_unusable=allow_unusable)

    def list_files(self) -> list[gen.RunsListFilesItem]:
        """List the files of this run (see :meth:`Runs.list_files`)."""
        return self._engine.runs.list_files(self.id)

    def update(self, *, note: str | None | _Default = DEFAULT) -> Run:
        """Change the note of this run (see :meth:`Runs.update`)."""
        return self._engine.runs.update(self.id, note=note)

    def delete_files(self, *, include_inputs: bool = False) -> Run:
        """Delete the files of this run (see :meth:`Runs.delete_files`)."""
        return self._engine.runs.delete_files(self.id, include_inputs=include_inputs)

    def export_result(
        self,
        path: str | os.PathLike[str],
        *,
        overwrite: bool = False,
        allow_unusable: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> gen.RunsExportResultOutput:
        """Write the result file of this run to *path*.

        See :meth:`Runs.export_result` for the parameters.
        """
        return self._engine.runs.export_result(
            self.id,
            path,
            overwrite=overwrite,
            allow_unusable=allow_unusable,
            timeout=timeout,
        )

    def export_field(
        self,
        path: str | os.PathLike[str],
        *,
        overwrite: bool = False,
        allow_unusable: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> gen.RunsExportFieldOutput:
        """Write the solved field of this run to *path*.

        See :meth:`Runs.export_field` for the parameters.
        """
        return self._engine.runs.export_field(
            self.id,
            path,
            overwrite=overwrite,
            allow_unusable=allow_unusable,
            timeout=timeout,
        )

    def export_particles(
        self,
        path: str | os.PathLike[str],
        kind: gen.RunsExportParticlesKind,
        *,
        overwrite: bool = False,
        allow_unusable: bool = False,
        timeout: TimeoutArg = DEFAULT,
    ) -> gen.RunsExportParticlesOutput:
        """Write the particles of this run to *path*.

        *kind* is ``"final"``, ``"exit"`` or ``"continuation"``. See
        :meth:`Runs.export_particles` for the files and the parameters.
        """
        return self._engine.runs.export_particles(
            self.id,
            path,
            kind,
            overwrite=overwrite,
            allow_unusable=allow_unusable,
            timeout=timeout,
        )

    def export_scene(
        self,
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
        """Write this run as a 3D scene (``.glb``).

        See :meth:`Runs.export_scene` for the parameters.
        """
        return self._engine.runs.export_scene(
            self.id,
            path,
            overwrite=overwrite,
            n_segments=n_segments,
            sweep_rad=sweep_rad,
            depth_m=depth_m,
            max_trajectories=max_trajectories,
            trajectories=trajectories,
            field=field,
            field_slice=field_slice,
            allow_unusable=allow_unusable,
            timeout=timeout,
        )


class Run(gen.RunsStartOutput, _RunActions):
    """A run as the engine returned it, with methods. The fields are a snapshot."""

    _engine: Engine = PrivateAttr()


class RunDetail(gen.RunsGetOutput, _RunActions):
    """A run as ``runs.get`` returns it, with methods.

    It has the run's ``verdict`` and ``result_state``. The numbers of the
    run are in its result: see :meth:`result`.
    """

    _engine: Engine = PrivateAttr()


class RunListEntry(gen.RunsListItem, _RunActions):
    """A run in a list of runs, with methods.

    ``n_launched`` and ``n_transmitted`` are numbers of the run's result.
    Reading them raises :class:`UnusableResult` when ``verdict_state`` is
    not ``usable`` or ``usable_with_warnings``, unless the list was read
    with ``allow_unusable=True``. They are ``None`` for a run with no result.
    In that state they are also left out of ``repr``, iteration, equality
    and ``model_dump``.
    """

    _engine: Engine = PrivateAttr()
    _allow_unusable: bool = PrivateAttr(default=False)

    def _counts_blocked(self) -> bool:
        get = super().__getattribute__
        state = get("verdict_state")
        private = get("__pydantic_private__") or {}
        return (
            state is not None
            and state not in USABLE_STATES
            and not private.get("_allow_unusable", False)
        )

    def __getattribute__(self, name: str) -> Any:
        if name in _RESULT_COUNTS and self._counts_blocked():
            get = super().__getattribute__
            raise UnusableResult(
                get("id"), get("verdict_state"), [], get("warning_summary")
            )
        return super().__getattribute__(name)

    def __repr_args__(self) -> Any:
        blocked = self._counts_blocked()
        for name, value in super().__repr_args__():
            if not (blocked and name in _RESULT_COUNTS):
                yield name, value

    def __iter__(self) -> Any:
        blocked = self._counts_blocked()
        for name, value in super().__iter__():
            if not (blocked and name in _RESULT_COUNTS):
                yield name, value

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, RunListEntry):
            return super().__eq__(other)
        if not (self._counts_blocked() or other._counts_blocked()):
            return super().__eq__(other)
        return type(self) is type(other) and self.model_dump() == other.model_dump()

    @model_serializer(mode="wrap")
    def _hide_blocked_counts(self, handler: SerializerFunctionWrapHandler) -> Any:
        data = handler(self)
        if self._counts_blocked() and isinstance(data, dict):
            for name in _RESULT_COUNTS:
                data.pop(name, None)
        return data


def wait_for_run(
    engine: Engine,
    run_id: str,
    *,
    timeout: float | None,
    poll_interval: float,
) -> RunDetail:
    """Wait on ``run.updated`` events, with a slow polling fallback."""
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
