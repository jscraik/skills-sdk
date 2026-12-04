"""Explicit Codex CLI semantic judge; native settings are not temperature proof."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Protocol, cast

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.models.native_judge import CodexNativeJudgeParameters
from skills_sdk.models.observed_calibration import CalibrationJudgeVerdict
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.selected_case import SelectedCaseJudgeEvidence
from skills_sdk.providers._codex_judge_channel import JudgeSupervisor as JudgeSupervisor
from skills_sdk.providers._codex_judge_process import CodexJudgeProcessDiagnostic as CodexJudgeProcessDiagnostic
from skills_sdk.providers._codex_judge_process import _discard_to_eof as _discard_to_eof
from skills_sdk.providers._codex_judge_process import _run as _run
from skills_sdk.providers._codex_judge_protocol import (
    CodexJudgeSettings as CodexJudgeSettings,
)
from skills_sdk.providers._codex_judge_protocol import (
    _bound_selected_assertions,
    _judge_assertion_ids,
    _judge_command,
    _utf8,
    _Verdict,
)
from skills_sdk.providers._codex_judge_protocol import (
    _decode_events as _decode_events,
)
from skills_sdk.providers._codex_judge_protocol import (
    compile_codex_judge_prompt as compile_codex_judge_prompt,
)

if TYPE_CHECKING:
    from skills_sdk.evaluation.live_selected_case import SelectedCaseJudgeInput


class _JudgeWorkspace:
    """Keep scratch setup and teardown failures separate from process failures."""

    def __init__(self, adapter: CodexJudgeAdapter) -> None:
        self.adapter = adapter
        self.workspace: tempfile.TemporaryDirectory[str] | None = None

    def __enter__(self) -> str:
        try:
            self.workspace = tempfile.TemporaryDirectory(prefix="sdk-judge-", dir=self.adapter._parent)
        except OSError:
            raise ContractError(
                "codex_judge_workspace_unavailable", "Codex judge scratch workspace is unavailable"
            ) from None
        return self.workspace.name

    def __exit__(
        self, kind: type[BaseException] | None, primary: BaseException | None, traceback: TracebackType | None
    ) -> None:
        assert self.workspace is not None
        try:
            self.workspace.cleanup()
        except OSError:
            self.record_cleanup_failure(primary)

    def record_cleanup_failure(self, primary: BaseException | None) -> None:
        code = "codex_judge_cleanup_failed"
        self.adapter._retain_cleanup_failure(code)
        failure = ContractError(code, "Judge scratch cleanup could not complete")
        if isinstance(primary, asyncio.CancelledError):
            primary.add_note(code)
        elif isinstance(primary, ContractError):
            raise ContractError(
                primary.code, "Judge failed and scratch cleanup failed", (*primary.details, failure)
            ) from None
        else:
            raise failure from None


@dataclass(frozen=True, slots=True)
class CodexJudgeObservation:
    """Observed CLI execution, not backend model or sampling attestation."""

    score: float
    satisfied_assertion_ids: tuple[str, ...] = field(repr=False)
    rationale: str = field(repr=False)
    result_sha256: str
    prompt_sha256: str
    settings_sha256: str
    event_sha256: str
    result_json: bytes = field(repr=False)


def _resolve_trusted_path(path: Path) -> Path:
    """Reject unavailable host paths without disclosing their absolute values."""
    try:
        return path.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ValueError("judge executable and work directory must be available") from None


def _revalidate_settings(settings: CodexJudgeSettings) -> CodexJudgeSettings:
    if type(settings) is not CodexJudgeSettings:
        raise ValueError("judge settings must be an exact validated settings object")
    return CodexJudgeSettings(
        settings.model,
        settings.cli_version,
        settings.mcp_server_names,
        settings.reasoning_effort,
        settings.timeout_seconds,
    )


def _require_async_retention(callback: Callable[[str, bytes], Awaitable[None]] | None) -> None:
    if callback is not None and not _is_async_callback(callback):
        raise ValueError("result retention requires an async host callback")


class _RetentionCallable(Protocol):
    def __call__(self, reference: str, payload: bytes, /) -> Awaitable[object]: ...


def _is_async_callback(callback: Callable[[str, bytes], Awaitable[None]]) -> bool:
    if not callable(callback):
        return False
    if inspect.iscoroutinefunction(callback):
        return True
    return inspect.iscoroutinefunction(cast(_RetentionCallable, callback).__call__)


_CLEANUP_CODES = {"codex_judge_cleanup_failed", "codex_judge_cleanup_timeout"}


def _cancellation_cleanup_code(error: asyncio.CancelledError) -> str | None:
    return next((note for note in getattr(error, "__notes__", ()) if note in _CLEANUP_CODES), None)


def _process_cleanup_code(error: ContractError) -> str | None:
    if error.code in _CLEANUP_CODES:
        return error.code
    return next((detail.code for detail in error.details if _cleanup_detail(detail)), None)


def _cleanup_detail(detail: object) -> bool:
    return isinstance(detail, ContractError) and detail.code in _CLEANUP_CODES


class CodexJudgeAdapter:
    """Live, complete-only judge with a frozen model, rubric and native settings.

    The host supplies an explicit trusted executable and isolated work parent.
    Task, assertions, response and rubric are private provider-bound input.
    The host must exclude held-out labels or source it has not authorised.
    No v1 ScorerJudgeParameters property is exposed: temperature is unavailable.
    """

    def __init__(
        self,
        executable: Path,
        work_parent: Path,
        settings: CodexJudgeSettings,
        rubric: str,
        *,
        retain_result: Callable[[str, bytes], Awaitable[None]] | None = None,
    ) -> None:
        self._configure(executable, work_parent, settings, rubric)
        self._initialize_lifetime(retain_result)
        self._require_available_paths()

    def _configure(self, executable: Path, parent: Path, settings: CodexJudgeSettings, rubric: str) -> None:
        if type(rubric) is not str or not 1 <= len(rubric) <= 32000:
            raise ValueError("judge requires a bounded rubric")
        self._executable = _resolve_trusted_path(executable)
        self._parent = _resolve_trusted_path(parent)
        self._settings = _revalidate_settings(settings)
        self._rubric = rubric

    def _initialize_lifetime(self, retain_result: Callable[[str, bytes], Awaitable[None]] | None) -> None:
        self._closed = False
        self._busy = False
        self._assessment_task: asyncio.Task[object] | None = None
        self._judge_task: asyncio.Task[object] | None = None
        self._cleanup_error: str | None = None
        self._retain_result = retain_result
        _require_async_retention(retain_result)
        self.last_observation: CodexJudgeObservation | None = None
        self.last_failure: CodexJudgeProcessDiagnostic | None = None

    def _require_available_paths(self) -> None:
        if not self._executable.is_file() or not self._parent.is_dir() or not 1 <= len(_utf8(self._rubric)) <= 32000:
            raise ValueError("judge requires an executable, work directory and bounded rubric")

    @property
    def parameters(self) -> CodexNativeJudgeParameters:
        """Expose only native controls actually applied by this adapter."""
        return self._settings.calibration_parameters()

    @property
    def identity(self) -> ProviderIdentityV2:
        """Bind the public adapter identity to its frozen invocation controls."""
        return ProviderIdentityV2(
            provider_id="codex",
            provider_kind="agent",
            model_id=self._settings.model,
            version_or_digest=self._settings.cli_version,
            adapter_id="codex-cli-judge",
            adapter_version_or_digest=canonical_json_sha256(
                {
                    "settings": self._settings.public_settings(),
                    "rubric_sha256": hashlib.sha256(_utf8(self._rubric)).hexdigest(),
                }
            ),
        )

    async def assess(self, task: str, response: str, assertions: tuple[tuple[str, str], ...]) -> CodexJudgeObservation:
        """Execute one fresh judgment without accepting expected labels or scores."""
        self._require_assessment_slot()
        self._busy = True
        self._assessment_task = asyncio.current_task()
        try:
            return await self._assess(task, response, assertions)
        except asyncio.CancelledError as error:
            self._retain_cleanup_failure(_cancellation_cleanup_code(error))
            raise
        finally:
            self._assessment_task = None
            self._busy = False

    def _require_assessment_slot(self) -> None:
        if self._closed:
            raise ContractError("codex_judge_closed", "Allocate a new judge after cleanup")
        if self._busy or (self._judge_task is not None and self._judge_task is not asyncio.current_task()):
            raise ContractError("codex_judge_busy", "Use a separate adapter for overlapping judgments")

    def _retain_cleanup_failure(self, code: str | None) -> None:
        if self._cleanup_error is None and code is not None:
            self._cleanup_error = code

    async def _invoke(self, argv: tuple[str, ...], root: Path, payload: bytes, seconds: float) -> bytes:
        """Retain safe process diagnostics for startup and judgment alike."""
        try:
            return await _run(argv, root, payload, seconds)
        except ContractError as exc:
            if exc.details and type(exc.details[0]) is CodexJudgeProcessDiagnostic:
                self.last_failure = exc.details[0]
            self._retain_cleanup_failure(_process_cleanup_code(exc))
            raise

    async def _assess(self, task: str, response: str, assertions: tuple[tuple[str, str], ...]) -> CodexJudgeObservation:
        """Own the non-overlapping invocation and its diagnostic state."""
        deadline = _JudgeDeadline.start(self._settings.timeout_seconds)
        self.last_observation = None
        self.last_failure = None
        prompt = compile_codex_judge_prompt(task, response, self._rubric, assertions)
        ids = _judge_assertion_ids(assertions)
        raw = await self._run_assessment_process(prompt, deadline)
        verdict = _decode_events(raw, ids)
        observed = _make_observation(verdict, raw, prompt, self._settings.public_settings())
        self.last_observation = observed
        return observed

    async def _run_assessment_process(self, prompt: bytes, deadline: _JudgeDeadline) -> bytes:
        with _JudgeWorkspace(self) as folder:
            root = Path(folder)
            await self._verify_cli_version(root, deadline.remaining(10))
            schema = _write_verdict_schema(root)
            argv = _judge_command(self._executable, schema, self._settings)
            return await self._invoke(argv, root, prompt, deadline.remaining(self._settings.timeout_seconds))

    async def _verify_cli_version(self, root: Path, seconds: float) -> None:
        version = await self._invoke((str(self._executable), "--version"), root, b"", seconds)
        if version.strip() != ("codex-cli " + self._settings.cli_version).encode():
            raise ContractError("codex_judge_version_drift", "Rebind the installed Codex CLI version")

    async def judge(self, inputs: SelectedCaseJudgeInput) -> SelectedCaseJudgeEvidence:
        """Implement the existing selected-case judge protocol with bound evidence."""
        if self._closed:
            raise ContractError("codex_judge_closed", "Allocate a new judge after cleanup")
        if self._judge_task is not None:
            raise ContractError("codex_judge_busy", "Use a separate adapter for overlapping judgments")
        self._judge_task = asyncio.current_task()
        try:
            return await self._judge(inputs)
        finally:
            self._judge_task = None

    async def _judge(self, inputs: SelectedCaseJudgeInput) -> SelectedCaseJudgeEvidence:
        """Bind inputs and retain evidence within the owned judge operation."""
        if self._retain_result is None:
            raise ContractError("codex_judge_retention_required", "Selected-case evidence requires host retention")
        assertions = _bound_selected_assertions(inputs)
        observed = await self.assess(
            "Assess the response against every supplied assertion.", inputs.output_text, assertions
        )
        result_ref = "judge-results/" + observed.result_sha256
        await self._retain_observation(result_ref, observed.result_json)
        return _selected_case_evidence(inputs, observed, self.identity, result_ref)

    async def _retain_observation(self, result_ref: str, result_json: bytes) -> None:
        async def retain() -> object:
            callback = self._retain_result
            assert callback is not None
            return await cast(_RetentionCallable, callback)(result_ref, result_json)

        retained = (await asyncio.gather(retain(), return_exceptions=True))[0]
        if isinstance(retained, asyncio.CancelledError):
            raise retained
        if retained is not None:
            raise ContractError("codex_judge_retention_failed", "Host could not retain judge evidence")

    async def cleanup(self) -> None:
        """Close this single-use capability; subprocesses and scratch are scoped."""
        self._closed = True
        tasks = _active_judge_tasks(self._assessment_task, self._judge_task)
        if asyncio.current_task() in tasks:
            raise ContractError("codex_judge_cleanup_reentrant", "Cleanup must run outside the active judgment")
        if tasks:
            await _cancel_active_judgments(tasks)
        if self._cleanup_error is not None:
            raise ContractError(self._cleanup_error, "Active judgment process cleanup failed")


def _active_judge_tasks(*tasks: asyncio.Task[object] | None) -> set[asyncio.Task[object]]:
    return {task for task in tasks if task is not None and not task.done()}


async def _cancel_active_judgments(tasks: set[asyncio.Task[object]]) -> None:
    for task in tasks:
        if not task.cancelling():
            task.cancel()
    _done, pending = await asyncio.wait(tasks, timeout=6)
    if pending:
        raise ContractError("codex_judge_cleanup_timeout", "Active judgment cleanup did not complete")
    if any(map(_judgment_failed, tasks)):
        raise ContractError("codex_judge_cleanup_failed", "Active judgment failed during cleanup")


def _judgment_failed(task: asyncio.Task[object]) -> bool:
    return not task.cancelled() and task.exception() is not None


@dataclass(frozen=True, slots=True)
class _JudgeDeadline:
    loop: asyncio.AbstractEventLoop
    absolute: float

    @classmethod
    def start(cls, seconds: float) -> _JudgeDeadline:
        loop = asyncio.get_running_loop()
        return cls(loop, loop.time() + seconds)

    def remaining(self, cap: float) -> float:
        seconds = min(cap, self.absolute - self.loop.time())
        if seconds <= 0:
            raise ContractError("codex_judge_timeout", "Codex judge exceeded its deadline")
        return seconds


def _write_verdict_schema(root: Path) -> Path:
    schema = root / "verdict.schema.json"
    try:
        schema.write_text(json.dumps(_Verdict.model_json_schema()))
    except OSError:
        raise ContractError(
            "codex_judge_workspace_unavailable", "Codex judge scratch workspace is unavailable"
        ) from None
    return schema


def _make_observation(
    verdict: _Verdict, raw: bytes, prompt: bytes, settings: dict[str, object]
) -> CodexJudgeObservation:
    payload = verdict.model_dump(mode="json")
    result_json = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return CodexJudgeObservation(
        verdict.score,
        tuple(verdict.satisfied_assertion_ids),
        verdict.rationale,
        canonical_json_sha256(payload),
        hashlib.sha256(prompt).hexdigest(),
        canonical_json_sha256(settings),
        hashlib.sha256(raw).hexdigest(),
        result_json,
    )


def _selected_case_evidence(
    inputs: SelectedCaseJudgeInput, observed: CodexJudgeObservation, identity: ProviderIdentityV2, result_ref: str
) -> SelectedCaseJudgeEvidence:
    return SelectedCaseJudgeEvidence(
        candidate=inputs.request.candidate,
        scenario_set_id=inputs.request.scenario_set_id,
        case_id=inputs.request.case_id,
        provider=inputs.request.provider,
        output_sha256=inputs.output_sha256,
        assertion_contract_sha256=inputs.assertion_contract_sha256,
        judge=identity,
        satisfied_assertion_ids=observed.satisfied_assertion_ids,
        judge_result_sha256=observed.result_sha256,
        evidence_refs=(result_ref,),
    )


@dataclass(frozen=True, slots=True)
class CodexCalibrationJudgeAdapter:
    """Expose observed scores while retaining the delegate's evidence lifecycle."""

    delegate: CodexJudgeAdapter

    def capability_owner(self) -> CodexJudgeAdapter:
        """Expose single-use ownership without reading delegate identity or settings."""
        return self.delegate

    @property
    def identity(self) -> ProviderIdentityV2:
        """Bind the current delegate's CLI and requested settings."""
        return self.delegate.identity

    @property
    def parameters(self) -> CodexNativeJudgeParameters:
        """Retain the native declaration of unavailable temperature control."""
        return self.delegate.parameters

    async def judge(self, inputs: SelectedCaseJudgeInput) -> CalibrationJudgeVerdict:
        """Join the actual numeric observation to retained selected-case evidence."""
        evidence = await self.delegate.judge(inputs)
        observation = self.delegate.last_observation
        if observation is None:
            raise ContractError("codex_judge_incomplete", "Calibration requires an actual numeric observation")
        return CalibrationJudgeVerdict(evidence=evidence, score=observation.score)

    async def cleanup(self) -> None:
        """Delegate single-use closure and bounded active-process cleanup."""
        if await cast(Awaitable[object], self.delegate.cleanup()) is not None:
            raise ContractError("codex_judge_cleanup_failed", "Calibration delegate cleanup must return None")
