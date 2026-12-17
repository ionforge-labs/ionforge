"""The result loader lives in ``ionforge.results`` and needs no HTTP client."""

from __future__ import annotations

import subprocess
import sys


def _modules_after(statement: str) -> set[str]:
    code = f"import sys\n{statement}\nprint('\\n'.join(sys.modules))"
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    return set(out.stdout.split())


def test_results_module_does_not_import_httpx() -> None:
    loaded = _modules_after("import ionforge.results")
    assert "httpx" not in loaded
    assert "ionforge.client" not in loaded


def test_old_import_path_reexports_the_same_objects() -> None:
    import ionforge.results as new
    from ionforge.client import load_result
    from ionforge.client import results_io as old

    for name in new.__all__:
        assert getattr(old, name) is getattr(new, name)
    assert load_result is new.load_result
