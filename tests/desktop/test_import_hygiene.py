"""What each part of the SDK imports.

``ionforge.geometry`` must stay importable where processes and threads are not
available (for example Pyodide), and ``ionforge.desktop`` must not need the
HTTP client.
"""

from __future__ import annotations

import json
import subprocess
import sys


def _new_modules(baseline: str, statement: str) -> set[str]:
    code = (
        "import json, sys\n"
        f"{baseline}\n"
        "before = set(sys.modules)\n"
        f"{statement}\n"
        "print(json.dumps(sorted(set(sys.modules) - before)))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    return set(json.loads(out.stdout))


def test_import_ionforge_loads_nothing_else() -> None:
    added = _new_modules("", "import ionforge")
    assert not {m for m in added if m.startswith("ionforge.")}
    assert not added & {"subprocess", "threading", "httpx"}


def test_geometry_adds_no_process_or_thread_modules() -> None:
    # pydantic and numpy load first: on CPython they may bring these in.
    added = _new_modules("import numpy, pydantic", "import ionforge.geometry")
    assert not added & {"subprocess", "threading", "httpx", "scipy"}
    assert not {m for m in added if m.startswith("ionforge.desktop")}
    assert not {m for m in added if m.startswith("ionforge.client")}


def test_particles_imports_without_desktop_numpy_or_pandas() -> None:
    added = _new_modules("import ionforge", "import ionforge.particles")
    assert not {m for m in added if m.startswith("ionforge.desktop")}
    assert not {m for m in added if m.startswith("ionforge.client")}
    assert not added & {"numpy", "pandas", "subprocess", "threading", "httpx"}


def test_desktop_does_not_import_httpx() -> None:
    added = _new_modules("", "import ionforge.desktop, ionforge.desktop.types")
    assert "httpx" not in added
    assert not {m for m in added if m.startswith("ionforge.client")}
    assert "ionforge.geometry" not in added
