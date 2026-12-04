"""Controlled-process lifecycle and cancellation regression proof."""

import asyncio
import json
import sys
from pathlib import Path

import pytest
from codex_judge_lifecycle_fixtures import (
    _adapter,
    _adapter_for_events,
    _assert_cleanup_error,
    _assert_cleanup_waits_for_assessment,
    _assert_first_cancellation_failure,
    _assert_remembered_teardown_failure,
    _assert_scratch_setup_error,
    _assert_scratch_teardown_error,
    _assert_termination_error,
    _assess,
    _cancel_exchange,
    _cancel_running,
    _exercise_stalled_creation,
    _failing_exchange_adapter,
    _invalid_events,
    _observable_adapter,
    _patch_cancelled_assessment,
    _patch_expired_wait,
    _patch_failed_drain,
    _patch_failed_termination,
    _patch_scratch_setup_failure,
    _patch_scratch_teardown_failure,
    _replace_rationale,
    _stall_process_creation,
)
from test_codex_judge import _events

from skills_sdk.core.errors import ContractError
from skills_sdk.providers import _codex_judge_process
from skills_sdk.providers.codex_judge import _run


@pytest.mark.parametrize("external_cancel,startup_delay", [(False, 0), (True, 0), (True, 0.03)])
def test_process_creation_wait_obeys_timeout_and_caller_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, external_cancel: bool, startup_delay: float
) -> None:
    """A cancellable factory stall cannot evade the budget or invent a PID."""
    entered, exited = _stall_process_creation(monkeypatch)

    asyncio.run(_exercise_stalled_creation(tmp_path, monkeypatch, entered, external_cancel, startup_delay))

    assert exited == [True]


def test_process_creation_consumes_the_shared_exchange_budget(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Creation time cannot be added on top of the configured pipe budget."""
    original = asyncio.create_subprocess_exec

    async def delayed(*args: object, **kwargs: object) -> asyncio.subprocess.Process:
        await asyncio.sleep(0.15)
        return await original(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", delayed)
    with pytest.raises(ContractError) as raised:
        asyncio.run(_run((sys.executable, "-c", "import time;time.sleep(0.2);print('done')"), tmp_path, b"", 0.25))
    assert raised.value.code == "codex_judge_timeout"


def test_valid_unicode_rationale_remains_accepted(tmp_path: Path) -> None:
    """UTF-8 provider text remains valid beside rejected unpaired surrogates."""
    events = [json.loads(line) for line in _events().splitlines()]
    rationale = "Café evidence: 文档 ✅"
    _replace_rationale(events, rationale)
    events[-1]["usage"] = {"labels": ["Café 文档 ✅"]}
    adapter = _adapter_for_events(tmp_path, events)
    observation = asyncio.run(_assess(adapter))

    assert observation.rationale == rationale
    assert observation.rationale.encode("utf-8")


@pytest.mark.parametrize(
    "invalid",
    [
        "high_surrogate",
        "low_surrogate",
        "metadata_high",
        "metadata_low",
        "metadata_key",
        "nan",
        "infinity",
        "negative_infinity",
    ],
)
def test_invalid_external_text_and_json_are_typed_blockers(tmp_path: Path, invalid: str) -> None:
    """Malformed provider text and nonstandard metadata cannot become evidence."""
    adapter = _adapter_for_events(tmp_path, _invalid_events(invalid))

    with pytest.raises(ContractError) as raised:
        asyncio.run(_assess(adapter))
    assert raised.value.code == "codex_judge_protocol_invalid"
    assert adapter.last_observation is None
    assert not list(tmp_path.glob("sdk-judge-*"))


@pytest.mark.parametrize("primary", ["success", "process", "cancelled"])
def test_scratch_teardown_failure_preserves_primary_and_cleanup_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, primary: str
) -> None:
    """Scratch removal failure stays private and cannot erase primary failure."""
    _patch_scratch_teardown_failure(monkeypatch, tmp_path, primary)
    adapter = _adapter(tmp_path, "raise AssertionError('not reached')")

    expected = asyncio.CancelledError if primary == "cancelled" else ContractError
    with pytest.raises(expected) as raised:
        asyncio.run(_assess(adapter))
    assert str(tmp_path) not in str(raised.value)
    _assert_scratch_teardown_error(raised.value, primary)
    asyncio.run(_assert_cleanup_error(adapter, "codex_judge_cleanup_failed"))
    assert not list(tmp_path.glob("sdk-judge-*"))


def test_transport_oserror_is_a_private_process_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Post-start pipe errors remain typed process failures and drain owned work."""

    async def failed_read(stream: asyncio.StreamReader, limit: int) -> bytes:
        raise PermissionError(str(tmp_path))

    monkeypatch.setattr(_codex_judge_process, "_read_bounded", failed_read)
    with pytest.raises(ContractError) as raised:
        asyncio.run(_run((sys.executable, "-c", "import time; time.sleep(30)"), tmp_path, b"", 5))
    assert raised.value.code == "codex_judge_process_failed"
    assert str(tmp_path) not in str(raised.value)
    assert raised.value.__suppress_context__


@pytest.mark.parametrize("later", ["none", "drain", "timeout"])
def test_termination_oserror_is_retained_as_cleanup_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, later: str
) -> None:
    """A post-start termination error cannot masquerade as scratch unavailability."""
    adapter = _adapter(tmp_path, "print(" + repr(_events()) + ")")
    _patch_failed_termination(monkeypatch, tmp_path, later)

    with pytest.raises(ContractError) as raised:
        asyncio.run(_assess(adapter))
    _assert_termination_error(raised.value, tmp_path, later)
    asyncio.run(_assert_cleanup_error(adapter, "codex_judge_cleanup_failed"))
    assert not list(tmp_path.glob("sdk-judge-*"))


@pytest.mark.parametrize("failure", ["missing_parent", "allocation_denied", "schema_write_denied"])
def test_scratch_setup_failure_is_typed_and_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """Changed scratch availability must fail safely and permit a later retry."""
    parent = tmp_path / "private-host-workspace"
    parent.mkdir()
    adapter = _adapter(tmp_path, "print(" + repr(_events()) + ")", workspace=parent)
    with monkeypatch.context() as patch:
        _patch_scratch_setup_failure(patch, parent, failure)
        with pytest.raises(ContractError) as raised:
            asyncio.run(_assess(adapter))
    _assert_scratch_setup_error(raised.value, parent, adapter)
    parent.mkdir(exist_ok=True)
    assert asyncio.run(_assess(adapter)).score == 0.9


@pytest.mark.parametrize("mode", ["caller", "cleanup", "cancelled_cleanup_waiter", "cleanup_failure"])
def test_external_cancellation_terminates_process_and_cleans_scratch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """Caller cancellation remains cancellation after owned process cleanup."""
    adapter, marker = _observable_adapter(tmp_path)

    asyncio.run(_cancel_running(adapter, marker, monkeypatch, mode))

    assert not list(tmp_path.glob("sdk-judge-*"))


@pytest.mark.parametrize("failure", ["failed", "timeout"])
def test_cancellation_survives_cleanup_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    """A failed drain must annotate, rather than replace, caller cancellation."""
    _patch_failed_drain(monkeypatch, "private drain failure")
    if failure == "timeout":
        _patch_expired_wait(monkeypatch)

    with pytest.raises(asyncio.CancelledError) as raised:
        asyncio.run(_cancel_exchange(tmp_path))
    assert "codex_judge_cleanup_" + failure in raised.value.__notes__


@pytest.mark.parametrize("later_note", [None, "codex_judge_cleanup_failed"])
def test_cleanup_preserves_first_failure_across_cancellations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, later_note: str | None
) -> None:
    """Later cancellation must not erase or replace an unrecovered teardown failure."""
    adapter = _adapter(tmp_path, "raise AssertionError('not reached')")
    _patch_cancelled_assessment(monkeypatch, adapter, later_note)

    asyncio.run(_assert_first_cancellation_failure(adapter))


def test_cleanup_awaits_active_operation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Successful adapter cleanup must wait for owned assessment teardown."""
    adapter = _adapter(tmp_path, "raise AssertionError('not reached')")

    asyncio.run(_assert_cleanup_waits_for_assessment(monkeypatch, adapter))


@pytest.mark.parametrize("primary", ["success", "process", "timeout"])
@pytest.mark.parametrize("previous", [None, "codex_judge_cleanup_timeout"])
@pytest.mark.parametrize("failure", ["failed", "timeout"])
def test_cleanup_remembers_non_cancelled_teardown_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, primary: str, previous: str | None, failure: str
) -> None:
    """A later cleanup must retain the first failure from real process teardown."""
    adapter = _failing_exchange_adapter(tmp_path, primary, previous)
    _patch_failed_drain(monkeypatch, "private fixture teardown failure")
    if failure == "timeout":
        _patch_expired_wait(monkeypatch)

    asyncio.run(_assert_remembered_teardown_failure(adapter, primary, previous, failure))

    assert not list(tmp_path.glob("sdk-judge-*"))
