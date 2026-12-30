"""Every script in examples/desktop runs to exit 0 and leaves no engine behind.

Against the fake engine the numbers are invented: the fake's spot size is
smallest at a focus voltage of -14 kV, so the search example is checked to
find that. With ``IONFORGE_ENGINE`` set, the contract test runs the same
scripts against the real app, each in a fresh home folder and library.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from .conftest import FAKE, alive

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "desktop"
NAMES = [
    "quickstart",
    "build_geometry",
    "voltage_scan",
    "voltage_search",
    "handle_errors",
    "two_species",
    "particle_list_round_trip",
]

pytestmark = pytest.mark.skipif(
    os.name == "nt", reason="the launcher is a script with a shebang line"
)


def _launcher(folder: Path, target: str, pids: Path) -> Path:
    """An executable that records its pid, then becomes *target*."""
    launcher = folder / "ionforge-desktop"
    if target.endswith(".py"):
        become = f"runpy.run_path({target!r}, run_name='__main__')"
    else:
        become = f"os.execv({target!r}, [{target!r}, *sys.argv[1:]])"
    launcher.write_text(
        f"#!{sys.executable}\n"
        "import os, runpy, sys\n"
        f"with open({str(pids)!r}, 'a') as f:\n"
        "    f.write(f'{os.getpid()}\\n')\n"
        f"sys.argv[0] = {target!r}\n"
        f"{become}\n"
    )
    launcher.chmod(0o755)
    return launcher


def _run_example(name: str, tmp_path: Path, target: str, timeout: float) -> str:
    home = tmp_path / "home"
    work = tmp_path / "work"
    for folder in (home, work, home / "AppData", home / "data"):
        folder.mkdir(parents=True, exist_ok=True)
    pids = tmp_path / "pids.txt"
    launcher = _launcher(tmp_path, target, pids)
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in ("IONFORGE_ENGINE", "FAKE_ENGINE")
    }
    env |= {
        "HOME": str(home),
        "APPDATA": str(home / "AppData"),
        "LOCALAPPDATA": str(home / "AppData"),
        "XDG_DATA_HOME": str(home / "data"),
    }
    started = time.monotonic()
    done = subprocess.run(
        [sys.executable, str(EXAMPLES / f"{name}.py"), str(tmp_path / "library")]
        + ["--engine", str(launcher)],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    elapsed = time.monotonic() - started
    assert done.returncode == 0, done.stdout + done.stderr
    engines = [int(line) for line in pids.read_text().split()]
    assert engines
    assert not [pid for pid in engines if alive(pid)]
    return f"{done.stdout}[{elapsed:.1f} s]"


@pytest.mark.parametrize("name", NAMES)
def test_example_runs_on_the_fake_engine(name: str, tmp_path: Path) -> None:
    out = _run_example(name, tmp_path, str(FAKE), timeout=120)
    lines = out.splitlines()
    if name == "quickstart":
        assert "verdict: usable" in lines
        assert "transmission: 0.820" in lines
        assert "  unit_phi: (4, 6)" in lines
    if name == "build_geometry":
        assert "Einzel (R-Z): 3 electrodes" in lines
    if name == "voltage_search":
        best = next(line for line in lines if line.startswith("best"))
        volts = float(best.split(":")[1].split()[0])
        assert abs(volts + 14_000) <= 200
    if name == "voltage_scan":
        table = (tmp_path / "work" / "voltage_scan.csv").read_text().splitlines()
        assert len(table) == 7
        assert table[4].split(",")[:2] == ["-14000.0", "0.82"]
    if name == "handle_errors":
        numbers = [line.split(" ", 1)[0] for line in lines if line[:1].isdigit()]
        assert numbers == ["1.", "2.", "3.", "4."]
        assert "4. InvalidError (invalid): " in out
    if name == "two_species":
        assert any(line.split()[:2] == ["Ar+", "100"] for line in lines)
        assert "  Kr+: 82 particles passed" in lines
    if name == "particle_list_round_trip":
        assert "11 rays, read back unchanged" in out
        assert "Ray fan: 11 particles, imported" in out
        assert "run 1: 9 of 11 transmitted" in out
        assert "9 particles at the exit" in out
        assert "run 2: 9 launched: {'passed_detector': 7, 'hit_electrode': 2}" in out


@pytest.mark.skipif(
    not os.environ.get("IONFORGE_ENGINE"),
    reason="set IONFORGE_ENGINE to the IonForge app executable",
)
@pytest.mark.parametrize("name", NAMES)
def test_example_runs_on_the_real_engine(name: str, tmp_path: Path) -> None:
    out = _run_example(name, tmp_path, os.environ["IONFORGE_ENGINE"], timeout=600)
    print(f"\n== {name}\n{out}")
