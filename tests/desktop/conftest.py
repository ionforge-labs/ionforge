"""Fixtures that run the SDK against the fake engine in ``fake_engine.py``."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from ionforge.desktop import Engine
from ionforge.desktop import _engine as engine_module

from .schema_check import check_line, load_protocol

FAKE = Path(__file__).with_name("fake_engine.py")


def fake_command(executable: Path, library: Path) -> list[str]:
    return [sys.executable, str(FAKE), "--engine", "--library", str(library)]


def alive(pid: int) -> bool:
    """Whether a process with this id still runs."""
    if os.name == "nt":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        return f'"{pid}"' in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def gone_within(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not alive(pid):
            return True
        time.sleep(0.05)
    return not alive(pid)


@pytest.fixture
def library(tmp_path: Path) -> Path:
    folder = tmp_path / "library"
    folder.mkdir()
    return folder


@pytest.fixture
def transcript(tmp_path: Path) -> Path:
    return tmp_path / "transcript.jsonl"


StartFake = Callable[..., Engine]


@pytest.fixture
def start_fake(
    monkeypatch: pytest.MonkeyPatch, library: Path, transcript: Path
) -> Iterator[StartFake]:
    """Start an :class:`Engine` on the fake engine with the given flags."""
    monkeypatch.setattr(engine_module, "engine_command", fake_command)
    started: list[Engine] = []

    def start(*flags: str, **kwargs: Any) -> Engine:
        monkeypatch.setenv(
            "FAKE_ENGINE", ",".join([f"transcript={transcript}", *flags])
        )
        kwargs.setdefault("timeout", 20.0)
        engine = Engine(library, executable=FAKE, **kwargs)
        started.append(engine)
        return engine

    yield start
    for engine in started:
        engine.close()
        assert gone_within(engine.pid, 10), f"engine {engine.pid} still runs"


def transcript_errors(path: Path) -> list[str]:
    """Check every line the fake wrote against the vendored protocol file."""
    spec = load_protocol()
    paths: dict[Any, str] = {}
    found: list[str] = []
    count = 0
    for raw in path.read_text(encoding="utf-8").splitlines():
        entry = json.loads(raw)
        if "in" in entry:
            paths[entry["in"].get("id")] = entry["in"]["path"]
            continue
        count += 1
        found += check_line(entry["out"], paths, spec)
    assert count, "the transcript is empty"
    return found
