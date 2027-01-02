"""Exceptions raised by :mod:`ionforge.desktop`."""

from __future__ import annotations

from typing import Any

BUSY_MESSAGE = "This library is open in another IonForge process"


class EngineError(Exception):
    """Base class of every error raised by :mod:`ionforge.desktop`."""


class EngineNotFound(EngineError):
    """No engine executable was found, or the given one does not exist."""

    def __init__(self, message: str, *, searched: list[str] | None = None) -> None:
        super().__init__(message)
        self.searched: list[str] = list(searched or [])
        """Every place that was checked, in order."""


class EngineExited(EngineError):
    """The engine process exited, or exited before a call got its reply."""

    def __init__(
        self, message: str, *, exit_code: int | None, stderr_tail: str = ""
    ) -> None:
        detail = message
        if exit_code is not None:
            detail += f" (exit code {exit_code})"
        if stderr_tail:
            detail += f"\nengine stderr:\n{stderr_tail}"
        super().__init__(detail)
        self.exit_code = exit_code
        """The exit code of the engine, or ``None`` when it is not known."""
        self.stderr_tail = stderr_tail
        """The last lines the engine wrote to standard error."""


class LibraryBusy(EngineExited):
    """The library folder is open in another IonForge process.

    One library folder can be open in one process at a time: the desktop app
    window or one engine. Close the app or the other script, or use another
    library folder.
    """


class ProtocolMismatch(EngineError):
    """The app and the SDK do not speak the same protocol.

    The SDK works with an app of the same protocol major whose protocol minor
    is at or above the SDK's. The message says which side to update.
    """

    def __init__(
        self,
        engine_protocol: int,
        supported: tuple[int, ...],
        *,
        minor: int | None,
        required_minor: int,
        app_version: str | None,
        sdk_version: str | None,
    ) -> None:
        self.engine_protocol = engine_protocol
        """The protocol major the app reported."""
        self.supported = supported
        """The protocol majors this SDK speaks."""
        self.protocol_minor = minor
        """The protocol minor the app reported, or ``None`` when it gave none."""
        self.required_minor = required_minor
        """The lowest protocol minor this SDK works with."""
        self.app_version = app_version
        """The version of the app, when it reported one."""
        self.sdk_version = sdk_version
        """The version of this SDK, when it is installed as a package."""
        major = supported[0]
        if engine_protocol > major:
            advice = "Update the SDK: pip install --upgrade ionforge."
        else:
            advice = (
                "Update the IonForge desktop app to 0.2.0-pre.17 or later. "
                "For IonForge desktop 0.2.0-pre.15 to 0.2.0-pre.16, install "
                "ionforge 0.11.0. For IonForge desktop 0.2.0-pre.12 to "
                "0.2.0-pre.14, install ionforge 0.10.0. For IonForge desktop "
                "0.2.0-pre.11, install "
                "ionforge 0.9.1."
            )
        reported = (
            str(engine_protocol) if minor is None else f"{engine_protocol}.{minor}"
        )
        super().__init__(
            f"IonForge desktop {app_version or '(unknown version)'} speaks engine "
            f"protocol {reported}. ionforge {sdk_version or '(unknown version)'} "
            f"needs protocol {major}.{required_minor} or a later minor of "
            f"protocol {major}. {advice}"
        )


class ProtocolError(EngineError):
    """The engine sent a reply that does not match the protocol of this SDK.

    The cause (``__cause__``) holds the validation error.
    """

    def __init__(self, procedure: str, reason: str) -> None:
        super().__init__(f"{procedure}: the engine's reply does not match: {reason}")
        self.procedure = procedure
        """The procedure of the call."""
        self.reason = reason
        """A short description of the first mismatch."""


class EngineTimeout(EngineError, TimeoutError):
    """A wait on the engine passed its timeout.

    For a call, the engine may still do the work and answer later; the late
    reply is dropped.
    """


class RunFailed(EngineError):
    """A run ended in a state other than ``completed``."""

    def __init__(self, run_id: str, status: str, error: Any = None) -> None:
        message = getattr(error, "message", None)
        text = f"run {run_id} is {status}"
        if message:
            text += f": {message}"
        super().__init__(text)
        self.run_id = run_id
        """The id of the run."""
        self.status = status
        """The status of the run."""
        self.error = error
        """The run's error object as the engine gave it, or ``None``."""
        self.reason: str | None = getattr(error, "reason", None)
        """The reason id of the run's error, such as ``run.failed.time_limit``."""
        self.error_message: str | None = message
        """The message of the run's error, for a person."""


def reason_matches(reason: str, pattern: str) -> bool:
    """Whether *reason* is *pattern* or a child of it, by whole dot segment.

    ``model.revision_conflict`` matches ``model.revision_conflict`` and
    ``model``. It does not match ``model.rev``.
    """
    return reason == pattern or reason.startswith(pattern + ".")


class EngineCallError(EngineError):
    """The engine answered a call with an error.

    The attributes are the keys of the engine's error object. Branch on
    :attr:`code` (by catching the subclass) and on :attr:`reason` (with
    :meth:`matches`). The message is for a person and can change.
    """

    def __init__(
        self,
        message: str,
        *,
        procedure: str,
        code: str,
        reason: str,
        hint: str | None = None,
        path: str | None = None,
        data: dict[str, Any] | None = None,
        also: list[dict[str, Any]] | None = None,
    ) -> None:
        text = f"{procedure}: {message}"
        if hint:
            text += f" {hint}"
        super().__init__(f"{text} [{reason}]")
        self.procedure = procedure
        """The procedure that was called, such as ``runs.start``."""
        self.code = code
        """``invalid``, ``not_found``, ``conflict``, ``forbidden`` or ``internal``."""
        self.reason = reason
        """The reason id: dotted words, such as ``model.revision_conflict``."""
        self.message = message
        """Text for a person."""
        self.hint = hint
        """Text that says what to do, or ``None``."""
        self.path = path
        """The input key the error is about, or ``None``."""
        self.data: dict[str, Any] = {} if data is None else data
        """The facts of this reason. Empty when the reason has none."""
        self.also: list[dict[str, Any]] = [] if also is None else also
        """The other faults of the same call, each with the keys above."""

    def matches(self, reason: str) -> bool:
        """Whether this error's reason is *reason* or a child of it.

        The match is by whole dot segment: an error with the reason
        ``model.revision_conflict`` matches ``"model.revision_conflict"`` and
        ``"model"``, and does not match ``"model.rev"``.
        """
        return reason_matches(self.reason, reason)


class InvalidError(EngineCallError):
    """Code ``invalid``: the input is wrong, or the engine refuses the request."""


class NotFoundError(EngineCallError):
    """Code ``not_found``: the id does not exist, or the procedure is unknown."""


class ConflictError(EngineCallError):
    """Code ``conflict``: the stored state does not allow the call."""


class ForbiddenError(EngineCallError):
    """Code ``forbidden``: the procedure or the field is not open to scripts."""


class InternalError(EngineCallError):
    """Code ``internal``: the engine failed. Part of the call may be done."""


class RevisionConflict(ConflictError):
    """Reason ``model.revision_conflict``: the model changed since it was read.

    Nothing was saved. Read the model again, then make the change.
    """


class ResultNotRequested(ConflictError):
    """Reason ``run.wrong_state.result_not_requested``: the run made no result.

    A ``field_only`` run solves a field and traces no particle.
    """


class ResultDeleted(ConflictError):
    """Reason ``run.wrong_state.result_deleted``: the result went with the files."""


class ResultMissing(ConflictError):
    """Reason ``run.wrong_state.result_missing``: the run has no result.

    The run should have a result and has none.
    """


class UnusableResult(EngineError):
    """The numbers of a result were read, and its verdict does not allow it.

    A result is usable when its verdict state is ``usable`` or
    ``usable_with_warnings``. Any other state, a state this SDK does not
    know included, is not usable. The verdict and the warnings are the
    engine's. To read the numbers anyway, for inspection, pass
    ``allow_unusable=True`` to the call that read the result.
    """

    def __init__(self, run_id: str, state: str | None, reasons: Any, warnings: Any):
        self.run_id = run_id
        """The id of the run."""
        self.state = state
        """The verdict state, such as ``not_usable``."""
        self.reasons = reasons
        """The reasons of the verdict, each with ``reason`` and ``message``."""
        self.warnings = warnings
        """The warnings of the result, as the call that read it gave them."""
        text = f"the result of run {run_id} is {state or 'of no known verdict'}"
        messages = [
            m for m in (getattr(r, "message", None) for r in reasons or []) if m
        ]
        if messages:
            text += ": " + " ".join(messages)
        super().__init__(
            f"{text.rstrip('.')}. Its numbers are not a measurement. "
            "Pass allow_unusable=True to read them for inspection."
        )


ERROR_CLASSES: dict[str, type[EngineCallError]] = {
    "invalid": InvalidError,
    "not_found": NotFoundError,
    "conflict": ConflictError,
    "forbidden": ForbiddenError,
    "internal": InternalError,
}

REASON_CLASSES: dict[str, type[EngineCallError]] = {
    "model.revision_conflict": RevisionConflict,
    "run.wrong_state.result_not_requested": ResultNotRequested,
    "run.wrong_state.result_deleted": ResultDeleted,
    "run.wrong_state.result_missing": ResultMissing,
}

ABSENT_RESULT_REASONS: dict[str, str] = {
    "not_requested": "run.wrong_state.result_not_requested",
    "deleted": "run.wrong_state.result_deleted",
    "missing": "run.wrong_state.result_missing",
}


def error_class(code: str, reason: str) -> type[EngineCallError]:
    """The exception class of an error object: by reason first, then by code."""
    base = ERROR_CLASSES.get(code)
    if base is None:
        return EngineCallError
    for pattern, cls in REASON_CLASSES.items():
        if reason_matches(reason, pattern) and issubclass(cls, base):
            return cls
    return base


def absent_result(
    procedure: str, run_id: str, result_state: str | None
) -> ConflictError:
    """The error for a completed run whose result read gave no item.

    The reason is the engine's reason id for the run's ``result_state``. A
    state this SDK does not know reads as ``missing``.
    """
    state = result_state if result_state in ABSENT_RESULT_REASONS else "missing"
    reason = ABSENT_RESULT_REASONS[state]
    cls = REASON_CLASSES[reason]
    assert issubclass(cls, ConflictError)
    return cls(
        f"run {run_id} has no result (result_state: {result_state})",
        procedure=procedure,
        code="conflict",
        reason=reason,
        data={"run_id": run_id, "result_state": result_state},
    )


def short_reason(error: Any) -> str:
    """The first problem of a pydantic validation error, in one line."""
    problems = error.errors(include_url=False, include_input=False)
    if not problems:
        return str(error)
    first = problems[0]
    where = ".".join(str(part) for part in first.get("loc", ())) or "value"
    more = f" (+{len(problems) - 1} more)" if len(problems) > 1 else ""
    return f"{where}: {first.get('msg', 'invalid')}{more}"


def error_from_reply(procedure: str, error: Any) -> EngineCallError:
    """Build the exception of an error reply, keeping every key of the error."""
    from pydantic import ValidationError

    from ._generated import EngineErrorReply

    try:
        value = EngineErrorReply.model_validate(error)
    except ValidationError as exc:
        raise ProtocolError(procedure, short_reason(exc)) from exc
    fields = value.model_dump(mode="json")
    return error_class(value.code, value.reason)(
        value.message,
        procedure=procedure,
        code=value.code,
        reason=value.reason,
        hint=value.hint,
        path=value.path,
        data=fields["data"],
        also=fields["also"],
    )
