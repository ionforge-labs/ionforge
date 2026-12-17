"""The engine child process: start, calls, failures and cleanup."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from ionforge.desktop import (
    SUPPORTED_PROTOCOLS,
    BadRequestError,
    ConflictError,
    Engine,
    EngineCallError,
    EngineError,
    EngineExited,
    EngineTimeout,
    ForbiddenError,
    InternalServerError,
    LibraryBusy,
    NotFoundError,
    ProtocolMismatch,
)
from ionforge.desktop._connection import process_options
from ionforge.desktop._engine import engine_command

from .conftest import FAKE, StartFake, alive, gone_within, transcript_errors


def test_hello_gives_engine_info(start_fake: StartFake) -> None:
    engine = start_fake()
    assert engine.info.protocol in SUPPORTED_PROTOCOLS
    assert engine.info.app_version == "0.0.0-fake"
    assert engine.info.solver == "fake-solver-build"
    assert alive(engine.pid)


def test_engine_command_line() -> None:
    argv = engine_command(Path("/opt/app"), Path("/data/lib"))
    assert argv == [
        str(Path("/opt/app")),
        "--engine",
        "--library",
        str(Path("/data/lib")),
    ]


def test_process_options_per_platform() -> None:
    flags, new_session = process_options("nt")
    assert flags & 0x08000000, "CREATE_NO_WINDOW"
    assert flags & 0x00000200, "CREATE_NEW_PROCESS_GROUP"
    assert new_session is False
    assert process_options("posix") == (0, True)


def test_popen_uses_binary_pipes_and_no_shell(
    start_fake: StartFake, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, object] = {}
    real = subprocess.Popen

    def record(*args: object, **kwargs: object) -> subprocess.Popen[bytes]:
        seen.update(kwargs)
        return real(*args, **kwargs)  # type: ignore[call-overload]  # pass-through

    monkeypatch.setattr(subprocess, "Popen", record)
    start_fake()
    assert seen["shell"] is False
    assert "text" not in seen and "universal_newlines" not in seen
    assert "encoding" not in seen


def test_library_must_exist(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        Engine(tmp_path / "missing", executable=FAKE)
    (tmp_path / "file").write_text("x")
    with pytest.raises(NotADirectoryError):
        Engine(tmp_path / "file", executable=FAKE)


def test_protocol_mismatch_stops_the_engine(
    start_fake: StartFake, monkeypatch: pytest.MonkeyPatch
) -> None:
    pids: list[int] = []
    real = subprocess.Popen

    def record(*args: object, **kwargs: object) -> subprocess.Popen[bytes]:
        proc = real(*args, **kwargs)  # type: ignore[call-overload]  # pass-through
        pids.append(proc.pid)
        return proc

    monkeypatch.setattr(subprocess, "Popen", record)
    with pytest.raises(ProtocolMismatch) as info:
        start_fake("protocol=99")
    assert info.value.engine_protocol == 99
    assert info.value.supported == SUPPORTED_PROTOCOLS
    assert gone_within(pids[0], 5)


def test_busy_library_raises_library_busy(start_fake: StartFake) -> None:
    with pytest.raises(LibraryBusy) as info:
        start_fake("busy")
    assert info.value.exit_code == 2
    assert "open in another IonForge process" in info.value.stderr_tail
    assert isinstance(info.value, EngineExited)


def test_other_refusal_raises_engine_exited(start_fake: StartFake) -> None:
    with pytest.raises(EngineExited) as info:
        start_fake("refuse")
    assert not isinstance(info.value, LibraryBusy)
    assert info.value.exit_code == 2
    assert "[engine]" in info.value.stderr_tail


@pytest.mark.parametrize(
    ("code", "cls"),
    [
        ("BAD_REQUEST", BadRequestError),
        ("FORBIDDEN", ForbiddenError),
        ("NOT_FOUND", NotFoundError),
        ("CONFLICT", ConflictError),
        ("INTERNAL_SERVER_ERROR", InternalServerError),
        ("NOT_IMPLEMENTED", EngineCallError),
    ],
)
def test_error_codes_map_to_exceptions(
    start_fake: StartFake, code: str, cls: type[EngineCallError]
) -> None:
    engine = start_fake()
    data = {"fileTaken": True}
    with pytest.raises(cls) as info:
        engine.call("fake.error", {"code": code, "message": "nope", "data": data})
    assert type(info.value) is cls
    assert info.value.code == code
    assert info.value.message == "nope"
    assert info.value.path == "fake.error"
    assert info.value.data == data
    assert (
        info.value.status
        == {
            "BAD_REQUEST": 400,
            "FORBIDDEN": 403,
            "NOT_FOUND": 404,
            "CONFLICT": 409,
            "INTERNAL_SERVER_ERROR": 500,
            "NOT_IMPLEMENTED": 501,
        }[code]
    )


def test_call_timeout_and_late_reply_is_dropped(start_fake: StartFake) -> None:
    engine = start_fake()
    started = time.monotonic()
    with pytest.raises(EngineTimeout):
        engine.call("fake.sleep", {"seconds": 1.0, "value": "late"}, timeout=0.1)
    assert time.monotonic() - started < 1.0
    assert isinstance(EngineTimeout("x"), TimeoutError)
    time.sleep(1.2)
    assert engine.call("fake.echo", {"a": 1}) == {"a": 1}


def test_default_timeout_comes_from_the_engine(start_fake: StartFake) -> None:
    engine = start_fake(timeout=0.1)
    with pytest.raises(EngineTimeout):
        engine.call("fake.sleep", {"seconds": 1.0})
    assert engine.call("fake.sleep", {"seconds": 0.5, "value": 1}, timeout=None) == 1


def test_crash_mid_call_raises_engine_exited(start_fake: StartFake) -> None:
    engine = start_fake()
    with pytest.raises(EngineExited) as info:
        engine.call("fake.crash", timeout=10)
    assert info.value.exit_code == 3
    assert "crashed on purpose" in info.value.stderr_tail
    with pytest.raises(EngineExited) as after:
        engine.call("fake.echo", {})
    assert after.value.exit_code == 3


def test_crash_fails_every_pending_call(start_fake: StartFake) -> None:
    engine = start_fake()
    outcomes: list[BaseException] = []

    def slow() -> None:
        try:
            engine.call("fake.sleep", {"seconds": 5}, timeout=20)
        except EngineError as exc:
            outcomes.append(exc)

    threads = [threading.Thread(target=slow) for _ in range(3)]
    for thread in threads:
        thread.start()
    time.sleep(0.3)
    with pytest.raises(EngineExited):
        engine.call("fake.crash", timeout=10)
    for thread in threads:
        thread.join(10)
    assert len(outcomes) == 3
    assert all(isinstance(e, EngineExited) for e in outcomes)


def test_call_after_close_raises_engine_exited(start_fake: StartFake) -> None:
    engine = start_fake()
    assert engine.close() == 0
    assert engine.close() == 0
    with pytest.raises(EngineExited):
        engine.call("fake.echo", {})


def test_context_manager_stops_the_engine(start_fake: StartFake) -> None:
    with start_fake() as engine:
        pid = engine.pid
        assert engine.call("fake.echo", {"x": 1}) == {"x": 1}
    assert gone_within(pid, 5)
    assert engine.returncode == 0


def test_cleanup_when_the_body_raises(start_fake: StartFake) -> None:
    pid = None
    with pytest.raises(RuntimeError, match="boom"), start_fake() as engine:
        pid = engine.pid
        raise RuntimeError("boom")
    assert pid is not None
    assert gone_within(pid, 5)


def test_unclean_exit_code_is_reported(start_fake: StartFake) -> None:
    engine = start_fake("unclean")
    assert engine.close() == 3
    assert "did not stop in time" in engine.stderr_tail()


def test_engine_that_ignores_eof_is_terminated(start_fake: StartFake) -> None:
    engine = start_fake("ignore-eof", stop_timeout=0.5)
    started = time.monotonic()
    code = engine.close()
    assert time.monotonic() - started < 8
    assert code != 0
    assert gone_within(engine.pid, 5)


@pytest.mark.skipif(os.name == "nt", reason="SIGTERM is not catchable on Windows")
def test_engine_that_ignores_terminate_is_killed(start_fake: StartFake) -> None:
    engine = start_fake("ignore-eof", "ignore-term", stop_timeout=0.3)
    code = engine.close()
    assert code == -9
    assert gone_within(engine.pid, 5)


def test_interpreter_exit_stops_the_engine(library: Path, tmp_path: Path) -> None:
    script = tmp_path / "leave_open.py"
    script.write_text(
        textwrap.dedent(
            f"""
            import sys
            from ionforge.desktop import Engine, _engine
            _engine.engine_command = lambda exe, lib: [
                sys.executable, {str(FAKE)!r}, "--engine", "--library", str(lib)
            ]
            engine = Engine(
                {str(library)!r}, executable={str(FAKE)!r}, stop_timeout=0.5
            )
            print(engine.pid, flush=True)
            """
        )
    )
    env = dict(os.environ, FAKE_ENGINE="ignore-eof")
    out = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=True,
    )
    pid = int(out.stdout.split()[0])
    assert gone_within(pid, 10)


def test_twenty_threads_get_their_own_replies(start_fake: StartFake) -> None:
    engine = start_fake()
    results: dict[int, object] = {}
    failures: list[BaseException] = []

    def worker(n: int) -> None:
        try:
            for k in range(5):
                value = {"n": n, "k": k}
                seconds = ((n * 7 + k) % 5) / 50
                got = engine.call("fake.sleep", {"seconds": seconds, "value": value})
                assert got == value
            results[n] = True
        except BaseException as exc:  # noqa: BLE001 - reported below
            failures.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert not failures
    assert len(results) == 20


def test_replies_out_of_order_match_their_calls(start_fake: StartFake) -> None:
    engine = start_fake()
    order: list[str] = []

    def call(name: str, seconds: float) -> None:
        engine.call("fake.sleep", {"seconds": seconds, "value": name})
        order.append(name)

    slow = threading.Thread(target=call, args=("slow", 0.6))
    slow.start()
    time.sleep(0.1)
    call("fast", 0.0)
    slow.join(10)
    assert order == ["fast", "slow"]


def test_large_reply_on_one_line(start_fake: StartFake) -> None:
    engine = start_fake()
    value = engine.call("fake.big", {"chars": 6_000_000})
    assert value == "x" * 6_000_000


def test_large_request(start_fake: StartFake) -> None:
    engine = start_fake()
    payload = {"blob": "y" * 4_000_000}
    assert engine.call("fake.echo", payload) == payload


def test_non_ascii_text_round_trips(start_fake: StartFake) -> None:
    engine = start_fake()
    text = "Ångström µm Δ≈ 電子 🎯   line\nbreak"
    assert engine.call("fake.echo", {"text": text}) == {"text": text}
    project = engine.projects.create(name=text)
    assert engine.projects.get(project.id).name == text


def test_flooded_stdout_and_stderr_do_not_block(start_fake: StartFake) -> None:
    engine = start_fake("flood")
    for n in range(5):
        assert engine.call("fake.echo", {"n": n}) == {"n": n}
    assert len(engine.stderr_tail(10).splitlines()) == 10
    assert len(engine.events) >= 1000


def test_noise_lines_are_logged_and_skipped(
    start_fake: StartFake, caplog: pytest.LogCaptureFixture
) -> None:
    engine = start_fake()
    with caplog.at_level(logging.WARNING, logger="ionforge.desktop"):
        assert engine.call("fake.noise") == "after noise"
    messages = " ".join(r.getMessage() for r in caplog.records)
    assert "not JSON" in messages
    assert "without a request id" in messages


def test_requests_end_with_lf_only(start_fake: StartFake) -> None:
    engine = start_fake()
    # The fake answers a CRLF line with a null-id error, so a reply proves LF.
    assert engine.call("fake.echo", {"ok": True}, timeout=5) == {"ok": True}


def test_every_fake_line_matches_the_protocol(
    start_fake: StartFake, transcript: Path
) -> None:
    engine = start_fake()
    engine.call("fake.echo", {})
    with pytest.raises(NotFoundError):
        engine.projects.get("missing")
    engine.close()
    assert transcript_errors(transcript) == []


@pytest.mark.skipif(os.name == "nt", reason="a script is not an executable there")
def test_real_command_line_through_a_launcher(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    launcher = tmp_path / "ionforge-desktop"
    launcher.write_text(
        f"#!{sys.executable}\n"
        "import runpy, sys\n"
        f"sys.argv[0] = {str(FAKE)!r}\n"
        f"runpy.run_path({str(FAKE)!r}, run_name='__main__')\n"
    )
    launcher.chmod(0o755)
    monkeypatch.setenv("IONFORGE_ENGINE", str(launcher))
    monkeypatch.delenv("FAKE_ENGINE", raising=False)
    with Engine(library) as engine:
        assert engine.executable == launcher
        assert engine.info.app_version == "0.0.0-fake"
    assert engine.returncode == 0
