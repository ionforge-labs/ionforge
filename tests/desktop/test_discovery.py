"""Finding the app executable: argument, then environment variable, then defaults."""

from __future__ import annotations

from pathlib import Path

import pytest

from ionforge.desktop import EngineNotFound, default_locations, find_engine


def _file(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


def test_argument_comes_first(tmp_path: Path) -> None:
    given = _file(tmp_path / "given")
    env = {"IONFORGE_ENGINE": str(_file(tmp_path / "from-env"))}
    assert find_engine(given, environ=env, platform="linux") == given


def test_missing_argument_does_not_fall_through(tmp_path: Path) -> None:
    env = {"IONFORGE_ENGINE": str(_file(tmp_path / "from-env"))}
    with pytest.raises(EngineNotFound, match="executable argument") as info:
        find_engine(tmp_path / "nope", environ=env, platform="linux")
    assert info.value.searched == [str(tmp_path / "nope")]


def test_environment_variable_comes_second(tmp_path: Path) -> None:
    from_env = _file(tmp_path / "from-env")
    local = tmp_path / "local"
    _file(local / "IonForge" / "ionforge-desktop.exe")
    env = {"IONFORGE_ENGINE": str(from_env), "LOCALAPPDATA": str(local)}
    assert find_engine(environ=env, platform="win32") == from_env


def test_missing_environment_variable_target_raises(tmp_path: Path) -> None:
    env = {"IONFORGE_ENGINE": str(tmp_path / "nope")}
    with pytest.raises(EngineNotFound, match="IONFORGE_ENGINE"):
        find_engine(environ=env, platform="linux")


def test_windows_default_is_under_local_app_data(tmp_path: Path) -> None:
    exe = _file(tmp_path / "IonForge" / "ionforge-desktop.exe")
    env = {"LOCALAPPDATA": str(tmp_path)}
    assert default_locations(platform="win32", environ=env) == [exe]
    assert find_engine(environ=env, platform="win32") == exe


def test_windows_without_local_app_data_finds_nothing() -> None:
    assert default_locations(platform="win32", environ={}) == []
    with pytest.raises(EngineNotFound):
        find_engine(environ={}, platform="win32")


def test_macos_checks_applications_then_home_applications(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inner = Path("IonForge.app/Contents/MacOS/ionforge-desktop")
    locations = default_locations(platform="darwin", environ={}, home=tmp_path)
    assert locations == [
        Path("/Applications") / inner,
        tmp_path / "Applications" / inner,
    ]

    in_home = _file(tmp_path / "Applications" / inner)
    real_is_file = Path.is_file

    def is_file(self: Path) -> bool:
        if self == Path("/Applications") / inner:
            return False
        return real_is_file(self)

    monkeypatch.setattr(Path, "is_file", is_file)
    assert find_engine(environ={}, platform="darwin", home=tmp_path) == in_home


def test_macos_prefers_the_system_applications_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inner = Path("IonForge.app/Contents/MacOS/ionforge-desktop")
    _file(tmp_path / "Applications" / inner)
    system = Path("/Applications") / inner
    real_is_file = Path.is_file
    monkeypatch.setattr(
        Path, "is_file", lambda self: self == system or real_is_file(self)
    )
    assert find_engine(environ={}, platform="darwin", home=tmp_path) == system


def test_linux_looks_on_path(tmp_path: Path) -> None:
    exe = _file(tmp_path / "bin" / "ionforge-desktop")
    exe.chmod(0o755)
    env = {"PATH": str(tmp_path / "bin")}
    if default_locations(platform="linux", environ=env) == []:
        pytest.skip("this platform's PATH lookup needs a Windows extension")
    assert find_engine(environ=env, platform="linux") == exe


def test_nothing_found_names_what_was_searched(tmp_path: Path) -> None:
    with pytest.raises(EngineNotFound) as info:
        find_engine(environ={"PATH": str(tmp_path)}, platform="linux")
    assert info.value.searched == ["ionforge-desktop on PATH"]
    assert "IONFORGE_ENGINE" in str(info.value)
