"""Engine crashes, replies that break the protocol, and concurrent stops."""

from __future__ import annotations

import os
import signal
import threading
import time
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import ValidationError

from ionforge.desktop import (
    EngineError,
    EngineExited,
    EngineNotFound,
    EngineTimeout,
    ProtocolError,
    find_engine,
)
from ionforge.desktop._connection import _own_group

from .conftest import StartFake, alive, gone_within

posix_only = pytest.mark.skipif(os.name == "nt", reason="process groups are POSIX")


@posix_only
def test_a_killed_engine_takes_its_children_with_it(start_fake: StartFake) -> None:
    engine = start_fake()
    child = engine.call("fake.spawn")
    assert alive(child)
    pending: list[BaseException] = []

    def wait_long() -> None:
        try:
            engine.call("fake.sleep", {"seconds": 30}, timeout=20)
        except BaseException as exc:  # noqa: BLE001 - recorded for the assert
            pending.append(exc)

    caller = threading.Thread(target=wait_long)
    caller.start()
    time.sleep(0.2)
    os.kill(engine.pid, signal.SIGKILL)
    caller.join(10)
    assert isinstance(pending[0], EngineExited)
    assert gone_within(child, 5)


@posix_only
def test_a_hard_stop_takes_the_children_with_it(start_fake: StartFake) -> None:
    engine = start_fake("ignore-eof", "ignore-term", stop_timeout=0.3)
    child = engine.call("fake.spawn")
    assert engine.close() == -signal.SIGKILL
    assert gone_within(child, 5)


@posix_only
def test_a_clean_stop_leaves_the_group_to_the_engine(start_fake: StartFake) -> None:
    engine = start_fake()
    assert engine.close() == 0
    assert engine._conn._group == engine.pid


@posix_only
def test_our_own_process_group_is_never_a_target() -> None:
    assert _own_group(os.getpid()) is None
    assert _own_group(2**22 + 12345) is None


def test_a_late_reply_does_not_answer_the_next_call(start_fake: StartFake) -> None:
    engine = start_fake()
    with pytest.raises(EngineTimeout):
        engine.call("fake.sleep", {"seconds": 0.6, "value": "A"}, timeout=0.2)
    started = time.monotonic()
    assert engine.call("fake.sleep", {"seconds": 1.0, "value": "B"}) == "B"
    assert time.monotonic() - started >= 0.9


def test_concurrent_close_returns_only_once_stopped(start_fake: StartFake) -> None:
    engine = start_fake("ignore-eof", stop_timeout=0.5)
    barrier = threading.Barrier(8)
    seen: list[int | None] = []

    def close() -> None:
        barrier.wait()
        engine.close()
        seen.append(engine.returncode)

    threads = [threading.Thread(target=close) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert len(seen) == 8
    assert None not in seen
    assert not alive(engine.pid)


def test_a_byte_order_mark_on_the_first_line_is_ignored(
    start_fake: StartFake,
) -> None:
    started = time.monotonic()
    engine = start_fake("bom", start_timeout=5)
    assert engine.info.protocol == 2
    assert time.monotonic() - started < 4
    assert engine.call("fake.echo", {"a": 1}) == {"a": 1}


def test_a_malformed_hello_raises_protocol_error(
    start_fake: StartFake, library: Path
) -> None:
    with pytest.raises(ProtocolError) as info:
        start_fake("bad-reply=engine.hello")
    assert info.value.procedure == "engine.hello"
    assert isinstance(info.value.__cause__, ValidationError)


def test_a_malformed_reply_raises_protocol_error(start_fake: StartFake) -> None:
    engine = start_fake("bad-reply=projects.get")
    project = engine.projects.create(name="P")
    with pytest.raises(ProtocolError) as info:
        engine.projects.get(project.id)
    assert isinstance(info.value, EngineError)
    assert not isinstance(info.value, ValueError)
    assert info.value.procedure == "projects.get"
    assert "id" in info.value.reason
    assert isinstance(info.value.__cause__, ValidationError)


def test_bad_input_raises_value_error_before_the_call(
    start_fake: StartFake, tmp_path: Path
) -> None:
    engine = start_fake()
    project = engine.projects.create(name="P")
    model = engine.models.copy(
        template_id="template-einzel", project_id=project.id, name="M"
    )
    before = engine.call("fake.stats")
    with pytest.raises(ValueError, match="n_particles"):
        model.run(params={"beam": {"n_particles": 7}})
    with pytest.raises(ValueError, match="tmax"):
        model.run(params={"integrator": {"tmax": 1e-6}})
    bogus = cast(Any, "bogus")
    with pytest.raises(ValueError):
        engine.runs.export_particles(
            "r", tmp_path / "x.csv", bogus, allow_unusable=True
        )
    after = engine.call("fake.stats")
    for path in ("runs.start", "runs.export_particles"):
        assert after.get(path, 0) == before.get(path, 0), path


def test_an_app_bundle_stands_for_its_executable(tmp_path: Path) -> None:
    bundle = tmp_path / "IonForge.app"
    inner = bundle / "Contents" / "MacOS" / "ionforge-desktop"
    inner.parent.mkdir(parents=True)
    inner.write_bytes(b"")
    assert find_engine(bundle) == inner
    assert find_engine(environ={"IONFORGE_ENGINE": str(bundle)}) == inner


def test_an_empty_app_bundle_says_what_to_pass(tmp_path: Path) -> None:
    bundle = tmp_path / "Other.app"
    bundle.mkdir()
    with pytest.raises(EngineNotFound, match="app bundle") as info:
        find_engine(bundle)
    assert info.value.searched == [
        str(bundle / "Contents" / "MacOS" / "ionforge-desktop")
    ]
    with pytest.raises(EngineNotFound, match="app executable"):
        find_engine(tmp_path / "missing")
