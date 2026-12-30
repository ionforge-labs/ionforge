"""The :class:`Engine` context manager."""

from __future__ import annotations

import os
import threading
import weakref
from collections.abc import Mapping
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from pydantic import BaseModel, ValidationError

from ._connection import Connection, EngineEvent
from ._discovery import find_engine
from ._exceptions import (
    BUSY_MESSAGE,
    EngineError,
    EngineExited,
    LibraryBusy,
    ProtocolError,
    ProtocolMismatch,
    short_reason,
)
from ._generated import (
    EXIT_CODES,
    PROCEDURES,
    PROTOCOL,
    PROTOCOL_MINOR,
    EngineHelloOutput,
)
from ._timeouts import DEFAULT, TimeoutArg, _Default

if TYPE_CHECKING:
    from ._handles import ModelWithCounts

SUPPORTED_PROTOCOLS: Final[tuple[int, ...]] = (PROTOCOL,)
"""The engine protocol numbers this SDK supports."""


@dataclass(frozen=True)
class EngineInfo:
    """What the engine reported in ``engine.hello``."""

    protocol: int
    """The protocol major the engine speaks."""
    protocol_minor: int
    """The protocol minor the engine speaks."""
    capabilities: frozenset[str]
    """The procedures this engine answers for a script."""
    protocol_sha256: str
    """The SHA-256 of the engine's protocol file, as 64 hex characters."""
    app_version: str
    """The version of the desktop app."""
    solver: str
    """An opaque build string of the engine's solver."""


def _sdk_version() -> str | None:
    try:
        return version("ionforge")
    except PackageNotFoundError:
        return None


def engine_command(executable: Path, library: Path) -> list[str]:
    """Return the command line that starts the engine on *library*."""
    return [str(executable), "--engine", "--library", str(library)]


class Engine:
    """The IonForge desktop app, run without a window, on one library folder.

    Starts ``<app executable> --engine --library <library>`` as a child
    process and talks to it over standard input and output. Use it as a
    context manager; leaving the ``with`` block stops the engine (it first
    answers every call it has read and stops its runs)::

        from ionforge.desktop import Engine

        with Engine("~/ionforge-scripts/library") as engine:
            print(engine.info.app_version)
            project = engine.projects.create(name="Lens study")

    One library folder can be open in one IonForge process at a time: the app
    window or one engine. The folder must exist. Use a folder of its own for
    scripts; the engine refuses the app's own data folder.

    :param library: The library folder. It must exist.
    :param executable: The app executable. When ``None``, it is found through
        the ``IONFORGE_ENGINE`` environment variable, then the default install
        location of the platform (see :func:`find_engine`).
    :param timeout: Default timeout in seconds of each call. ``None`` waits
        without a limit.
    :param start_timeout: Seconds to wait for the engine's ``engine.hello``.
    :param stop_timeout: Seconds to wait for a clean exit after stdin closes,
        before the engine is terminated and then killed.
    :param env: The environment of the engine process. ``None`` inherits the
        environment of this process.
    :raises EngineNotFound: when no executable is found.
    :raises LibraryBusy: when another IonForge process has the library open.
    :raises EngineExited: when the engine refuses to start or exits early.
    :raises ProtocolMismatch: when the app speaks another protocol major, or a
        protocol minor below the SDK's. The message says which side to update.
    """

    def __init__(
        self,
        library: str | os.PathLike[str],
        executable: str | os.PathLike[str] | None = None,
        *,
        timeout: float | None = 60.0,
        start_timeout: float = 30.0,
        stop_timeout: float = 10.0,
        env: Mapping[str, str] | None = None,
    ) -> None:
        library_path = Path(os.path.abspath(os.path.expanduser(os.fspath(library))))
        if not library_path.exists():
            raise FileNotFoundError(f"library folder {str(library_path)!r} not found")
        if not library_path.is_dir():
            raise NotADirectoryError(f"library {str(library_path)!r} is not a folder")
        self.library: Path = library_path
        """The absolute path of the library folder."""
        self.executable: Path = find_engine(executable)
        """The app executable this engine runs."""
        self.timeout = timeout
        """Default timeout in seconds of each call; ``None`` means no limit."""
        self.stop_timeout = stop_timeout
        """Seconds :meth:`close` waits for a clean exit."""

        argv = engine_command(self.executable, library_path)
        try:
            conn = Connection(argv, env)
        except OSError as exc:
            raise EngineError(
                f"could not start {str(self.executable)!r}: {exc}"
            ) from exc
        self._conn = conn
        self._finalizer = weakref.finalize(self, conn.shutdown, stop_timeout)
        self._close_lock = threading.Lock()
        try:
            self.info: EngineInfo = self._hello(start_timeout)
            """What the engine reported when it started."""
        except BaseException:
            self._finalizer()
            raise

        from ._resources import Models, ParticleLists, Projects, Runs

        self.projects = Projects(self)
        """Projects in the library."""
        self.models = Models(self)
        """Models in the library."""
        self.runs = Runs(self)
        """Runs in the library."""
        self.particle_lists = ParticleLists(self)
        """Particle lists in the library."""

    def _hello(self, timeout: float) -> EngineInfo:
        try:
            value = self._conn.call("engine.hello", {}, timeout)
        except EngineExited as exc:
            refused = EXIT_CODES["refused"]
            if exc.exit_code == refused and BUSY_MESSAGE in exc.stderr_tail:
                raise LibraryBusy(
                    f"the library {str(self.library)!r} is open in another "
                    "IonForge process: close the app or the other script, or "
                    "use another library folder",
                    exit_code=exc.exit_code,
                    stderr_tail=exc.stderr_tail,
                ) from None
            raise
        reply = value if isinstance(value, dict) else {}
        protocol = reply.get("protocol")
        minor = reply.get("protocol_minor")
        if type(minor) is not int:
            minor = None
        if type(protocol) is int and (
            protocol != PROTOCOL or (minor is not None and minor < PROTOCOL_MINOR)
        ):
            app_version = reply.get("app_version", reply.get("appVersion"))
            raise ProtocolMismatch(
                protocol,
                SUPPORTED_PROTOCOLS,
                minor=minor,
                required_minor=PROTOCOL_MINOR,
                sdk_version=_sdk_version(),
                app_version=app_version if isinstance(app_version, str) else None,
            )
        try:
            hello = EngineHelloOutput.model_validate(value, strict=True)
        except ValidationError as exc:
            raise ProtocolError("engine.hello", short_reason(exc)) from exc
        return EngineInfo(
            protocol=hello.protocol,
            protocol_minor=hello.protocol_minor,
            capabilities=frozenset(hello.capabilities),
            protocol_sha256=hello.protocol_sha256,
            app_version=hello.app_version,
            solver=hello.solver,
        )

    # -- Calls ---------------------------------------------------------------

    def call(
        self,
        path: str,
        input: Mapping[str, Any] | BaseModel | None = None,
        *,
        timeout: TimeoutArg = DEFAULT,
    ) -> Any:
        """Call one engine procedure and return the ``value`` of its reply.

        This is the low-level call every resource method uses. It is
        unchecked: it sends *input* as given (a model is dumped with its wire
        names), keys the protocol does not declare included, and returns the
        reply's JSON value without parsing it. It does not check the verdict
        of a result: a script that reads ``runs.get_result`` this way must
        check ``verdict.state`` itself. Safe to call from several threads at
        once.

        :param path: The procedure path, for example ``projects.list``.
        :param input: The input object. ``None`` sends ``{}``.
        :param timeout: Seconds to wait for the reply. ``None`` waits without
            a limit. By default, the engine's :attr:`timeout`.
        :raises EngineCallError: (a subclass, by error code) when the engine
            answers with an error.
        :raises EngineTimeout: when no reply comes within *timeout*.
        :raises EngineExited: when the engine has exited or exits first.
        """
        if isinstance(input, BaseModel):
            body: Any = input.model_dump(mode="json", by_alias=True, exclude_unset=True)
        elif input is None:
            body = {}
        else:
            body = dict(input)
        return self._conn.call(path, body, self._timeout(timeout))

    def _invoke(
        self, path: str, fields: Mapping[str, Any], timeout: TimeoutArg = DEFAULT
    ) -> Any:
        input_model, _ = PROCEDURES[path]
        checked = input_model.model_validate(dict(fields), strict=True)
        return self._conn.call(
            path,
            checked.model_dump(mode="json", by_alias=True, exclude_unset=True),
            self._timeout(timeout),
        )

    def _timeout(self, timeout: TimeoutArg) -> float | None:
        return self.timeout if isinstance(timeout, _Default) else timeout

    def supports(self, procedure: str) -> bool:
        """Return whether this engine answers *procedure* for a script.

        Check this before a call to a procedure that a later protocol minor
        added: an older app of the same protocol major does not have it.
        """
        return procedure in self.info.capabilities

    def get_protocol(self) -> dict[str, Any]:
        """Return the protocol file of the running engine, as a JSON object."""
        value = self._invoke("engine.get_protocol", {})
        if not isinstance(value, dict):
            raise ProtocolError("engine.get_protocol", "expected a JSON object")
        return value

    # -- Bundles -------------------------------------------------------------

    def import_model(
        self,
        path: str | os.PathLike[str],
        *,
        project_id: str,
        timeout: TimeoutArg = DEFAULT,
    ) -> ModelWithCounts:
        """Import a ``.ionforge`` file into a project and return the new model.

        The file is one the desktop app exported (**File**, **Export Model**)
        or one written by :meth:`Model.export_file`.

        :param path: The file. It must be outside the library folder.
        :param project_id: The project to import into.
        """
        reply = self.models.import_file(path, project_id=project_id, timeout=timeout)
        return self.models.get(reply.imported.model_id)

    # -- State ---------------------------------------------------------------

    @property
    def pid(self) -> int:
        """The process id of the engine."""
        return self._conn.proc.pid

    @property
    def returncode(self) -> int | None:
        """The exit code of the engine, or ``None`` while it runs.

        0 is a clean exit; 3 means the engine did not stop cleanly (see
        :meth:`stderr_tail`).
        """
        return self._conn.returncode

    @property
    def events(self) -> list[EngineEvent]:
        """The events the engine sent so far (up to the most recent 10,000)."""
        return self._conn.events()

    def stderr_tail(self, lines: int = 50) -> str:
        """Return the last *lines* lines the engine wrote to standard error."""
        return self._conn.stderr_tail(lines)

    # -- Lifecycle -----------------------------------------------------------

    def close(self) -> int | None:
        """Stop the engine and return its exit code.

        Closes the engine's standard input, so it answers every call it has
        read, stops its unfinished runs (they are marked interrupted) and
        exits. If it has not exited after :attr:`stop_timeout` seconds it is
        terminated, then killed.

        On macOS and Linux, when the engine did not exit cleanly (it crashed,
        was killed, or had to be terminated), the processes it started are
        stopped too. On Windows, terminating the engine ends it at once, and
        the app ends its own solver processes when the engine process ends.

        Safe to call more than once and from several threads: every call
        returns once the engine has stopped.
        """
        with self._close_lock:
            if self._finalizer.alive:
                self._finalizer()
        return self._conn.returncode

    def __enter__(self) -> Engine:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"Engine(library={str(self.library)!r}, pid={self.pid})"
