"""Scorer controls and candidate-bound assessment receipts."""

from __future__ import annotations

import re
from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, ValidationInfo, field_validator, model_validator

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.models.inventory import NonEmptyText, _ContractModel, _literal_field, _model_field
from skills_sdk.models.package import PackageCandidateIdentity
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_execution import _identity_is_public
from skills_sdk.models.scenario_quality import ScenarioQualityFinding

_ScorerQualityReceiptVersions = Literal["native-scorer-quality/v1", "scorer-quality/v1"]
_ScorerCalibrationReceiptVersions = Literal["native-scorer-calibration/v1", "scorer-calibration/v1"]


class ScorerJudgeParameters(_ContractModel):
    model_config = ConfigDict(revalidate_instances="always")

    model: NonEmptyText
    temperature: float = Field(allow_inf_nan=False, strict=True)
    trial_count: int = Field(ge=1, strict=True)


_MCP_NAME_LIMIT = 64
_MCP_SERVER_LIMIT = 64


class CodexNativeJudgeParameters(_ContractModel):
    """Frozen requested CLI controls; temperature is explicitly unavailable."""

    model_config = ConfigDict(revalidate_instances="always")
    schema_version: Literal["codex-native-judge-parameters/v1"] = "codex-native-judge-parameters/v1"
    model: NonEmptyText
    cli_version: NonEmptyText
    reasoning_effort: Literal["low", "medium", "high"]
    temperature: None = None
    temperature_control: Literal["not_exposed_by_codex_cli"] = "not_exposed_by_codex_cli"
    trial_count: Literal[1] = 1
    timeout_seconds: int = Field(ge=1, le=300, strict=True)
    sandbox: Literal["read-only"] = "read-only"
    web_search: Literal["disabled"] = "disabled"
    shell_tool: Literal[False] = False
    apps: Literal[False] = False
    plugins: Literal[False] = False
    ephemeral: Literal[True] = True
    disabled_mcp_servers: tuple[Annotated[str, Field(min_length=1, max_length=_MCP_NAME_LIMIT)], ...] = Field(
        max_length=_MCP_SERVER_LIMIT
    )

    @field_validator("trial_count", "shell_tool", "apps", "plugins", "ephemeral", mode="before")
    @classmethod
    def exact_controls(cls, value: object, info: ValidationInfo) -> object:
        """Do not coerce boolean trials or numeric capability flags."""
        if type(value) not in (bool, int):
            raise ValueError("native controls require exact scalar types")
        if info.field_name == "trial_count":
            _require_single_trial(value)
        elif type(value) is not bool:
            raise ValueError("capability controls require booleans")
        return value

    @field_validator("model", "cli_version", mode="before")
    @classmethod
    def public_identity(cls, value: object, info: ValidationInfo) -> str:
        """Require the same canonical public identities as the executable adapter."""
        if type(value) is not str:
            raise ValueError("native identities must be strings")
        _validate_native_identity(value, info.field_name)
        if not _native_identity_is_portable(value):
            raise ValueError("native identities must be public and portable")
        return value

    @field_validator("disabled_mcp_servers", mode="before")
    @classmethod
    def simple_unique_names(cls, value: object) -> object:
        """Bind an explicit, unique list of configuration keys."""
        if not isinstance(value, (list, tuple)) or len(value) > _MCP_SERVER_LIMIT:
            raise ValueError("MCP names must be unique simple keys")
        if not all(map(_valid_native_mcp_name, value)) or len(set(value)) != len(value):
            raise ValueError("MCP names must be unique simple keys")
        return value

    def settings_sha256(self) -> str:
        """Bind only the settings actually compiled into invocation arguments."""
        return canonical_json_sha256(self.model_dump(mode="json", exclude={"schema_version"}))


def _require_single_trial(value: object) -> None:
    if type(value) is not int or value != 1:
        raise ValueError("native calibration requires one trial per fresh capability")


def _validate_native_identity(value: str, field_name: str | None) -> None:
    ProviderIdentityV2(
        provider_id="codex",
        provider_kind="agent",
        model_id=value if field_name == "model" else "model",
        version_or_digest=value if field_name == "cli_version" else "v1",
        adapter_id="codex-cli-judge",
        adapter_version_or_digest="v1",
    )


def _native_identity_is_portable(value: str) -> bool:
    return (
        _identity_is_public(value)
        and not PurePosixPath(value).is_absolute()
        and not PureWindowsPath(value).drive
        and not value.startswith(("~", "\\"))
    )


def _valid_native_mcp_name(name: object) -> bool:
    return type(name) is str and 1 <= len(name) <= _MCP_NAME_LIMIT and re.fullmatch(r"[A-Za-z0-9_-]+", name) is not None


_JudgeParameters = ScorerJudgeParameters | CodexNativeJudgeParameters


class ScorerQualityReceipt(_ContractModel):
    schema_version: Annotated[_ScorerQualityReceiptVersions, _literal_field("scorer-quality/v1")] = "scorer-quality/v1"
    candidate: PackageCandidateIdentity | None = None
    status: Literal["pass", "blocked"]
    scorer_id: str = ""
    scorer_version_or_digest: str = ""
    parameters: Annotated[_JudgeParameters | None, _model_field(ScorerJudgeParameters | None)] = None
    pass_threshold: float | None = Field(default=None, gt=0, le=1, strict=True)
    calibration_probe_count: int = Field(default=0, ge=0, strict=True)
    findings: tuple[ScenarioQualityFinding, ...] = ()
    mutation_performed: Literal[False] = False
    network_used: Literal[False] = False
    execution_performed: Literal[False] = False

    @model_validator(mode="after")
    def status_matches_findings(self) -> ScorerQualityReceipt:
        if self.status == "pass" and not self._has_passing_evidence():
            raise ValueError("passing scorer quality requires a candidate, probes, and no findings")
        if self.status == "blocked" and not self.findings:
            raise ValueError("blocked scorer quality requires findings")
        return self

    def _has_passing_evidence(self) -> bool:
        if self.candidate is None or self.findings or self.calibration_probe_count < 6:
            return False
        return self.pass_threshold is not None and _present_identifiers(self.scorer_id, self.scorer_version_or_digest)


def _present_identifiers(*identifiers: str) -> bool:
    return all(value.strip() for value in identifiers)


class ScorerCalibrationMetrics(_ContractModel):
    model_config = ConfigDict(revalidate_instances="always")

    tp: int = Field(ge=0, strict=True)
    tn: int = Field(ge=0, strict=True)
    fp: int = Field(ge=0, strict=True)
    fn: int = Field(ge=0, strict=True)


class ScorerCalibrationAppliedPolicy(_ContractModel):
    model_config = ConfigDict(revalidate_instances="always")

    threshold: float = Field(gt=0, le=1, strict=True)
    minimum_examples: int = Field(ge=1, strict=True)
    minimum_true_positives: int = Field(ge=1, strict=True)
    minimum_true_negatives: int = Field(ge=1, strict=True)
    max_false_positives: int = Field(ge=0, strict=True)
    max_false_negatives: int = Field(ge=0, strict=True)


class ScorerCalibrationRates(_ContractModel):
    model_config = ConfigDict(revalidate_instances="always")

    tpr: float | None = Field(default=None, ge=0, le=1, strict=True)
    tnr: float | None = Field(default=None, ge=0, le=1, strict=True)
    precision: float | None = Field(default=None, ge=0, le=1, strict=True)
    accuracy: float | None = Field(default=None, ge=0, le=1, strict=True)


class ScorerCalibrationReceipt(_ContractModel):
    schema_version: Annotated[_ScorerCalibrationReceiptVersions, _literal_field("scorer-calibration/v1")] = (
        "scorer-calibration/v1"
    )
    candidate: PackageCandidateIdentity | None = None
    status: Literal["pass", "blocked"]
    scorer_id: str = ""
    scorer_version_or_digest: str = ""
    prompt_version: str = ""
    parameters: Annotated[_JudgeParameters | None, _model_field(ScorerJudgeParameters | None)] = None
    example_count: int = Field(default=0, ge=0, strict=True)
    effective_policy: ScorerCalibrationAppliedPolicy | None = None
    confusion_matrix: ScorerCalibrationMetrics = Field(
        default_factory=lambda: ScorerCalibrationMetrics(tp=0, tn=0, fp=0, fn=0)
    )
    metrics: ScorerCalibrationRates = Field(default_factory=ScorerCalibrationRates)
    findings: tuple[ScenarioQualityFinding, ...] = ()
    mutation_performed: Literal[False] = False
    network_used: Literal[False] = False
    execution_performed: Literal[False] = False

    @model_validator(mode="after")
    def status_matches_findings(self) -> ScorerCalibrationReceipt:
        if self.status == "pass":
            self._require_passing_policy()
        elif not self.findings:
            raise ValueError("blocked calibration requires findings")
        return self

    def _require_passing_policy(self) -> None:
        policy = self.effective_policy
        if policy is None or not self._has_passing_inputs():
            raise ValueError("passing calibration requires a candidate, examples, and no findings")
        if not self._matrix_matches_policy(policy):
            raise ValueError("passing calibration must satisfy its effective policy")
        rates = self.metrics.tpr, self.metrics.tnr, self.metrics.precision, self.metrics.accuracy
        if rates != self._expected_rates():
            raise ValueError("passing calibration metrics must match the confusion matrix")

    def _has_passing_inputs(self) -> bool:
        if self.candidate is None or self.findings or self.example_count == 0:
            return False
        identifiers = self.scorer_id, self.scorer_version_or_digest, self.prompt_version
        return self.parameters is not None and _present_identifiers(*identifiers)

    def _matrix_matches_policy(self, policy: ScorerCalibrationAppliedPolicy) -> bool:
        matrix = self.confusion_matrix
        total = matrix.tp + matrix.tn + matrix.fp + matrix.fn
        if self.example_count != total or self.example_count < policy.minimum_examples:
            return False
        return _policy_class_counts_match(matrix, policy)

    def _expected_rates(self) -> tuple[float, float, float, float]:
        matrix = self.confusion_matrix
        return (
            round(matrix.tp / (matrix.tp + matrix.fn), 6),
            round(matrix.tn / (matrix.tn + matrix.fp), 6),
            round(matrix.tp / (matrix.tp + matrix.fp), 6),
            round((matrix.tp + matrix.tn) / self.example_count, 6),
        )


def _policy_class_counts_match(matrix: ScorerCalibrationMetrics, policy: ScorerCalibrationAppliedPolicy) -> bool:
    return (
        matrix.tp >= policy.minimum_true_positives
        and matrix.tn >= policy.minimum_true_negatives
        and matrix.fp <= policy.max_false_positives
        and matrix.fn <= policy.max_false_negatives
    )


__all__ = [
    "ScorerCalibrationAppliedPolicy",
    "ScorerCalibrationMetrics",
    "ScorerCalibrationRates",
    "ScorerCalibrationReceipt",
    "ScorerJudgeParameters",
    "ScorerQualityReceipt",
]
