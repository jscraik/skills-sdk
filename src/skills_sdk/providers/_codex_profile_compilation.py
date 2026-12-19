"""Bind explicit profile inputs to a matched plan, without executing a provider.

This private capture is not an effective-settings or execution receipt. Adapters
must separately establish that the captured settings were applied.
"""

from __future__ import annotations

import hashlib
import json
import tomllib
from dataclasses import asdict, dataclass, field
from typing import Literal, cast

from pydantic import ValidationError

from skills_sdk.core.digests import canonical_json_sha256
from skills_sdk.core.errors import ContractError
from skills_sdk.models.matched_comparison import MatchedComparisonPlan, MatchedLaneSpec
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.scorer_quality import ScorerJudgeParameters
from skills_sdk.providers._codex_profile import (
    _SETTING_FIELDS,
    _parse_codex_defaults,
    _parse_codex_profile,
    _ParsedCodexProfile,
    _validate_settings,
)
from skills_sdk.providers._codex_profile_resolution import (
    _reasoning_levels,
    _resolve_profile_dependencies,
    _ResolvedProfileDependencies,
)


@dataclass(frozen=True, slots=True)
class _CodexProfileSource:
    """Explicit bytes; the logical name is never interpreted as a file path."""

    name: str
    profile_bytes: bytes = field(repr=False)
    provider_bytes: bytes | None = field(default=None, repr=False)
    catalogue_bytes: bytes | None = field(default=None, repr=False)
    defaults_bytes: bytes | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class _CodexProfileBinding:
    """Capture provenance and plan identity, not clearance to call a provider."""

    profile_name: str
    role: Literal["generator", "judge"]
    plan_sha256: str
    lane_sha256: str
    inputs_sha256: str
    native_model: str
    portable_model: str


def _binding_error(code: str = "model_profile_plan_mismatch") -> ContractError:
    return ContractError(
        code, "select a matching named profile and rebind the current matched plan and explicit inputs"
    )


_ProfileLane = Literal["local", "cloud"]
_ProfileRole = Literal["generator", "judge"]
_PROFILE_LANES: dict[str, _ProfileLane] = {"oss-local.config.toml": "local", "oss-cloud.config.toml": "cloud"}


def _capture_codex_profile(source: _CodexProfileSource) -> tuple[_ParsedCodexProfile, str]:
    """Bind every supplied input before returning a stable adapter identity."""
    lane = _selected_lane(source)
    selected = _parse_codex_profile(source.profile_bytes, lane)
    _parse_codex_defaults(source.defaults_bytes)
    dependencies = _resolve_profile_dependencies(
        selected, source.profile_bytes, source.provider_bytes, source.catalogue_bytes
    )
    return selected, _source_input_digest(source, selected.profile_sha256, dependencies)


def _selected_lane(source: _CodexProfileSource) -> _ProfileLane:
    if type(source) is not _CodexProfileSource or type(source.name) is not str or source.name not in _PROFILE_LANES:
        raise _binding_error("invalid_model_profile_selection")
    return _PROFILE_LANES[source.name]


def _source_input_digest(
    source: _CodexProfileSource, profile_sha256: str, dependencies: _ResolvedProfileDependencies
) -> str:
    defaults = source.defaults_bytes
    return canonical_json_sha256(
        {
            "binding_contract": "codex-profile-offline/v1",
            "profile_name": source.name,
            "profile_sha256": profile_sha256,
            "dependencies": asdict(dependencies),
            "defaults_sha256": hashlib.sha256(defaults).hexdigest() if defaults is not None else None,
        }
    )


def _bind_codex_profile(
    plan: object, source: _CodexProfileSource, role: _ProfileRole = "generator"
) -> _CodexProfileBinding:
    """Bind explicit profile provenance to the chosen plan role."""
    if type(role) is not str or role not in {"generator", "judge"}:
        raise _binding_error("invalid_model_profile_selection")
    try:
        current = MatchedComparisonPlan.model_validate(plan)
        return _plan_profile_binding(current, source, role)
    except (ValidationError, TypeError, ValueError) as error:
        if isinstance(error, ContractError):
            raise
        raise _binding_error() from None


def _plan_profile_binding(
    plan: MatchedComparisonPlan, source: _CodexProfileSource, role: _ProfileRole
) -> _CodexProfileBinding:
    selected, inputs_sha256 = _capture_codex_profile(source)
    lane = _bound_profile_lane(plan, selected, inputs_sha256, role)
    return _CodexProfileBinding(
        source.name,
        role,
        plan.digest,
        canonical_json_sha256(lane.model_dump(mode="json")),
        inputs_sha256,
        selected.model,
        f"{selected.provider}/{selected.model}",
    )


def _bound_profile_lane(
    plan: MatchedComparisonPlan, selected: _ParsedCodexProfile, digest: str, role: _ProfileRole
) -> MatchedLaneSpec:
    lane = next(item for item in plan.lanes if item.lane == selected.lane)
    identity = lane.generator if role == "generator" else lane.judge
    _require_profile_identity(selected, digest, identity)
    return lane


def _require_profile_identity(selected: _ParsedCodexProfile, inputs_sha256: str, identity: ProviderIdentityV2) -> None:
    if (
        identity.provider_id != selected.provider
        or identity.model_id != f"{selected.provider}/{selected.model}"
        or identity.adapter_id != "codex-profile-offline-v1"
        or identity.adapter_version_or_digest != inputs_sha256
    ):
        raise _binding_error()


def _check_codex_profile_binding(binding: _CodexProfileBinding, plan: object, source: _CodexProfileSource) -> None:
    """Reject changed input/plan capture; never interpret a binding as approval."""
    if type(binding) is not _CodexProfileBinding:
        raise _binding_error("model_profile_binding_changed")
    try:
        current = _bind_codex_profile(plan, source, binding.role)
    except ContractError:
        raise _binding_error("model_profile_binding_changed") from None
    if current != binding:
        raise _binding_error("model_profile_binding_changed")


@dataclass(frozen=True, slots=True)
class _CodexProfileInvocation:
    """Immutable private driver input; compiling it does not execute a provider."""

    binding: _CodexProfileBinding
    configuration_sha256: str
    configuration_json: str = field(repr=False)


def _configuration_options(
    source: _CodexProfileSource, data: dict[str, object], model: dict[str, object]
) -> dict[str, object]:
    options = _parse_codex_defaults(source.defaults_bytes)
    options.update(_catalogue_defaults(model))
    options.update({key: value for key, value in data.items() if key in _SETTING_FIELDS})
    if set(options) != _SETTING_FIELDS:
        raise ContractError(
            "model_profile_settings_missing", "supply explicit defaults for every unresolved profile setting"
        )
    _validate_settings(options)
    _require_advertised_effort(options["model_reasoning_effort"], model)
    return options


def _catalogue_defaults(model: dict[str, object]) -> dict[str, object]:
    fields = (
        ("model_reasoning_effort", "default_reasoning_level"),
        ("model_reasoning_summary", "default_reasoning_summary"),
    )
    return {option: model[key] for option, key in fields if model.get(key) is not None}


def _require_advertised_effort(effort: object, model: dict[str, object]) -> None:
    if "supported_reasoning_levels" in model and effort not in _reasoning_levels(model["supported_reasoning_levels"]):
        raise ContractError(
            "model_profile_reasoning_mismatch", "select a reasoning effort advertised by the supplied model"
        )


def _compile_codex_profile(
    plan: object, source: _CodexProfileSource, role: _ProfileRole = "generator"
) -> _CodexProfileInvocation:
    """Compile explicit profile, catalogue and caller default inputs in precedence order."""
    binding = _bind_codex_profile(plan, source, role)
    configuration = _compiled_configuration(plan, source, binding, role)
    return _CodexProfileInvocation(
        binding, canonical_json_sha256(configuration), json.dumps(configuration, sort_keys=True, separators=(",", ":"))
    )


def _compiled_configuration(
    plan: object, source: _CodexProfileSource, binding: _CodexProfileBinding, role: _ProfileRole
) -> dict[str, object]:
    current = MatchedComparisonPlan.model_validate(plan)
    lane = current.lanes[0 if source.name == "oss-local.config.toml" else 1]
    data = tomllib.loads(source.profile_bytes.decode("utf-8"))
    providers = _compilation_providers(source, data)
    model = _compilation_model(source, binding)
    judge = cast(ScorerJudgeParameters, lane.judge_parameters)
    parameters = lane.generator_parameters if role == "generator" else judge
    provider = cast(str, data["model_provider"])
    transport = _ProfileTransport(provider, providers[provider])
    configuration = _invocation_configuration(binding.native_model, transport, model, parameters)
    configuration["options"] = _configuration_options(source, data, model)
    return configuration


def _compilation_providers(source: _CodexProfileSource, data: dict[str, object]) -> dict[str, object]:
    if source.provider_bytes is not None:
        return tomllib.loads(source.provider_bytes.decode("utf-8"))["model_providers"]
    return cast(dict[str, object], data.get("model_providers", {}))


def _compilation_model(source: _CodexProfileSource, binding: _CodexProfileBinding) -> dict[str, object]:
    if source.catalogue_bytes is None:
        return {}
    models = json.loads(source.catalogue_bytes)["models"]
    return next(item for item in models if item["slug"] == binding.native_model)


@dataclass(frozen=True, slots=True)
class _ProfileTransport:
    provider: str
    declaration: object


_DISABLED_FEATURES = ("plugins", "apps", "code_mode", "code_mode_only", "skill_mcp_dependency_install")


def _invocation_configuration(
    model_name: str, transport: _ProfileTransport, model: dict[str, object], parameters: ScorerJudgeParameters
) -> dict[str, object]:
    return {
        "model": model_name,
        "model_provider": transport.provider,
        "transport": transport.declaration,
        "features": dict.fromkeys(_DISABLED_FEATURES, False),
        "mcp_servers": {},
        "catalogue_model": model or None,
        "temperature": parameters.temperature,
        "trial_count": parameters.trial_count,
    }


def describe_codex_profile(source: _CodexProfileSource, *, model_revision: str) -> ProviderIdentityV2:
    """Return input-bound identity for a frozen lane; this grants no execution authority."""
    selected, digest = _capture_codex_profile(source)
    return ProviderIdentityV2(
        provider_id=selected.provider,
        provider_kind="llm",
        model_id=f"{selected.provider}/{selected.model}",
        version_or_digest=model_revision,
        adapter_id="codex-profile-offline-v1",
        adapter_version_or_digest=digest,
    )
