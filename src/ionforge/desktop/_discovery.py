"""Find the IonForge desktop app executable."""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path

from ._exceptions import EngineNotFound

ENV_VAR = "IONFORGE_ENGINE"
"""Environment variable that names the engine executable."""

_BINARY = "ionforge-desktop"


def default_locations(
    *,
    platform: str | None = None,
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> list[Path]:
    """Return the install locations checked on *platform*, in order.

    On Linux the executable is looked up on ``PATH`` instead, so the list is
    empty there unless ``PATH`` has a match.
    """
    platform = sys.platform if platform is None else platform
    environ = os.environ if environ is None else environ
    if platform == "win32":
        local = environ.get("LOCALAPPDATA")
        if not local:
            return []
        return [Path(local) / "IonForge" / f"{_BINARY}.exe"]
    if platform == "darwin":
        home = Path.home() if home is None else home
        inner = Path("IonForge.app") / "Contents" / "MacOS" / _BINARY
        return [Path("/Applications") / inner, home / "Applications" / inner]
    found = shutil.which(_BINARY, path=environ.get("PATH"))
    return [Path(found)] if found else []


def find_engine(
    executable: str | os.PathLike[str] | None = None,
    *,
    platform: str | None = None,
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Return the path of the engine executable.

    The order is: *executable* if given, then the ``IONFORGE_ENGINE``
    environment variable, then the default install locations of the platform
    (see :func:`default_locations`). A path given by argument or environment
    variable must exist; the search does not fall through past it. A macOS
    ``.app`` bundle stands for the executable inside it.

    :raises EngineNotFound: when no executable is found.
    """
    environ = os.environ if environ is None else environ
    if executable is not None:
        return _must_exist(Path(executable), "the executable argument")
    from_env = environ.get(ENV_VAR)
    if from_env:
        return _must_exist(Path(from_env), f"${ENV_VAR}")
    candidates = default_locations(platform=platform, environ=environ, home=home)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    searched = [str(c) for c in candidates] or [f"{_BINARY} on PATH"]
    raise EngineNotFound(
        "the IonForge desktop app was not found. Install it, or set "
        f"{ENV_VAR} or pass executable= with the path of the app executable. "
        f"Searched: {', '.join(searched)}",
        searched=searched,
    )


def _must_exist(path: Path, source: str) -> Path:
    path = path.expanduser()
    if path.suffix == ".app" and path.is_dir():
        inner = path / "Contents" / "MacOS" / _BINARY
        if inner.is_file():
            return inner
        raise EngineNotFound(
            f"{source} names the app bundle {str(path)!r}, which has no "
            f"Contents/MacOS/{_BINARY}. Pass the IonForge app bundle or the "
            "executable inside it.",
            searched=[str(inner)],
        )
    if not path.is_file():
        raise EngineNotFound(
            f"{source} names {str(path)!r}, which is not a file. Pass the path "
            "of the IonForge app executable (on macOS, the IonForge.app bundle "
            "works too).",
            searched=[str(path)],
        )
    return path
