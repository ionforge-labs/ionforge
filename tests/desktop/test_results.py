"""Unit tests of the fail-closed accessors of results and run lists."""

from __future__ import annotations

from typing import Any

import pytest

from ionforge.desktop import (
    USABLE_STATES,
    Result,
    RunDetail,
    RunFailed,
    RunListEntry,
    UnusableResult,
)
from ionforge.desktop import _generated as gen
from ionforge.desktop._handles import Run

ALWAYS_READABLE = {"verdict", "warnings", "id", "run_id", "created_at", "usable"}

RESULT_PROPERTIES = sorted(
    name
    for name, value in vars(Result).items()
    if isinstance(value, property) and not name.startswith("_")
)
NUMBER_PROPERTIES = sorted(set(RESULT_PROPERTIES) - ALWAYS_READABLE)

WARNING = {
    "reason": "result.coarse_grid",
    "severity": "warning",
    "message": "The grid is coarse.",
    "source": "solver",
}

VERDICT_REASON = {"reason": "verdict.too_few_particles", "message": "Too few."}


def result_item(state: str) -> gen.RunsGetResultItem:
    return gen.RunsGetResultItem.model_validate(
        {
            "id": "result_1",
            "run_id": "run_1",
            "summary": None,
            "distributions": None,
            "solver_metadata": {"steps": 10},
            "termination_counts": None,
            "warnings": [WARNING],
            "detector": None,
            "size_bytes": 2048,
            "verdict": {"state": state, "reasons": [VERDICT_REASON]},
            "quantities": None,
            "particle_ends": {"all": None, "groups": []},
            "layout": None,
            "created_at": "2026-01-02T03:04:05Z",
        }
    )


def test_result_has_the_always_readable_accessors_and_numbers() -> None:
    assert set(RESULT_PROPERTIES) >= ALWAYS_READABLE
    assert NUMBER_PROPERTIES


@pytest.mark.parametrize("state", ["usable", "usable_with_warnings"])
@pytest.mark.parametrize("name", RESULT_PROPERTIES)
def test_a_usable_result_reads_every_accessor(state: str, name: str) -> None:
    result = Result(result_item(state), allow_unusable=False)
    getattr(result, name)


@pytest.mark.parametrize("state", ["usable", "usable_with_warnings"])
def test_a_usable_result_reads_its_values(state: str) -> None:
    result = Result(result_item(state), allow_unusable=False)
    assert result.usable is True
    assert result.size_bytes == 2048
    assert result.solver_metadata == {"steps": 10}
    assert result.particle_ends.groups == []


@pytest.mark.parametrize("state", ["not_usable", "future_state"])
@pytest.mark.parametrize("name", sorted(ALWAYS_READABLE))
def test_an_unusable_result_reads_its_verdict_accessors(state: str, name: str) -> None:
    result = Result(result_item(state), allow_unusable=False)
    getattr(result, name)


@pytest.mark.parametrize("state", ["not_usable", "future_state"])
def test_an_unusable_result_reads_its_identity_and_repr(state: str) -> None:
    result = Result(result_item(state), allow_unusable=False)
    assert result.usable is False
    assert result.id == "result_1"
    assert result.run_id == "run_1"
    assert result.verdict.state == state
    assert result.warnings[0].reason == "result.coarse_grid"
    assert repr(result) == f"Result(run_id='run_1', verdict='{state}')"


@pytest.mark.parametrize("state", ["not_usable", "future_state"])
@pytest.mark.parametrize("name", NUMBER_PROPERTIES)
def test_an_unusable_result_refuses_every_number(state: str, name: str) -> None:
    item = result_item(state)
    result = Result(item, allow_unusable=False)
    with pytest.raises(UnusableResult) as info:
        getattr(result, name)
    assert info.value.run_id == "run_1"
    assert info.value.state == state
    assert info.value.reasons == item.verdict.reasons
    assert info.value.warnings == item.warnings


@pytest.mark.parametrize("state", ["not_usable", "future_state"])
@pytest.mark.parametrize("name", RESULT_PROPERTIES)
def test_allow_unusable_reads_every_accessor(state: str, name: str) -> None:
    result = Result(result_item(state), allow_unusable=True)
    getattr(result, name)


def test_usable_states() -> None:
    assert {"usable", "usable_with_warnings"} == USABLE_STATES


RUN = {
    "id": "run_1",
    "model_id": "model_1",
    "number": 1,
    "status": "completed",
    "unit_fields": False,
    "params": {},
    "kind": "full",
    "error": None,
    "created_at": "2026-01-02T03:04:05Z",
    "started_at": "2026-01-02T03:04:06Z",
    "ended_at": "2026-01-02T03:04:07Z",
    "files_deleted_at": None,
    "mechanics": None,
    "solver_commit": None,
    "app_version": None,
    "parent_run_id": None,
    "note": None,
    "reproduce_run_id": None,
    "limits": None,
    "reproduction": None,
    "solver": None,
}

WARNING_SUMMARY = {"n_warnings": 2, "worst_severity": "warning"}


def list_entry(verdict_state: str | None) -> RunListEntry:
    return RunListEntry.model_validate(
        {
            **RUN,
            "verdict_state": verdict_state,
            "result_state": None if verdict_state is None else "present",
            "warning_summary": WARNING_SUMMARY,
            "n_launched": None if verdict_state is None else 100,
            "n_transmitted": None if verdict_state is None else 80,
            "changes": None,
            "model_name": "Lens",
        }
    )


@pytest.mark.parametrize("state", ["usable", "usable_with_warnings"])
def test_a_usable_list_entry_reads_its_counts(state: str) -> None:
    entry = list_entry(state)
    assert entry.n_launched == 100
    assert entry.n_transmitted == 80


@pytest.mark.parametrize("state", ["not_usable", "future_state"])
@pytest.mark.parametrize("name", ["n_launched", "n_transmitted"])
def test_an_unusable_list_entry_refuses_its_counts(state: str, name: str) -> None:
    entry = list_entry(state)
    with pytest.raises(UnusableResult) as info:
        getattr(entry, name)
    assert info.value.run_id == "run_1"
    assert info.value.state == state
    assert info.value.reasons == []
    assert info.value.warnings == entry.warning_summary


@pytest.mark.parametrize("state", ["not_usable", "future_state"])
def test_an_unusable_list_entry_reads_its_other_fields(state: str) -> None:
    entry = list_entry(state)
    assert entry.verdict_state == state
    assert entry.status == "completed"
    assert entry.id == "run_1"
    assert entry.warning_summary is not None
    assert entry.warning_summary.n_warnings == 2


@pytest.mark.parametrize("state", ["not_usable", "future_state"])
def test_an_unusable_list_entry_reads_its_counts_when_allowed(state: str) -> None:
    entry = list_entry(state)
    entry._allow_unusable = True
    assert entry.n_launched == 100
    assert entry.n_transmitted == 80


def test_a_list_entry_with_no_result_reads_its_counts_as_none() -> None:
    entry = list_entry(None)
    assert entry.n_launched is None
    assert entry.n_transmitted is None


SHOW_PATHS = {
    "repr": repr,
    "str": str,
    "model_dump": lambda entry: str(entry.model_dump()),
    "model_dump_json": lambda entry: entry.model_dump_json(),
    "dict": lambda entry: str(dict(entry)),
    "iteration": lambda entry: str(list(entry)),
}


@pytest.mark.parametrize("path", sorted(SHOW_PATHS))
@pytest.mark.parametrize("state", ["not_usable", "future_state"])
def test_an_unusable_list_entry_shows_no_counts(state: str, path: str) -> None:
    shown = SHOW_PATHS[path](list_entry(state))
    assert "n_launched" not in shown
    assert "n_transmitted" not in shown
    assert state in shown


@pytest.mark.parametrize("path", sorted(SHOW_PATHS))
@pytest.mark.parametrize("state", ["usable", "usable_with_warnings"])
def test_a_usable_list_entry_shows_its_counts(state: str, path: str) -> None:
    shown = SHOW_PATHS[path](list_entry(state))
    assert "n_launched" in shown
    assert "n_transmitted" in shown


@pytest.mark.parametrize("path", sorted(SHOW_PATHS))
def test_an_unusable_list_entry_shows_its_counts_when_allowed(path: str) -> None:
    entry = list_entry("not_usable")
    entry._allow_unusable = True
    shown = SHOW_PATHS[path](entry)
    assert "n_launched" in shown
    assert "n_transmitted" in shown


def test_unusable_list_entries_do_not_compare_their_counts() -> None:
    first = list_entry("not_usable")
    second = list_entry("not_usable")
    second.__dict__["n_transmitted"] = 81
    assert first == second


def test_usable_list_entries_compare_their_counts() -> None:
    first = list_entry("usable")
    second = list_entry("usable")
    assert first == second
    second.__dict__["n_transmitted"] = 81
    assert first != second


DETAIL = {
    **RUN,
    "symmetry": None,
    "verdict": None,
    "result_state": None,
    "lends_field": False,
    "warning_summary": None,
    "trajectory_limit": None,
    "geometry_edited": None,
    "field_solve_time_s": None,
    "size_bytes": 0,
    "log_size_bytes": 0,
}

RUN_ERROR = {
    "code": "internal",
    "reason": "run.failed.time_limit",
    "message": "The run passed its time limit.",
    "hint": None,
    "path": None,
    "data": {},
    "also": [],
}


def snapshot(kind: type[Run] | type[RunDetail], **fields: Any) -> Run | RunDetail:
    base = RUN if kind is Run else DETAIL
    return kind.model_validate({**base, **fields})


@pytest.mark.parametrize("kind", [Run, RunDetail])
def test_raise_for_status_returns_a_completed_run(
    kind: type[Run] | type[RunDetail],
) -> None:
    run = snapshot(kind)
    assert run.raise_for_status() is run


@pytest.mark.parametrize("kind", [Run, RunDetail])
def test_raise_for_status_raises_run_failed_with_the_error(
    kind: type[Run] | type[RunDetail],
) -> None:
    run = snapshot(kind, status="failed", error=RUN_ERROR)
    with pytest.raises(RunFailed) as info:
        run.raise_for_status()
    assert info.value.run_id == "run_1"
    assert info.value.status == "failed"
    assert info.value.reason == "run.failed.time_limit"
    assert info.value.error_message == "The run passed its time limit."


@pytest.mark.parametrize("status", ["cancelled", "running", "future_status"])
def test_raise_for_status_raises_run_failed_without_an_error(status: str) -> None:
    run = snapshot(RunDetail, status=status)
    with pytest.raises(RunFailed) as info:
        run.raise_for_status()
    assert info.value.status == status
    assert info.value.reason is None
    assert info.value.error_message is None
