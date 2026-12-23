"""The handshake at engine start: protocol number and protocol file hash.

``data/handshake`` holds ``engine.hello`` replies of different app builds.
The fake engine answers with one of them, so each test runs the real start
sequence of :class:`Engine` against that reply.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ionforge.desktop import SUPPORTED_PROTOCOLS, ProtocolMismatch
from ionforge.desktop import _engine as engine_module
from ionforge.desktop import _generated as gen

from .conftest import StartFake

HELLO = Path(__file__).with_name("data") / "handshake"


def _hello(name: str) -> dict:
    return json.loads((HELLO / f"{name}.json").read_text(encoding="utf-8"))


def _refusal(start_fake: StartFake, name: str) -> ProtocolMismatch:
    with pytest.raises(ProtocolMismatch) as info:
        start_fake(f"hello-file={HELLO / f'{name}.json'}")
    return info.value


def test_this_sdk_supports_the_protocol_number_of_its_protocol_file() -> None:
    assert SUPPORTED_PROTOCOLS == (gen.PROTOCOL,) == (1,)


def test_the_matching_fixture_names_the_vendored_protocol_file() -> None:
    hello = _hello("app-matching")
    assert hello["protocolSha256"] == gen.PROTOCOL_SHA256, (
        "the protocol file changed: write its SHA-256 into app-matching.json"
    )


def test_an_app_built_from_the_same_protocol_file_connects(
    start_fake: StartFake,
) -> None:
    engine = start_fake(f"hello-file={HELLO / 'app-matching.json'}")
    assert engine.info.protocol == 1
    assert engine.info.protocol_sha256 == gen.PROTOCOL_SHA256
    assert engine.info.app_version == "0.2.0-pre.7"


def test_an_older_app_is_refused_by_number_and_told_to_update_the_app(
    start_fake: StartFake,
) -> None:
    error = _refusal(start_fake, "app-before-protocol-1")
    assert error.engine_protocol == 0
    assert error.supported == (1,)
    assert error.app_version == "0.2.0-pre.6"
    assert error.engine_sha256 is None
    text = str(error)
    assert "the desktop app 0.2.0-pre.6 speaks engine protocol 0" in text
    assert "The app is older than this SDK: update the desktop app" in text


def test_a_newer_app_is_refused_by_number_and_told_to_update_the_sdk(
    start_fake: StartFake,
) -> None:
    error = _refusal(start_fake, "app-later-protocol")
    assert error.engine_protocol == 2
    text = str(error)
    assert "the desktop app 0.3.0 speaks engine protocol 2" in text
    assert "The app is newer than this SDK: update the SDK" in text


def test_a_missing_hash_is_a_difference(start_fake: StartFake) -> None:
    error = _refusal(start_fake, "app-without-hash")
    assert error.engine_protocol == 1
    assert error.engine_sha256 is None
    assert error.sdk_sha256 == gen.PROTOCOL_SHA256
    assert "the app reports no SHA-256 of its protocol file" in str(error)


def test_another_protocol_file_is_refused_and_both_builds_are_named(
    start_fake: StartFake,
) -> None:
    error = _refusal(start_fake, "app-other-build")
    theirs = _hello("app-other-build")["protocolSha256"]
    assert error.engine_sha256 == theirs
    text = str(error)
    assert "the desktop app 0.2.0-pre.8 and ionforge SDK" in text
    assert theirs in text and gen.PROTOCOL_SHA256 in text
    assert "Install the SDK release that matches this version" in text


def test_an_app_built_before_the_script_calls_for_lists_is_refused(
    start_fake: StartFake,
) -> None:
    """The protocol file before ``particleLists.importFile``: same number."""
    error = _refusal(start_fake, "app-earlier-build")
    assert error.engine_protocol == 1
    assert error.engine_sha256 == _hello("app-earlier-build")["protocolSha256"]
    assert error.engine_sha256 != gen.PROTOCOL_SHA256
    text = str(error)
    assert "different protocol files" in text
    assert error.engine_sha256 in text and gen.PROTOCOL_SHA256 in text
    assert "Install the SDK release that matches this version" in text


def test_the_refusal_names_the_sdk_version(start_fake: StartFake) -> None:
    error = _refusal(start_fake, "app-other-build")
    assert error.sdk_version is not None
    assert f"ionforge SDK {error.sdk_version}" in str(error)


def test_an_sdk_for_protocol_0_refuses_the_new_app_by_number(
    start_fake: StartFake, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SDK 0.5.0 supports protocol 0 only and checks the number alone."""
    monkeypatch.setattr(engine_module, "SUPPORTED_PROTOCOLS", (0,))
    error = _refusal(start_fake, "app-matching")
    assert error.engine_protocol == 1
    assert error.supported == (0,)
    assert "The app is newer than this SDK: update the SDK" in str(error)


def test_a_refused_engine_is_stopped(start_fake: StartFake) -> None:
    _refusal(start_fake, "app-before-protocol-1")
    # The library is free again: a second engine on the same folder starts.
    assert start_fake().info.protocol == 1


@pytest.mark.parametrize("flag", ["no-hash", "hash=" + "0" * 64])
def test_the_fake_flags_give_the_same_refusal(start_fake: StartFake, flag: str) -> None:
    with pytest.raises(ProtocolMismatch) as info:
        start_fake(flag)
    assert info.value.engine_protocol == 1
    assert "different protocol files" in str(info.value)
