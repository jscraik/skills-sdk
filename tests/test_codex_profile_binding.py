"""Cover explicit profile input parsing and binding without provider calls."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from typing import Any, Literal

import pytest
from test_matched_comparison import _plan

from skills_sdk.core.errors import ContractError
from skills_sdk.models.matched_comparison import MatchedComparisonPlan
from skills_sdk.providers._codex_profile import _parse_codex_profile
from skills_sdk.providers._codex_profile_binding import (
    _bind_codex_profile,
    _capture_codex_profile,
    _check_codex_profile_binding,
    _CodexProfileSource,
)
from tests.installed_observed_calibration_smoke import _invoke_untyped_fixture

_LOCAL = b"""model = "example-model:small"
model_provider = "example-local"
model_catalog_json = "/unavailable/catalogue.json"
default_permissions = "readonly-net"
approval_policy = "on-request"
approvals_reviewer = "auto_review"
model_reasoning_summary = "none"
hide_agent_reasoning = true
web_search = "disabled"
[features]
plugins = false
apps = false
[mcp_servers.example]
command = "/unavailable/never-execute"
enabled = false
required = false
args = []
"""

_CLOUD = b"""model = "example-model:cloud"
model_provider = "example-cloud"
[model_providers.example-cloud]
name = "Example Cloud"
base_url = "https://example.invalid/v1"
wire_api = "responses"
env_key = "EXAMPLE_API_KEY"
"""

_PROVIDER = b"""[model_providers.example-local]
name = "Controlled local transport"
base_url = "http://localhost:9999/v1"
wire_api = "responses"
"""
_CATALOGUE = json.dumps(
    {
        "models": [{"slug": "example-model:small", "base_instructions": "Controlled fixture instructions."}],
    }
).encode()


def _profile_plan(source: _CodexProfileSource | None = None) -> MatchedComparisonPlan:
    data = _plan().model_dump(mode="json")
    for lane, tag in zip(data["lanes"], ("small", "cloud"), strict=True):
        _bind_profile_fixture_lane(lane, tag, source or _SOURCE)
    return MatchedComparisonPlan.model_validate(data)


def _bind_profile_fixture_lane(lane: dict[str, Any], tag: str, local: _CodexProfileSource) -> None:
    provider = f"example-{lane['lane']}"
    model = f"{provider}/example-model:{tag}"
    selected = local if lane["lane"] == "local" else _CodexProfileSource("oss-cloud.config.toml", _CLOUD)
    _, digest = _capture_codex_profile(selected)
    for role in ("generator", "judge"):
        lane[role]["provider_id"] = provider
        lane[role]["model_id"] = model
        lane[role]["adapter_id"] = "codex-profile-offline-v1"
        lane[role]["adapter_version_or_digest"] = digest
        lane[f"{role}_parameters"]["model"] = model


_SOURCE = _CodexProfileSource("oss-local.config.toml", _LOCAL, _PROVIDER, _CATALOGUE)


@pytest.mark.parametrize("role", ["generator", "judge"])
def test_named_profiles_bind_both_lanes_without_changing_active_cases(role: Literal["generator", "judge"]) -> None:
    plan = _profile_plan()
    cloud = _CodexProfileSource("oss-cloud.config.toml", _CLOUD)
    for source in (_SOURCE, cloud):
        binding = _bind_codex_profile(plan, source, role)
        assert binding.plan_sha256 == plan.digest
        assert binding.native_model.startswith("example-model:")
        assert binding.portable_model.endswith("/" + binding.native_model)
        _check_codex_profile_binding(binding, plan, source)
        assert "/unavailable" not in repr(binding)
        assert "EXAMPLE_API_KEY" not in repr(binding)
    assert len(plan.case_bindings) == 10


@pytest.mark.parametrize("name", ["oss-cloud.config.toml", "other.toml", "/home/oss-local.config.toml", ""])
def test_wrong_lane_or_nonlogical_selection_blocks_then_recovers(name: str) -> None:
    plan = _profile_plan()
    with pytest.raises(ContractError):
        _bind_codex_profile(plan, replace(_SOURCE, name=name))
    assert _bind_codex_profile(plan, _SOURCE).plan_sha256 == plan.digest


@pytest.mark.parametrize("field", ["profile_bytes", "provider_bytes", "catalogue_bytes"])
def test_changed_inputs_require_new_binding(field: str) -> None:
    plan = _profile_plan()
    binding = _bind_codex_profile(plan, _SOURCE)
    changed = replace(_SOURCE, **{field: getattr(_SOURCE, field) + b"\n"})
    with pytest.raises(ContractError, match="model_profile_binding_changed"):
        _check_codex_profile_binding(binding, plan, changed)
    with pytest.raises(ContractError, match="model_profile_plan_mismatch"):
        _bind_codex_profile(plan, changed)
    rebound_plan = _profile_plan(changed)
    assert rebound_plan.digest != plan.digest
    rebound = _bind_codex_profile(rebound_plan, changed)
    assert rebound.inputs_sha256 != binding.inputs_sha256
    _check_codex_profile_binding(rebound, rebound_plan, changed)


def test_plan_settings_change_invalidates_binding_and_forged_plan_is_rejected() -> None:
    plan = _profile_plan()
    binding = _bind_codex_profile(plan, _SOURCE)
    data = plan.model_dump(mode="json")
    data["lanes"][0]["generator_parameters"]["temperature"] = 0.5
    changed = MatchedComparisonPlan.model_validate(data)
    with pytest.raises(ContractError, match="model_profile_binding_changed"):
        _check_codex_profile_binding(binding, changed, _SOURCE)
    assert _bind_codex_profile(changed, _SOURCE).plan_sha256 != binding.plan_sha256
    forged = plan.model_copy(update={"case_bindings": ()})
    with pytest.raises(ContractError):
        _bind_codex_profile(forged, _SOURCE)


def test_source_repr_does_not_disclose_supplied_bytes() -> None:
    assert "unavailable" not in repr(_SOURCE)
    assert "Controlled" not in repr(_SOURCE)


def test_public_profile_identity_binds_provenance_without_changing_frozen_schema() -> None:
    from skills_sdk.providers.codex_profiles import CodexProfileSource, describe_codex_profile

    source = CodexProfileSource("oss-local.config.toml", _LOCAL, _PROVIDER, _CATALOGUE)
    identity = describe_codex_profile(source, model_revision="v1")
    assert identity == _profile_plan().lanes[0].generator
    changed = describe_codex_profile(replace(source, profile_bytes=_LOCAL + b"\n"), model_revision="v1")
    assert changed.adapter_version_or_digest != identity.adapter_version_or_digest
    assert identity.schema_version == "provider-identity/v2"
    assert "unavailable" not in identity.model_dump_json()


def test_profile_capture_retains_unresolved_dependencies_without_loading_them(monkeypatch: pytest.MonkeyPatch) -> None:
    """A profile name or digest must not masquerade as effective execution proof."""
    monkeypatch.setenv("EXAMPLE_API_KEY", "synthetic-private-value")
    local = _parse_codex_profile(_LOCAL, "local")
    cloud = _parse_codex_profile(_CLOUD, "cloud")
    assert local.requires_catalogue and not local.declares_provider
    assert cloud.declares_provider and not cloud.requires_catalogue
    assert local.model == "example-model:small"
    assert local.profile_sha256 == hashlib.sha256(_LOCAL).hexdigest()
    assert "unavailable" not in repr(local)
    assert "EXAMPLE_API_KEY" not in repr(cloud)
    assert "synthetic-private-value" not in repr(cloud)


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"x" * 65_537,
        b"\xff",
        b'model = "x"\nmodel = "y"',
        b'model = 1\nmodel_provider = "example"',
        b'model = "https://example.invalid/model"\nmodel_provider = "example"',
        b'model = "example"\nmodel_provider = false',
        b'model = "example"\nmodel_provider = "example"\nunknown = true',
        _LOCAL.replace(b"plugins = false", b"plugins = true"),
        _LOCAL.replace(b"enabled = false", b"enabled = true"),
        _LOCAL.replace(b"required = false", b"required = true"),
        _LOCAL.replace(b"args = []", b"args = [1]"),
        _LOCAL.replace(b"hide_agent_reasoning = true", b"hide_agent_reasoning = 1"),
        _CLOUD.replace(b'wire_api = "responses"', b'wire_api = "unknown"'),
        _CLOUD.replace(b"EXAMPLE_API_KEY", b"not a variable"),
        _CLOUD.replace(b"https://example.invalid/v1", b"https://user:private@example.invalid/v1"),
        _CLOUD.replace(b"https://example.invalid/v1", b"https://example.invalid/v1?key=private"),
        _CLOUD.replace(b"https://example.invalid/v1", b"file:///invalid/model"),
        _CLOUD.replace(b"https://example.invalid/v1", b"https://example.invalid:/v1"),
        _CLOUD.replace(b"https://example.invalid/v1", b"https://example .invalid:443/v1"),
        _CLOUD.replace(b"https://example.invalid/v1", b"https://-example.invalid/v1"),
        _CLOUD.replace(b"https://example.invalid/v1", b"https://example..invalid/v1"),
        _CLOUD.replace(b"https://example.invalid/v1", b"https://256.1.1.1/v1"),
        _CLOUD.replace(b"https://example.invalid/v1", b"https://[::1]extra/v1"),
        _CLOUD + b'api_key = "synthetic-private-value"\n',
    ],
)
def test_invalid_profiles_block_and_corrected_input_recovers(payload: bytes) -> None:
    with pytest.raises(ContractError) as captured:
        _parse_codex_profile(payload, "local")
    assert captured.value.code == "invalid_model_profile"
    assert captured.value.details == ()
    assert "synthetic-private-value" not in str(captured.value)
    assert _parse_codex_profile(_LOCAL, "local").model == "example-model:small"


def test_changed_settings_change_profile_digest() -> None:
    original = _parse_codex_profile(_LOCAL, "local")
    changed = _parse_codex_profile(_LOCAL.replace(b'"none"', b'"concise"'), "local")
    assert original.profile_sha256 != changed.profile_sha256


@pytest.mark.parametrize("authority", ["[ABCD::1]:443", "[AbCd::1]:443"])
def test_ipv6_authority_case_accepts_after_malformed_input(authority: str) -> None:
    invalid = _CLOUD.replace(b"https://example.invalid/v1", b"https://[ABCD::1]extra/v1")
    with pytest.raises(ContractError, match="invalid_model_profile"):
        _parse_codex_profile(invalid, "cloud")
    valid = _CLOUD.replace(b"https://example.invalid/v1", f"https://{authority}/v1".encode())
    assert _parse_codex_profile(valid, "cloud").declares_provider


@pytest.mark.parametrize("key", ["approval_policy", "approvals_reviewer", "web_search", "model_reasoning_summary"])
def test_closed_option_values_reject_and_recover(key: str) -> None:
    lines = _LOCAL.decode().splitlines()
    invalid = "\n".join(f'{key} = "unsupported-value"' if line.startswith(key + " =") else line for line in lines)
    with pytest.raises(ContractError, match="invalid_model_profile"):
        _parse_codex_profile(invalid.encode(), "local")
    assert _parse_codex_profile(_LOCAL, "local").model == "example-model:small"


@pytest.mark.parametrize("port", ["not-a-port", "99999", "0", "-1"])
def test_inline_provider_ports_reject_and_recover(port: str) -> None:
    invalid = _CLOUD.replace(b"https://example.invalid/v1", f"https://example.invalid:{port}/v1".encode())
    with pytest.raises(ContractError, match="invalid_model_profile"):
        _parse_codex_profile(invalid, "cloud")
    valid = _CLOUD.replace(b"https://example.invalid/v1", b"https://example.invalid:443/v1")
    assert _parse_codex_profile(valid, "cloud").declares_provider


@pytest.mark.parametrize("lane", ["other", None, [], {}])
def test_unsupported_lane_fails_before_parsing(lane: object) -> None:
    with pytest.raises(ContractError):
        _invoke_untyped_fixture(_parse_codex_profile, _LOCAL, lane)
