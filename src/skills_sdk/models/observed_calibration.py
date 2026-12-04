"""Executed calibration contracts; supplied assessment v1 remains read-only."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Self, cast

from pydantic import BaseModel, ConfigDict, Field, ModelWrapValidatorHandler, field_validator, model_validator

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.models.evaluation import ScorerProfile
from skills_sdk.models.inventory import NonEmptyText, Sha256, _ContractModel
from skills_sdk.models.native_judge import CodexNativeJudgeParameters
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_execution import ProviderExecutionBlocker, ProviderExecutionRequest, _identity_is_public
from skills_sdk.models.safety import PackageSafetyBlocker
from skills_sdk.models.scorer_quality import ScorerCalibrationAppliedPolicy, ScorerJudgeParameters
from skills_sdk.models.selected_case import SelectedCaseJudgeEvidence

_CALIBRATION_WORK_LIMIT = 4096
_CALIBRATION_DEPTH_LIMIT = 32


@dataclass(slots=True)
class _CalibrationAudit:
    stack: list[tuple[object, int, bool]]
    active: set[int] = field(default_factory=set)
    completed: set[int] = field(default_factory=set)
    remaining: int = _CALIBRATION_WORK_LIMIT

    def run(self) -> None:
        while self.stack:
            item, depth, leaving = self.stack.pop()
            if leaving:
                self.active.remove(id(item))
                self.completed.add(id(item))
            else:
                self.inspect(item, depth)

    def inspect(self, item: object, depth: int) -> None:
        self.remaining = _charge_calibration_value(self.remaining, depth)
        if not _requires_audit(item):
            return
        identity = id(item)
        if identity in self.active:
            raise ValueError("calibration input contains a cycle")
        if identity not in self.completed:
            self.enter(item, depth, identity)

    def enter(self, item: object, depth: int, identity: int) -> None:
        members = _audited_members(item)
        if len(members) > self.remaining:
            raise ValueError("calibration input exceeds its work boundary")
        self.active.add(identity)
        self.stack.append((item, depth, True))
        self.stack.extend((member, depth + 1, False) for member in members)


def _charge_calibration_value(remaining: int, depth: int) -> int:
    remaining -= 1
    if remaining < 0 or depth > _CALIBRATION_DEPTH_LIMIT:
        raise ValueError("calibration input exceeds its nesting or work boundary")
    return remaining


def _audit_copied_members(value: object) -> None:
    """Reject hidden copied members before a serializer can omit or coerce them."""
    _CalibrationAudit([(value, 0, False)]).run()


def _requires_audit(item: object) -> bool:
    _reject_calibration_coercion(item)
    if _audit_can_descend(item):
        return True
    if item is None or type(item) in (str, bool, int, float, datetime):
        return False
    raise ValueError("calibration input requires canonical containers and scalars")


def _reject_calibration_coercion(item: object) -> None:
    if isinstance(item, (bytes, bytearray, memoryview)):
        raise ValueError("calibration input must not coerce byte strings")
    if isinstance(item, Mapping) and type(item) is not dict:
        raise ValueError("calibration raw mappings require canonical dictionaries")


def _audit_can_descend(item: object) -> bool:
    return isinstance(item, BaseModel) or type(item) in (dict, tuple, list)


def _audited_members(item: object) -> tuple[object, ...] | list[object]:
    if isinstance(item, BaseModel):
        return _audited_model_fields(item)
    if isinstance(item, dict):
        _verify_json_keys(item)
        return tuple(item.values())
    return cast(tuple[object, ...] | list[object], item)


def _audited_model_fields(item: BaseModel) -> tuple[object, ...]:
    if type(item) not in _CANONICAL_CALIBRATION_MODELS:
        raise ValueError("calibration requires canonical SDK model classes")
    if set(item.__dict__) - set(type(item).model_fields) or item.__pydantic_extra__:
        raise ValueError("copied calibration models contain unknown fields")
    return tuple(item.__dict__.values())


def _verify_json_keys(item: dict[object, object]) -> None:
    if any(type(key) is not str for key in item):
        raise ValueError("calibration input requires string dictionary keys")


@dataclass(slots=True)
class _CanonicalCalibrationInput:
    remaining: int = _CALIBRATION_WORK_LIMIT

    def copy(self, item: object, depth: int) -> object:
        self.remaining = _charge_calibration_value(self.remaining, depth)
        if isinstance(item, BaseModel):
            return self.copy(item.__dict__, depth + 1)
        if isinstance(item, dict):
            return self.copy_mapping(item, depth + 1)
        return self.copy_value(item, depth)

    def copy_mapping(self, item: dict[object, object], depth: int) -> dict[object, object]:
        return {key: self.copy(member, depth) for key, member in item.items()}

    def copy_value(self, item: object, depth: int) -> object:
        if isinstance(item, (tuple, list)):
            return [self.copy(member, depth + 1) for member in item]
        if isinstance(item, datetime):
            return datetime.isoformat(item)
        return item


def _canonical_calibration_input(value: object) -> object:
    """Rebuild bounded raw members without invoking model serializers."""
    _audit_copied_members(value)
    return _CanonicalCalibrationInput().copy(value, 0)


class _ObservedContractModel(_ContractModel):
    """Revalidate copied instances without changing frozen contract families."""

    model_config = ConfigDict(revalidate_instances="always")

    @model_validator(mode="wrap")
    @classmethod
    def copied_members_are_explicit(cls, value: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        """Preserve unknown-field rejection for typed and mixed nested inputs."""
        return handler(_canonical_calibration_input(value))


class HeldOutCalibrationProbe(_ObservedContractModel):
    """A host-retained label bound to the exact held-out provider output."""

    probe_id: NonEmptyText
    output_sha256: Sha256
    expected_label: Literal["pass", "fail"]


class _CalibrationPlanBase[Parameters: (ScorerJudgeParameters, CodexNativeJudgeParameters)](_ObservedContractModel):
    """Freeze candidate, judge, parameters, scorer, held-out outputs and policy."""

    candidate: PackageCandidateIdentity
    scorer: ScorerProfile
    judge: ProviderIdentityV2
    parameters: Parameters
    policy: ScorerCalibrationAppliedPolicy
    assertion_contract_sha256: Sha256
    probes: tuple[HeldOutCalibrationProbe, ...] = Field(min_length=2, max_length=64)

    @field_validator("candidate", "scorer", "judge", "parameters", "policy", "probes", mode="before")
    @classmethod
    def normalize_nested_models(cls, value: object) -> object:
        """Revalidate copied members without laundering bools into numeric fields."""
        return _canonical_calibration_input(value)

    @model_validator(mode="after")
    def bindings_and_coverage(self) -> Self:
        """Reject contradictory coverage rather than accepting caller completion IDs."""
        self._require_public_calibration_identity()
        self._require_probe_binding()
        self._require_calibration_policy()
        return self

    def _require_public_calibration_identity(self) -> None:
        public_values = [
            *self.candidate.model_dump(mode="json").values(),
            self.scorer.scorer_id,
            self.scorer.version_or_digest,
            self.parameters.model,
            *self.scorer.calibration_probe_ids,
            *self.judge.model_dump(mode="json").values(),
        ]
        if not all(map(_public_identity, public_values)):
            raise ValueError("calibration identities must be portable and public")
        if self.scorer.candidate != self.candidate or not self.scorer.calibration_required:
            raise ValueError("observed calibration requires the candidate's calibration-required scorer")

    def _require_probe_binding(self) -> None:
        if not self._held_out_order_matches():
            raise ValueError("held-out probes must exactly match declared scorer order")
        if not self._unique_probe_outputs():
            raise ValueError("held-out outputs must be distinct")
        if {probe.expected_label for probe in self.probes} != {"pass", "fail"}:
            raise ValueError("calibration needs positive and negative held-out labels")

    def _held_out_order_matches(self) -> bool:
        return tuple(probe.probe_id for probe in self.probes) == self.scorer.calibration_probe_ids

    def _unique_probe_outputs(self) -> bool:
        return len({probe.output_sha256 for probe in self.probes}) == len(self.probes)

    def _require_calibration_policy(self) -> None:
        if self.parameters.model != self.judge.model_id:
            raise ValueError("calibration parameters must bind the judge model")
        if self.policy.threshold != self.scorer.pass_threshold:
            raise ValueError("calibration threshold must bind the scorer")
        if len(self.probes) < self.policy.minimum_examples:
            raise ValueError("calibration coverage is below policy")
        if len(self.probes) * self.parameters.trial_count > 128:
            raise ValueError("observed calibration is bounded to 128 executions")


def _public_identity(value: object) -> bool:
    return isinstance(value, str) and _identity_is_public(value)


class ObservedCalibrationPlan(_CalibrationPlanBase[ScorerJudgeParameters]):
    """Freeze candidate, judge, parameters, scorer, held-out outputs and policy."""

    schema_version: Literal["observed-calibration-plan/v1"] = "observed-calibration-plan/v1"


class NativeCalibrationPlan(_CalibrationPlanBase[CodexNativeJudgeParameters]):
    """Separate native family; preserve all existing candidate and safety gates."""

    schema_version: Literal["native-calibration-plan/v1"] = "native-calibration-plan/v1"
    rubric_sha256: Sha256

    @model_validator(mode="after")
    def native_identity_binding(self) -> Self:
        """Bind the CLI revision and complete requested settings into judge identity."""
        if any(not _identity_is_public(name) for name in self.parameters.disabled_mcp_servers):
            raise ValueError("native calibration MCP names must be public identities")
        if not self._matches_native_cli() or self.judge.adapter_version_or_digest != self._settings_digest():
            raise ValueError("native calibration requires exact Codex CLI/settings binding")
        return self

    def _matches_native_cli(self) -> bool:
        return (
            self.judge.provider_id == "codex"
            and self.judge.provider_kind == "agent"
            and self.judge.adapter_id == "codex-cli-judge"
            and self.judge.version_or_digest == self.parameters.cli_version
        )

    def _settings_digest(self) -> str:
        return canonical_json_sha256(
            {
                "settings": self.parameters.model_dump(mode="json", exclude={"schema_version"}),
                "rubric_sha256": self.rubric_sha256,
            }
        )


class CalibrationJudgeVerdict(_ObservedContractModel):
    """Numeric judgment from an invoked adapter, bound to its actual output."""

    evidence: SelectedCaseJudgeEvidence
    score: float = Field(ge=0, le=1, strict=True, allow_inf_nan=False)

    @field_validator("evidence", mode="before")
    @classmethod
    def revalidate_evidence(cls, value: object) -> object:
        """Do not trust copied nested judge evidence models."""
        return ObservedCalibrationPlan.normalize_nested_models(value)


class ObservedCalibrationProbeResult(_ObservedContractModel):
    """Redacted per-output execution result; raw outputs never enter the receipt."""

    probe_id: NonEmptyText
    trial_index: int = Field(ge=0, strict=True)
    output_sha256: Sha256
    expected_label: Literal["pass", "fail"]
    predicted_label: Literal["pass", "fail"]
    score: float = Field(ge=0, le=1, strict=True, allow_inf_nan=False)
    judge_result_sha256: Sha256


class _CalibrationReceiptBase[Plan: (ObservedCalibrationPlan, NativeCalibrationPlan)](_ObservedContractModel):
    """Observed callback proof, not authenticated external judge or promotion proof."""

    plan: Plan | None = None
    status: Literal["pass", "blocked"]
    results: tuple[ObservedCalibrationProbeResult, ...] = ()
    blocker: PackageSafetyBlocker | None = None
    judge_invocation_count: int = Field(ge=0, le=128, strict=True)
    judge_execution_performed: bool = Field(strict=True)
    evidence_scope: Literal["observed_adapter_callbacks"] = "observed_adapter_callbacks"
    external_authenticity_verified: Literal[False] = False
    mutation_performed: Literal[False] = False
    promotion_authorized: Literal[False] = False

    @field_validator("mutation_performed", "promotion_authorized", "external_authenticity_verified", mode="before")
    @classmethod
    def false_only(cls, value: object) -> object:
        """Keep model and JSON schema false-only boundaries identical."""
        if value is not False:
            raise ValueError("observed calibration cannot authorise mutation or promotion")
        return value

    @field_validator("plan", "results", "blocker", mode="before")
    @classmethod
    def normalize_nested_models(cls, value: object) -> object:
        """Revalidate nested copied models, including blocked partial results."""
        return ObservedCalibrationPlan.normalize_nested_models(value)

    @model_validator(mode="after")
    def completed_results_bind_plan(self) -> Self:
        """Require full ordered execution coverage and confusion-matrix policy."""
        self._require_execution_flag()
        if self.plan is None:
            self._require_pre_execution_blocker()
            return self
        trials = _declared_trials(self.plan)
        counts = self._count_completed_trials(trials, self.plan.policy.threshold)
        if self.status == "blocked":
            self._require_blocked_trial_evidence(counts, len(trials))
        else:
            self._require_passing_trial_evidence(counts, len(trials), self.plan.policy)
        return self

    def _require_execution_flag(self) -> None:
        if (
            self.judge_execution_performed != (self.judge_invocation_count > 0)
            or len(self.results) > self.judge_invocation_count
        ):
            raise ValueError("executed calibration results must match execution flag")

    def _require_pre_execution_blocker(self) -> None:
        if self._has_execution_evidence() or self.status != "blocked" or self.blocker is None:
            raise ValueError("calibration without a plan requires a pre-execution blocker")
        if self.blocker.code != "invalid_calibration_input":
            raise ValueError("calibration without a plan requires an input blocker")

    def _count_completed_trials(
        self, trials: list[tuple[HeldOutCalibrationProbe, int]], threshold: float
    ) -> dict[str, int]:
        if self.judge_invocation_count > len(trials):
            raise ValueError("calibration invocations cannot exceed the declared batch")
        counts = {"tp": 0, "tn": 0, "fp": 0, "fn": 0}
        for result, (probe, trial) in zip(self.results, trials[: len(self.results)], strict=True):
            _require_trial_binding(result, probe, trial)
            _require_frozen_threshold(result, threshold)
            key = _CONFUSION_KEYS[(result.expected_label, result.predicted_label)]
            counts[key] += 1
        return counts

    def _require_blocked_trial_evidence(self, counts: dict[str, int], expected: int) -> None:
        if self.blocker is None:
            raise ValueError("blocked calibration requires a typed blocker")
        if self.judge_invocation_count > len(self.results) + 1:
            raise ValueError("first-stop calibration cannot retain multiple unrecorded invocations")
        self._blocked_evidence_matches_code(counts, expected)

    def _require_passing_trial_evidence(
        self, counts: dict[str, int], expected: int, policy: ScorerCalibrationAppliedPolicy
    ) -> None:
        if self.blocker is not None or not self.judge_execution_performed:
            raise ValueError("passing calibration requires a complete executed plan")
        if not self._complete_batch(expected):
            raise ValueError("partial calibration cannot pass")
        if _confusion_policy_failed(counts, policy):
            raise ValueError("executed calibration does not satisfy its confusion-matrix policy")

    def _complete_batch(self, expected: int) -> bool:
        return len(self.results) == expected and self.judge_invocation_count == expected

    def _blocked_evidence_matches_code(self, counts: dict[str, int], expected_count: int) -> None:
        """Recovery codes must describe the evidence the sequential service retained."""
        assert self.blocker is not None and self.plan is not None
        if self.blocker.code == "calibration_policy_failed":
            self._require_policy_failure(counts, expected_count, self.plan.policy)
        elif self.blocker.code in {"calibration_execution_failed", "calibration_execution_incomplete"}:
            self._require_unfinished_prefix(expected_count)
        elif self._has_execution_evidence():
            raise ValueError("pre-execution blockers cannot retain judge invocations")

    def _has_execution_evidence(self) -> bool:
        return bool(self.results) or bool(self.judge_invocation_count)

    def _require_policy_failure(
        self, counts: dict[str, int], expected: int, policy: ScorerCalibrationAppliedPolicy
    ) -> None:
        failed = _confusion_policy_failed(counts, policy)
        if not self._complete_batch(expected) or not failed:
            raise ValueError("policy failure requires complete observed results failing the frozen policy")

    def _require_unfinished_prefix(self, expected_count: int) -> None:
        if len(self.results) >= expected_count:
            raise ValueError("execution failure requires an unfinished result prefix")


_CONFUSION_KEYS = {("pass", "pass"): "tp", ("fail", "fail"): "tn", ("fail", "pass"): "fp", ("pass", "fail"): "fn"}


def _declared_trials(
    plan: ObservedCalibrationPlan | NativeCalibrationPlan,
) -> list[tuple[HeldOutCalibrationProbe, int]]:
    return [(probe, trial) for probe in plan.probes for trial in range(plan.parameters.trial_count)]


def _require_trial_binding(result: ObservedCalibrationProbeResult, probe: HeldOutCalibrationProbe, trial: int) -> None:
    expected = (probe.probe_id, probe.output_sha256, probe.expected_label)
    actual = (result.probe_id, result.output_sha256, result.expected_label)
    if result.trial_index != trial or actual != expected:
        raise ValueError("executed calibration must bind ordered held-out outputs")


def _require_frozen_threshold(result: ObservedCalibrationProbeResult, threshold: float) -> None:
    predicted = "pass" if result.score >= threshold else "fail"
    if result.predicted_label != predicted:
        raise ValueError("calibration verdict must use the frozen threshold")


def _confusion_policy_failed(counts: dict[str, int], policy: ScorerCalibrationAppliedPolicy) -> bool:
    return (
        counts["tp"] < policy.minimum_true_positives
        or counts["tn"] < policy.minimum_true_negatives
        or counts["fp"] > policy.max_false_positives
        or counts["fn"] > policy.max_false_negatives
    )


class ObservedCalibrationReceipt(_CalibrationReceiptBase[ObservedCalibrationPlan]):
    """Observed callback proof, not authenticated external judge or promotion proof."""

    schema_version: Literal["observed-calibration/v1"] = "observed-calibration/v1"


class NativeCalibrationReceipt(_CalibrationReceiptBase[NativeCalibrationPlan]):
    """Native callback proof; never external authenticity or release clearance."""

    schema_version: Literal["native-calibration/v1"] = "native-calibration/v1"


_CANONICAL_CALIBRATION_MODELS = frozenset(
    {
        CalibrationJudgeVerdict,
        HeldOutCalibrationProbe,
        ObservedCalibrationPlan,
        ObservedCalibrationProbeResult,
        ObservedCalibrationReceipt,
        NativeCalibrationPlan,
        NativeCalibrationReceipt,
        CodexNativeJudgeParameters,
        PackageCandidateIdentity,
        ScorerProfile,
        ProviderIdentityV2,
        ScorerJudgeParameters,
        ScorerCalibrationAppliedPolicy,
        SelectedCaseJudgeEvidence,
        PackageSafetyBlocker,
        ProviderExecutionRequest,
        ProviderExecutionBlocker,
    }
)
