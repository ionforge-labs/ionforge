"""The handshake at engine start: protocol major and protocol minor.

``data/handshake`` holds ``engine.hello`` replies of different app builds.
The fake engine answers with one of them, so each test runs the real start
sequence of :class:`Engine` against that reply.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ionforge.desktop import SUPPORTED_PROTOCOLS, ProtocolError, ProtocolMismatch
from ionforge.desktop import _engine as engine_module
from ionforge.desktop import _generated as gen

from .conftest import StartFake, gone_within

HELLO = Path(__file__).with_name("data") / "handshake"
UPDATE_APP = (
    "Update the IonForge desktop app to 0.2.0-pre.17 or later. "
    "For IonForge desktop 0.2.0-pre.15 to 0.2.0-pre.16, install ionforge 0.11.0. "
    "For IonForge desktop 0.2.0-pre.12 to 0.2.0-pre.14, install ionforge 0.10.0. "
    "For IonForge desktop 0.2.0-pre.11, install ionforge 0.9.1."
)
UPDATE_SDK = "Update the SDK: pip install --upgrade ionforge."


def _hello(name: str) -> dict[str, Any]:
    return json.loads((HELLO / f"{name}.json").read_text(encoding="utf-8"))


def _flag(name: str) -> str:
    return f"hello-file={HELLO / f'{name}.json'}"


def _refusal(start_fake: StartFake, name: str) -> ProtocolMismatch:
    with pytest.raises(ProtocolMismatch) as info:
        start_fake(_flag(name))
    return info.value


def test_this_sdk_speaks_the_protocol_of_its_protocol_file() -> None:
    assert SUPPORTED_PROTOCOLS == (gen.PROTOCOL,) == (2,)
    assert gen.PROTOCOL_MINOR == 3


def test_the_matching_fixture_names_the_vendored_protocol_file() -> None:
    hello = _hello("app-matching")
    assert hello["protocol"] == gen.PROTOCOL
    assert hello["protocol_minor"] == gen.PROTOCOL_MINOR
    assert hello["protocol_sha256"] == gen.PROTOCOL_SHA256, (
        "the protocol file changed: write its SHA-256 into app-matching.json"
    )
    assert set(hello["capabilities"]) == {"engine.hello", *gen.PROCEDURES}


def test_an_app_of_the_same_protocol_connects(start_fake: StartFake) -> None:
    engine = start_fake(_flag("app-matching"))
    hello = _hello("app-matching")
    assert engine.info.protocol == 2
    assert engine.info.protocol_minor == 3
    assert engine.info.capabilities == frozenset(hello["capabilities"])
    assert engine.info.protocol_sha256 == gen.PROTOCOL_SHA256
    assert engine.info.app_version == "0.2.0-pre.17"
    assert engine.info.solver == hello["solver"]


def test_an_app_of_a_later_minor_connects(start_fake: StartFake) -> None:
    hello = _hello("app-later-minor")
    assert "new_key" in hello
    assert hello["protocol_sha256"] != gen.PROTOCOL_SHA256
    engine = start_fake(_flag("app-later-minor"))
    assert engine.info.protocol == 2
    assert engine.info.protocol_minor == 4
    assert engine.info.protocol_sha256 == hello["protocol_sha256"]
    assert engine.info.app_version == "0.2.1"
    assert "models.later_procedure" in engine.info.capabilities
    assert engine.supports("models.later_procedure")


def test_an_app_with_another_protocol_file_of_the_same_version_connects(
    start_fake: StartFake,
) -> None:
    hello = _hello("app-other-build")
    assert (hello["protocol"], hello["protocol_minor"]) == (2, 3)
    assert hello["protocol_sha256"] != gen.PROTOCOL_SHA256
    engine = start_fake(_flag("app-other-build"))
    assert engine.info.protocol_sha256 == hello["protocol_sha256"]


def test_supports_names_the_listed_procedures(start_fake: StartFake) -> None:
    engine = start_fake(_flag("app-matching"))
    assert engine.supports("runs.start")
    assert engine.supports("models.set_voltage")
    assert not engine.supports("models.does_not_exist")
    assert not engine.supports("models.later_procedure")


def test_an_app_of_protocol_1_is_told_to_update_the_app(
    start_fake: StartFake,
) -> None:
    error = _refusal(start_fake, "app-protocol-1")
    assert error.engine_protocol == 1
    assert error.protocol_minor is None
    assert error.supported == (2,)
    assert error.required_minor == 3
    assert error.app_version == "0.2.0-pre.11"
    text = str(error)
    assert "IonForge desktop 0.2.0-pre.11 speaks engine protocol 1." in text
    assert "needs protocol 2.3 or a later minor of protocol 2." in text
    assert text.endswith(UPDATE_APP)


def test_an_app_of_a_later_major_is_told_to_update_the_sdk(
    start_fake: StartFake,
) -> None:
    error = _refusal(start_fake, "app-later-protocol")
    assert error.engine_protocol == 3
    assert error.protocol_minor == 0
    assert error.app_version == "0.3.0"
    text = str(error)
    assert "IonForge desktop 0.3.0 speaks engine protocol 3.0." in text
    assert text.endswith(UPDATE_SDK)


def test_an_app_of_a_lower_minor_is_told_to_update_the_app(
    start_fake: StartFake,
) -> None:
    error = _refusal(start_fake, "app-lower-minor")
    assert error.engine_protocol == 2
    assert error.protocol_minor == 0
    assert error.required_minor == 3
    assert error.app_version == "0.2.0-pre.12"
    text = str(error)
    assert "IonForge desktop 0.2.0-pre.12 speaks engine protocol 2.0." in text
    assert "needs protocol 2.3 or a later minor of protocol 2." in text
    assert text.endswith(UPDATE_APP)


def test_the_refusal_names_the_sdk_version(start_fake: StartFake) -> None:
    error = _refusal(start_fake, "app-protocol-1")
    assert error.sdk_version is not None
    assert f"ionforge {error.sdk_version} needs protocol" in str(error)


@pytest.mark.parametrize(
    ("name", "where"),
    [("app-without-minor", "protocol_minor"), ("app-protocol-string", "protocol")],
)
def test_a_hello_that_breaks_protocol_2_is_a_protocol_error(
    start_fake: StartFake, name: str, where: str
) -> None:
    with pytest.raises(ProtocolError) as info:
        start_fake(_flag(name))
    assert info.value.procedure == "engine.hello"
    assert info.value.reason.startswith(where)


def test_a_refused_engine_is_stopped(
    start_fake: StartFake, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[Any] = []
    real = engine_module.Connection

    def recording(*args: Any, **kwargs: Any) -> Any:
        conn = real(*args, **kwargs)
        started.append(conn)
        return conn

    monkeypatch.setattr(engine_module, "Connection", recording)
    _refusal(start_fake, "app-protocol-1")
    [refused] = started
    assert gone_within(refused.proc.pid, 10)
    assert refused.proc.poll() is not None
    # The library is free again: a second engine on the same folder starts.
    assert start_fake().info.protocol == 2
