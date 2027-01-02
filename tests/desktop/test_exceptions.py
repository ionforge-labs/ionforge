"""Unit tests of the exceptions of ionforge.desktop."""

from __future__ import annotations

from typing import Any

import pytest

import ionforge.desktop as desktop
from ionforge.desktop import (
    ConflictError,
    EngineCallError,
    EngineError,
    ForbiddenError,
    InternalError,
    InvalidError,
    NotFoundError,
    ProtocolError,
    ProtocolMismatch,
    ResultDeleted,
    ResultMissing,
    ResultNotRequested,
    RevisionConflict,
    RunFailed,
    UnusableResult,
)
from ionforge.desktop import _generated as gen
from ionforge.desktop._exceptions import absent_result, error_from_reply


def error_object(**overrides: Any) -> dict[str, Any]:
    error: dict[str, Any] = {
        "code": "invalid",
        "reason": "input.bad_value",
        "message": "The value is out of range.",
        "hint": None,
        "path": None,
        "data": {},
        "also": [],
    }
    error.update(overrides)
    return error


@pytest.mark.parametrize(
    ("code", "cls"),
    [
        ("invalid", InvalidError),
        ("not_found", NotFoundError),
        ("conflict", ConflictError),
        ("forbidden", ForbiddenError),
        ("internal", InternalError),
    ],
)
def test_each_code_gives_its_class(code: str, cls: type[EngineCallError]) -> None:
    exc = error_from_reply("models.get", error_object(code=code))
    assert type(exc) is cls
    assert exc.code == code


def test_every_key_of_the_error_object_is_carried() -> None:
    also = [
        {
            "code": "invalid",
            "reason": "input.missing",
            "message": "A second fault.",
            "hint": "Add the key.",
            "path": "params.beam",
            "data": {"key": "beam"},
        }
    ]
    exc = error_from_reply(
        "runs.start",
        error_object(
            hint="Use a smaller value.",
            path="params.voltage_v",
            data={"max": 10, "got": 12},
            also=also,
        ),
    )
    assert exc.procedure == "runs.start"
    assert exc.code == "invalid"
    assert exc.reason == "input.bad_value"
    assert exc.message == "The value is out of range."
    assert exc.hint == "Use a smaller value."
    assert exc.path == "params.voltage_v"
    assert exc.data == {"max": 10, "got": 12}
    assert exc.also == also
    assert all(type(entry) is dict for entry in exc.also)


def test_null_hint_and_path_are_carried_as_none() -> None:
    exc = error_from_reply("runs.start", error_object())
    assert exc.hint is None
    assert exc.path is None
    assert exc.data == {}
    assert exc.also == []


def test_an_unknown_code_gives_the_base_class() -> None:
    exc = error_from_reply("runs.start", error_object(code="future_code"))
    assert type(exc) is EngineCallError
    assert exc.code == "future_code"


@pytest.mark.parametrize(
    "error",
    [
        "not an object",
        {"code": "invalid"},
        error_object(reason="Not A Reason"),
        error_object(data=[]),
    ],
)
def test_a_malformed_error_object_raises_protocol_error(error: Any) -> None:
    with pytest.raises(ProtocolError) as info:
        error_from_reply("runs.start", error)
    assert info.value.procedure == "runs.start"


@pytest.mark.parametrize(
    ("reason", "cls"),
    [
        ("model.revision_conflict", RevisionConflict),
        ("model.revision_conflict.x", RevisionConflict),
        ("run.wrong_state.result_not_requested", ResultNotRequested),
        ("run.wrong_state.result_deleted", ResultDeleted),
        ("run.wrong_state.result_missing", ResultMissing),
        ("run.wrong_state.result_missing.child", ResultMissing),
        ("run.wrong_state.files_deleted", ConflictError),
    ],
)
def test_a_conflict_reason_gives_its_class(
    reason: str, cls: type[EngineCallError]
) -> None:
    exc = error_from_reply(
        "runs.get_result", error_object(code="conflict", reason=reason)
    )
    assert type(exc) is cls
    assert isinstance(exc, ConflictError)


@pytest.mark.parametrize(
    ("code", "cls"),
    [
        ("internal", InternalError),
        ("invalid", InvalidError),
        ("future_code", EngineCallError),
    ],
)
def test_a_reason_class_needs_the_conflict_code(
    code: str, cls: type[EngineCallError]
) -> None:
    exc = error_from_reply(
        "runs.get_result",
        error_object(code=code, reason="run.wrong_state.result_missing"),
    )
    assert type(exc) is cls


@pytest.mark.parametrize(
    ("reason", "pattern", "expected"),
    [
        ("model.revision_conflict", "model.revision_conflict", True),
        ("model.revision_conflict", "model", True),
        ("model.revision_conflict", "model.rev", False),
        ("model.revision_conflict", "model.revision_conflict.more", False),
        ("model.revision_conflict", "mod", False),
        ("run.wrong_state.files_deleted", "run.wrong_state", True),
        ("run.wrong_state_x", "run.wrong_state", False),
    ],
)
def test_matches_by_whole_dot_segment(
    reason: str, pattern: str, expected: bool
) -> None:
    exc = error_from_reply("runs.start", error_object(code="conflict", reason=reason))
    assert exc.matches(pattern) is expected


def test_the_message_text_holds_procedure_message_hint_and_reason() -> None:
    exc = error_from_reply(
        "models.update",
        error_object(
            code="conflict",
            reason="model.revision_conflict",
            message="The model changed.",
            hint="Read it again.",
        ),
    )
    text = str(exc)
    assert "models.update" in text
    assert "The model changed." in text
    assert "Read it again." in text
    assert "model.revision_conflict" in text


def test_the_message_text_without_a_hint() -> None:
    exc = error_from_reply("models.get", error_object(message="No such model."))
    assert str(exc) == "models.get: No such model. [input.bad_value]"


@pytest.mark.parametrize(
    ("state", "cls", "reason"),
    [
        ("not_requested", ResultNotRequested, "run.wrong_state.result_not_requested"),
        ("deleted", ResultDeleted, "run.wrong_state.result_deleted"),
        ("missing", ResultMissing, "run.wrong_state.result_missing"),
        ("future_state", ResultMissing, "run.wrong_state.result_missing"),
        (None, ResultMissing, "run.wrong_state.result_missing"),
    ],
)
def test_absent_result_gives_the_class_of_the_state(
    state: str | None, cls: type[ConflictError], reason: str
) -> None:
    exc = absent_result("runs.get_result", "run_1", state)
    assert type(exc) is cls
    assert exc.code == "conflict"
    assert exc.reason == reason
    assert exc.procedure == "runs.get_result"
    assert exc.data == {"run_id": "run_1", "result_state": state}
    assert "run_1" in str(exc)


def verdict_reasons() -> list[gen.VerdictReason]:
    return [
        gen.VerdictReason.model_validate(
            {"reason": "verdict.too_few_particles", "message": "Too few particles."}
        )
    ]


def test_unusable_result_is_an_engine_error_and_not_a_call_error() -> None:
    exc = UnusableResult("run_1", "not_usable", verdict_reasons(), [])
    assert isinstance(exc, EngineError)
    assert not isinstance(exc, EngineCallError)


def test_unusable_result_carries_its_facts() -> None:
    reasons = verdict_reasons()
    warnings = [{"reason": "warning.coarse_grid"}]
    exc = UnusableResult("run_1", "not_usable", reasons, warnings)
    assert exc.run_id == "run_1"
    assert exc.state == "not_usable"
    assert exc.reasons is reasons
    assert exc.warnings is warnings
    text = str(exc)
    assert "run_1" in text
    assert "not_usable" in text
    assert "Too few particles." in text
    assert "allow_unusable=True" in text


def test_unusable_result_with_no_state() -> None:
    exc = UnusableResult("run_1", None, [], None)
    assert "run_1" in str(exc)
    assert "allow_unusable=True" in str(exc)


def run_error() -> gen.EngineErrorBody:
    return gen.EngineErrorBody.model_validate(
        {
            "code": "internal",
            "reason": "run.failed.time_limit",
            "message": "The run passed its time limit.",
            "hint": None,
            "path": None,
            "data": {},
            "also": [],
        }
    )


def test_run_failed_with_an_error() -> None:
    error = run_error()
    exc = RunFailed("run_1", "failed", error)
    assert exc.run_id == "run_1"
    assert exc.status == "failed"
    assert exc.error is error
    assert exc.reason == "run.failed.time_limit"
    assert exc.error_message == "The run passed its time limit."
    assert str(exc) == "run run_1 is failed: The run passed its time limit."


def test_run_failed_without_an_error() -> None:
    exc = RunFailed("run_1", "cancelled")
    assert exc.error is None
    assert exc.reason is None
    assert exc.error_message is None
    assert str(exc) == "run run_1 is cancelled"


def test_protocol_mismatch_with_an_older_app_says_to_update_the_app() -> None:
    exc = ProtocolMismatch(
        1,
        (2,),
        minor=None,
        required_minor=0,
        app_version="0.2.0-pre.11",
        sdk_version="0.10.0",
    )
    text = str(exc)
    assert "0.2.0-pre.11" in text
    assert "protocol 1." in text
    assert "Update the IonForge desktop app to 0.2.0-pre.17 or later" in text
    assert "ionforge 0.11.0" in text
    assert "ionforge 0.10.0" in text
    assert "ionforge 0.9.1" in text
    assert exc.engine_protocol == 1
    assert exc.supported == (2,)
    assert exc.protocol_minor is None
    assert exc.required_minor == 0
    assert exc.app_version == "0.2.0-pre.11"
    assert exc.sdk_version == "0.10.0"


def test_protocol_mismatch_with_a_newer_app_says_to_update_the_sdk() -> None:
    exc = ProtocolMismatch(
        3, (2,), minor=0, required_minor=0, app_version="0.3.0", sdk_version=None
    )
    text = str(exc)
    assert "Update the SDK" in text
    assert "desktop app" not in text
    assert "protocol 3.0" in text
    assert "(unknown version)" in text


def test_protocol_mismatch_with_a_lower_minor_says_to_update_the_app() -> None:
    exc = ProtocolMismatch(
        2, (2,), minor=0, required_minor=1, app_version=None, sdk_version="0.10.0"
    )
    text = str(exc)
    assert "Update the IonForge desktop app" in text
    assert "protocol 2.0" in text
    assert "needs protocol 2.1" in text
    assert exc.protocol_minor == 0
    assert exc.required_minor == 1


def exported_exception_names() -> list[str]:
    return [
        name
        for name in desktop.__all__
        if isinstance(getattr(desktop, name), type)
        and issubclass(getattr(desktop, name), BaseException)
    ]


def test_the_package_exports_the_exceptions() -> None:
    assert len(exported_exception_names()) == 19


@pytest.mark.parametrize("name", exported_exception_names())
def test_every_exported_exception_is_an_engine_error(name: str) -> None:
    assert issubclass(getattr(desktop, name), EngineError)
