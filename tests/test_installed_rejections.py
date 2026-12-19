"""The installed harness must fail if either validator starts accepting bad data."""

import installed_content_review_contracts as content
import installed_native_matched_smoke as native
import installed_scenario_coverage_smoke as coverage
import pytest

from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models import ContentReviewResult
from skills_sdk.models.coverage import ScenarioCoveragePlan


@pytest.mark.parametrize("accept_at", ["model", "registry"])
def test_content_requires_both_rejections(monkeypatch: pytest.MonkeyPatch, accept_at: str) -> None:
    if accept_at == "model":
        monkeypatch.setattr(ContentReviewResult, "model_validate", lambda data: None)
    else:
        monkeypatch.setattr(SchemaRegistry, "validate", lambda self, schema, data: None)
    suffix = " by registry" if accept_at == "registry" else ""
    with pytest.raises(AssertionError, match=f"^malformed content-review proof accepted{suffix}$"):
        content._assert_contract_rejects(ContentReviewResult, "content-review-result.v1", {})


@pytest.mark.parametrize("accept_at", ["model", "registry"])
def test_coverage_requires_both_rejections(monkeypatch: pytest.MonkeyPatch, accept_at: str) -> None:
    if accept_at == "model":
        monkeypatch.setattr(ScenarioCoveragePlan, "model_validate", lambda data: None)
    else:
        monkeypatch.setattr(SchemaRegistry, "validate", lambda self, schema, data: None)
    with pytest.raises(AssertionError, match=f"duplicate claims passed installed {accept_at} validation"):
        coverage._reject_duplicate_claims(SchemaRegistry(), {})


def test_native_plan_requires_registry_rejection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(SchemaRegistry, "validate", lambda self, schema, data: None)
    with pytest.raises(AssertionError, match="accepted a non-public MCP identity"):
        native._require_plan_schema_rejection({})
