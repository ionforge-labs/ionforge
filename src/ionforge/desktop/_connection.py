"""The engine child process and its newline-delimited JSON protocol."""

from __future__ import annotations

import collections
import contextlib
import itertools
import json
import logging
import os
import queue
import signal
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import IO, Any

from ._exceptions import EngineExited, EngineTimeout, error_from_reply
from ._generated import EVENTS

logger = logging.getLogger("ionforge.desktop")

_STDERR_LINES = 200
_STDERR_LINE_BYTES = 4096
_EVENT_LIMIT = 10_000
_TERMINATE_GRACE = 3.0
_JOIN_LIMIT = 5.0
_GROUP_GRACE = 1.0
_BOM = b"\xef\xbb\xbf"
_RUN_UPDATED = "run://updated"


@dataclass(frozen=True)
class EngineEvent:
    """One event line from the engine.

    ``payload`` is the generated model of the event when the event name is
    known and its payload is valid, and the raw JSON value otherwise.
    """

    name: str
    """The event name, for example ``run://updated``."""
    payload: Any
    """The event payload."""


class _Pending:
    __slots__ = ("done", "reply")

    def __init__(self) -> None:
        self.done = threading.Event()
        self.reply: dict[str, Any] | None = None


_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CREATE_NO_WINDOW = 0x08000000


def process_options(os_name: str) -> tuple[int, bool]:
    """Return ``(creationflags, start_new_session)`` for the engine process.

    A new session (POSIX) or process group (Windows) keeps a terminal Ctrl+C
    away from the engine, so it stops through a closed stdin and can stop its
    own runs first. On Windows the engine also gets no console window.
    """
    if os_name == "nt":
        return _CREATE_NEW_PROCESS_GROUP | _CREATE_NO_WINDOW, False
    return 0, True


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


class Connection:
    """Owns the engine process, its pipes and the threads that serve them.

    It holds no reference to :class:`~ionforge.desktop.Engine`, so a finalizer
    of the engine can shut it down.
    """

    def __init__(self, argv: Sequence[str], env: Mapping[str, str] | None) -> None:
        creationflags, new_session = process_options(os.name)
        self.proc: subprocess.Popen[bytes] = subprocess.Popen(
            list(argv),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=None if env is None else dict(env),
            shell=False,
            creationflags=creationflags,
            start_new_session=new_session,
        )
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        self._pending: dict[str, _Pending] = {}
        self._ids = itertools.count(1)
        self._exited = False
        self._closing = False
        self._events: collections.deque[EngineEvent] = collections.deque(
            maxlen=_EVENT_LIMIT
        )
        self._updates: collections.Counter[str] = collections.Counter()
        self._stderr: collections.deque[str] = collections.deque(maxlen=_STDERR_LINES)
        self._stderr_lock = threading.Lock()
        self._outbox: queue.Queue[bytes | None] = queue.Queue()
        self._shutdown_lock = threading.Lock()
        self._shut_down = False
        self._clean_stop = False
        self._group = _own_group(self.proc.pid)
        self._group_lock = threading.Lock()

        self._stderr_thread = self._start(self._read_stderr, "stderr")
        self._writer = self._start(self._write_stdin, "stdin")
        self._reader = self._start(self._read_stdout, "stdout")
        self._waiter = self._start(self._wait_exit, "wait")

    def _start(self, target: Any, name: str) -> threading.Thread:
        thread = threading.Thread(
            target=target, name=f"ionforge-engine-{name}-{self.proc.pid}", daemon=True
        )
        thread.start()
        return thread

    # -- Calls ---------------------------------------------------------------

    def call(self, path: str, input: Any, timeout: float | None) -> Any:
        """Send one request and return the ``value`` of its reply."""
        if timeout is not None and timeout < 0:
            raise ValueError("timeout must be >= 0 or None")
        body = _dumps(input)
        pending = _Pending()
        with self._lock:
            if self._exited or self._closing:
                raise self.exited_error(f"cannot call {path}: the engine has exited")
            request_id = str(next(self._ids))
            self._pending[request_id] = pending
        line = f'{{"id":{_dumps(request_id)},"path":{_dumps(path)},"input":{body}}}\n'
        self._outbox.put(line.encode("utf-8"))
        if not pending.done.wait(timeout):
            with self._lock:
                self._pending.pop(request_id, None)
            if not pending.done.is_set():
                raise EngineTimeout(f"{path}: no reply within {timeout:g} s")
        reply = pending.reply
        if reply is None:
            raise self.exited_error(f"the engine exited before it answered {path}")
        if reply.get("ok") is True:
            return reply.get("value")
        raise error_from_reply(path, reply.get("error"))

    # -- Events --------------------------------------------------------------

    def events(self) -> list[EngineEvent]:
        """Return the events received so far (the most recent ones)."""
        with self._lock:
            return list(self._events)

    def update_count(self, run_id: str) -> int:
        """Return how many ``run://updated`` events named *run_id* so far."""
        with self._lock:
            return self._updates[run_id]

    def wait_for_update(self, run_id: str, seen: int, timeout: float) -> None:
        """Wait until more than *seen* updates name *run_id*, or *timeout*."""
        deadline = time.monotonic() + timeout
        with self._changed:
            while self._updates[run_id] <= seen and not self._exited:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                self._changed.wait(remaining)

    # -- State ---------------------------------------------------------------

    @property
    def returncode(self) -> int | None:
        """The exit code of the engine, or ``None`` while it runs."""
        return self.proc.poll()

    def stderr_tail(self, lines: int = 50) -> str:
        """Return the last *lines* lines the engine wrote to standard error."""
        with self._stderr_lock:
            tail = list(self._stderr)[-lines:] if lines > 0 else []
        return "\n".join(tail)

    def exited_error(self, message: str) -> EngineExited:
        """Build an :class:`EngineExited` with the exit code and stderr tail."""
        return EngineExited(
            message, exit_code=self.proc.poll(), stderr_tail=self.stderr_tail()
        )

    # -- Shutdown ------------------------------------------------------------

    def shutdown(self, grace: float) -> int | None:
        """Close stdin, wait up to *grace* seconds, then terminate, then kill."""
        with self._shutdown_lock:
            if self._shut_down:
                return self.proc.returncode
            self._shut_down = True
            with self._lock:
                self._closing = True
            self._outbox.put(None)
            try:
                self.proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                self._stop_hard()
            else:
                self._clean_stop = self.proc.returncode == 0
            if not self._clean_stop:
                self._stop_group()
            threads = {
                self.proc.stdin: self._writer,
                self.proc.stdout: self._reader,
                self.proc.stderr: self._stderr_thread,
            }
            for stream, thread in threads.items():
                thread.join(_JOIN_LIMIT)
                # Closing a pipe that a thread still reads would block on its lock.
                if not thread.is_alive():
                    _close_quietly(stream)
            self._fail_pending()
            return self.proc.returncode

    def _stop_hard(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=_TERMINATE_GRACE)
            return
        except subprocess.TimeoutExpired:
            pass
        self.proc.kill()
        self.proc.wait()

    def _stop_group(self) -> None:
        """Stop what the engine started, after the engine itself has exited.

        POSIX only: the engine leads a process group of its own, and a child
        it started (its solver) stays in that group when the engine dies.
        """
        group = self._group
        if group is None:
            return
        with self._group_lock:
            if self._group is None:
                return
            self._group = None
            if not _signal_group(group, signal.SIGTERM):
                return
            deadline = time.monotonic() + _GROUP_GRACE
            while time.monotonic() < deadline:
                if not _signal_group(group, 0):
                    return
                time.sleep(0.02)
            _signal_group(group, _SIGKILL)

    def _fail_pending(self) -> None:
        with self._lock:
            self._exited = True
            pending = list(self._pending.values())
            self._pending.clear()
            self._changed.notify_all()
        for item in pending:
            item.done.set()

    # -- Threads -------------------------------------------------------------

    def _write_stdin(self) -> None:
        stream = self.proc.stdin
        try:
            while True:
                item = self._outbox.get()
                if item is None or stream is None:
                    break
                stream.write(item)
                stream.flush()
        except (OSError, ValueError):
            pass
        finally:
            _close_quietly(stream)

    def _read_stderr(self) -> None:
        stream = self.proc.stderr
        if stream is None:
            return
        try:
            while True:
                chunk = stream.readline(_STDERR_LINE_BYTES)
                if not chunk:
                    break
                text = chunk.decode("utf-8", errors="replace").rstrip("\r\n")
                with self._stderr_lock:
                    self._stderr.append(text)
        except (OSError, ValueError):
            pass

    def _read_stdout(self) -> None:
        stream = self.proc.stdout
        try:
            if stream is not None:
                first = True
                while True:
                    raw = stream.readline()
                    if not raw:
                        break
                    if first:
                        raw = raw.removeprefix(_BOM)
                        first = False
                    self._handle_line(raw)
        except (OSError, ValueError):
            pass
        finally:
            self._stderr_thread.join(_JOIN_LIMIT)
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(timeout=_JOIN_LIMIT)
            self._fail_pending()

    def _wait_exit(self) -> None:
        # A child of the engine that inherited stdout could hold it open after
        # the engine exits; the exit alone must still end every pending call.
        code = self.proc.wait()
        with self._lock:
            closing = self._closing
        # During a stop, shutdown() decides; a crash is handled here at once.
        if code != 0 and not closing:
            self._stop_group()
        self._reader.join(_JOIN_LIMIT)
        self._stderr_thread.join(1.0)
        self._fail_pending()

    def _handle_line(self, raw: bytes) -> None:
        try:
            message = json.loads(raw.decode("utf-8"))
        except ValueError:
            logger.warning("engine wrote a line that is not JSON: %.200r", raw)
            return
        if not isinstance(message, dict):
            logger.warning("engine wrote a JSON line that is not an object")
            return
        if "event" in message and "id" not in message:
            self._handle_event(message)
            return
        request_id = message.get("id")
        if not isinstance(request_id, str):
            error = message.get("error")
            logger.warning("engine reply without a request id: %r", error)
            return
        with self._lock:
            pending = self._pending.pop(request_id, None)
        if pending is None:
            logger.debug("dropped a late or unknown reply %r", request_id)
            return
        pending.reply = message
        pending.done.set()

    def _handle_event(self, message: dict[str, Any]) -> None:
        name = str(message.get("event"))
        payload = message.get("payload")
        model = EVENTS.get(name)
        if model is not None:
            try:
                payload = model.model_validate(payload)
            except ValueError:
                logger.debug("event %s has a payload this SDK cannot parse", name)
        run_id = None
        if name == _RUN_UPDATED and isinstance(message.get("payload"), dict):
            run_id = message["payload"].get("runId")
        with self._changed:
            self._events.append(EngineEvent(name, payload))
            if isinstance(run_id, str):
                self._updates[run_id] += 1
            self._changed.notify_all()


_SIGKILL = getattr(signal, "SIGKILL", signal.SIGTERM)


def _own_group(pid: int) -> int | None:
    """The engine's process group, when it is its own and not ours."""
    if os.name == "nt":
        return None
    try:
        group = os.getpgid(pid)
    except OSError:
        return None
    if group != pid or group == os.getpgrp():
        return None
    return group


def _signal_group(group: int, sig: int) -> bool:
    """Signal a process group; ``False`` when no process is left in it."""
    try:
        os.killpg(group, sig)
    except ProcessLookupError:
        return False
    except PermissionError:
        return False
    return True


def _close_quietly(stream: IO[bytes] | None) -> None:
    if stream is None:
        return
    with contextlib.suppress(OSError, ValueError):
        stream.close()
