"""Exceptions raised by :mod:`ionforge.desktop`."""

from __future__ import annotations

from typing import Any

BUSY_MESSAGE = "This library is open in another IonForge process"
STALE_MESSAGE = "changed by another writer"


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
    """The desktop app and this SDK do not speak the same engine protocol.

    Raised when the engine starts. The app reports a protocol number and the
    SHA-256 of its protocol file; the SDK needs a number it supports and the
    hash of the protocol file it was built from. One SDK release matches one
    protocol file, so the message says which side to change.
    """

    def __init__(
        self,
        engine_protocol: int,
        supported: tuple[int, ...],
        *,
        app_version: str | None = None,
        sdk_version: str | None = None,
        engine_sha256: str | None = None,
        sdk_sha256: str | None = None,
    ) -> None:
        app = "the desktop app" + (f" {app_version}" if app_version else "")
        sdk = "ionforge SDK" + (f" {sdk_version}" if sdk_version else "")
        numbers = ", ".join(map(str, supported))
        if engine_protocol in supported:
            theirs = (
                f"protocol file SHA-256 {engine_sha256}"
                if engine_sha256
                else "no SHA-256 of its protocol file"
            )
            text = (
                f"{app} and {sdk} both name engine protocol {engine_protocol}, "
                f"but they were built from different protocol files: the app "
                f"reports {theirs}; the SDK was built from {sdk_sha256}. "
                "Install the SDK release that matches this version of the "
                "desktop app, or the app release that matches this SDK."
            )
        elif supported and engine_protocol < min(supported):
            text = (
                f"{app} speaks engine protocol {engine_protocol}; {sdk} "
                f"supports {numbers}. The app is older than this SDK: update "
                "the desktop app, or install the older SDK release that "
                "matches it."
            )
        else:
            text = (
                f"{app} speaks engine protocol {engine_protocol}; {sdk} "
                f"supports {numbers}. The app is newer than this SDK: update "
                "the SDK (pip install --upgrade ionforge)."
            )
        super().__init__(text)
        self.engine_protocol = engine_protocol
        """The protocol number from ``engine.hello``."""
        self.supported = supported
        """The protocol numbers this SDK supports."""
        self.app_version = app_version
        """The version of the desktop app, when it reported one."""
        self.sdk_version = sdk_version
        """The version of this SDK, when it is installed as a package."""
        self.engine_sha256 = engine_sha256
        """The SHA-256 the app reported for its protocol file, if any."""
        self.sdk_sha256 = sdk_sha256
        """The SHA-256 of the protocol file this SDK was built from."""


class ProtocolError(EngineError):
    """The engine sent a reply that does not match the protocol of this SDK.

    The cause (``__cause__``) holds the validation error.
    """

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(f"{path}: the engine's reply does not match: {reason}")
        self.path = path
        """The procedure path of the call."""
        self.reason = reason
        """A short description of the first mismatch."""


class EngineTimeout(EngineError, TimeoutError):
    """A wait on the engine passed its timeout.

    For a call, the engine may still do the work and answer later; the late
    reply is dropped.
    """


class RunFailed(EngineError):
    """A run ended in a state other than ``completed``."""

    def __init__(self, run_id: str, status: str, error_message: str | None) -> None:
        text = f"run {run_id} is {status}"
        if error_message:
            text += f": {error_message}"
        super().__init__(text)
        self.run_id = run_id
        """The id of the run."""
        self.status = status
        """The status of the run."""
        self.error_message = error_message
        """The failure reason the engine reports for the run, if any."""


class EngineCallError(EngineError):
    """The engine answered a call with an error.

    Subclasses name the common error codes. An error code that has no subclass
    raises this class.
    """

    def __init__(
        self,
        message: str,
        *,
        path: str,
        code: str,
        status: int,
        data: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(f"{path}: {code}: {message}")
        self.message = message
        """The engine's error message."""
        self.path = path
        """The procedure path of the call."""
        self.code = code
        """The engine's error code, for example ``NOT_FOUND``."""
        self.status = status
        """The HTTP-style status number of the error code."""
        self.data = data
        """Extra structured detail of the error, if the engine sent any."""


class BadRequestError(EngineCallError):
    """``BAD_REQUEST``: the input was not valid for the procedure."""


class ForbiddenError(EngineCallError):
    """``FORBIDDEN``: the engine does not allow this procedure for scripts."""


class NotFoundError(EngineCallError):
    """``NOT_FOUND``: the item does not exist."""


class ConflictError(EngineCallError):
    """``CONFLICT``: the item is in a state that does not allow the call."""


class RevisionConflict(ConflictError):
    """``CONFLICT``: another writer changed the item since it was read.

    Raised by ``models.update`` and ``geometries.update`` when the
    ``expected_revision`` they sent is not the item's revision. The engine
    saved nothing. Read the item again, then make the change.
    """

    def __init__(
        self,
        message: str,
        *,
        path: str,
        code: str,
        status: int,
        data: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, path=path, code=code, status=status, data=data)
        item = {"models": "model", "geometries": "geometry"}.get(
            path.split(".")[0], "item"
        )
        self.args = (
            f"{path}: {code}: another writer changed the {item} since it was "
            f"read, so nothing was saved. Read the {item} again, then make "
            "the change.",
        )


class InternalServerError(EngineCallError):
    """``INTERNAL_SERVER_ERROR``: the engine failed while it handled the call."""


ERROR_CLASSES: dict[str, type[EngineCallError]] = {
    "BAD_REQUEST": BadRequestError,
    "FORBIDDEN": ForbiddenError,
    "NOT_FOUND": NotFoundError,
    "CONFLICT": ConflictError,
    "INTERNAL_SERVER_ERROR": InternalServerError,
}

# Codes that raise the base class; a code in neither table fails a test.
UNMAPPED_CODES = frozenset({"NOT_IMPLEMENTED"})


def short_reason(error: Any) -> str:
    """The first problem of a pydantic validation error, in one line."""
    problems = error.errors(include_url=False, include_input=False)
    if not problems:
        return str(error)
    first = problems[0]
    where = ".".join(str(part) for part in first.get("loc", ())) or "value"
    more = f" (+{len(problems) - 1} more)" if len(problems) > 1 else ""
    return f"{where}: {first.get('msg', 'invalid')}{more}"


def error_from_reply(path: str, error: Any) -> EngineCallError:
    """Build the exception for an ``ok: false`` reply."""
    if not isinstance(error, dict):
        error = {}
    code = str(error.get("code", "UNKNOWN"))
    status = error.get("status")
    data = error.get("data")
    cls = ERROR_CLASSES.get(code, EngineCallError)
    message = str(error.get("message", ""))
    if cls is ConflictError and STALE_MESSAGE in message:
        cls = RevisionConflict
    return cls(
        message,
        path=path,
        code=code,
        status=status if isinstance(status, int) else 0,
        data=data if isinstance(data, dict) else None,
    )
