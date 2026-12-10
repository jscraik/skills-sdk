"""Assessment admission, budget accounting and CLI ingress for plugin quality."""

from __future__ import annotations

import asyncio
import json
from argparse import Namespace
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from test_plugin_quality import _passed, _plugin, _PluginFixture

from skills_sdk.cli import plugin as plugin_cli
from skills_sdk.cli import plugin_quality as route
from skills_sdk.cli.main import main
from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import check_plugin_quality
from skills_sdk.evaluation import plugin_quality as service_module
from skills_sdk.models import plugin_quality as model
from skills_sdk.models.content_review import ContentReviewResult
from skills_sdk.models.plugin_quality import (
    PluginQualityResult,
    bounded_json_size,
)
from tests.installed_observed_calibration_smoke import _fixture_instance, _fixture_present, _invoke_untyped_fixture


def test_cli_accepts_blocks_and_recovers_with_json_evidence(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Exercise duplicate-member rejection through the real CLI route."""
    fixture = _PluginFixture.create(tmp_path)
    request, assessments, presentation = _write_cli_inputs(tmp_path, fixture)
    command = _quality_command(fixture.root, request, assessments)
    assert main(command) == 2
    assert json.loads(capsys.readouterr().out)["blocker"]["code"] == "plugin_quality_presentation_missing"
    complete = [*command, "--presentation-request", str(presentation)]
    assert main(complete) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "local_checks_passed"
    request.write_text('{"candidate": {}, "candidate": {}}')
    assert main(complete) == 2
    assert json.loads(capsys.readouterr().out)["blocker"]["code"] == "plugin_quality_input_invalid"


def _quality_command(root: Path, request: Path, assessments: Path) -> list[str]:
    return ["check-plugin-quality", str(root), "--request", str(request), "--assessments", str(assessments), "--json"]


def _write_cli_inputs(root: Path, fixture: _PluginFixture) -> tuple[Path, Path, Path]:
    request, assessments, presentation = (root / f"{name}.json" for name in ("request", "assessments", "presentation"))
    request.write_text(json.dumps(fixture.request))
    assessments.write_text(json.dumps(fixture.assessments))
    presentation.write_text(json.dumps(fixture.presentation))
    return request, assessments, presentation


def test_assessments_for_unrequested_children_are_rejected(tmp_path: Path) -> None:
    """Supplied reviews cannot name a child that the request did not select."""
    root, request, assessments, presentation = _plugin(tmp_path)
    foreign = {**assessments, "skills/unrequested": next(iter(assessments.values()))}
    result = asyncio.run(check_plugin_quality(root, request, assessments=foreign, presentation_request=presentation))
    assert result.blocker is not None
    assert result.blocker.code == "plugin_quality_assessments_invalid"
    assert result.children == ()
    recovered = asyncio.run(
        check_plugin_quality(root, request, assessments=assessments, presentation_request=presentation)
    )
    assert recovered.status == "local_checks_passed"


def test_aggregate_assessment_budget_blocks_before_children_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A small patched budget proves the bound without allocating bulk evidence."""
    fixture = _PluginFixture.create(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(service_module, "PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES", 64)
        _assert_invalid_assessments(fixture.check())
    assert fixture.check().status == "local_checks_passed"


def test_aggregate_assessment_budget_counts_the_enclosing_mapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = _PluginFixture.create(tmp_path)
    fixture.assessments = _normalize_assessments(fixture.assessments)
    ((key, value),) = fixture.assessments.items()
    value_size = bounded_json_size(value, 10**9)
    full_size = _compact_json_size(fixture.assessments)
    assert full_size > value_size
    for budget in (value_size, full_size - 1):
        monkeypatch.setattr(service_module, "PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES", budget)
        _assert_invalid_assessments(fixture.check())
    monkeypatch.setattr(service_module, "PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES", full_size)
    assert fixture.check().status == "local_checks_passed"
    assert key in fixture.assessments


def _assert_invalid_assessments(result: PluginQualityResult) -> None:
    assert result.blocker is not None
    assert result.blocker.code == "plugin_quality_assessments_invalid"
    assert result.children == ()


def _compact_json_size(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))


def _normalize_assessments(assessments: dict[str, object]) -> dict[str, object]:
    from skills_sdk.models.content_review import ContentReviewAssessment

    return {
        key: ContentReviewAssessment.model_validate(value).model_dump(mode="json") for key, value in assessments.items()
    }


def test_cyclic_and_non_dict_assessments_are_rejected(tmp_path: Path) -> None:
    """Concrete dict is the documented boundary; cycles and read-only mappings block."""
    from types import MappingProxyType

    root, request, assessments, presentation = _plugin(tmp_path)
    key = next(iter(assessments))
    cycle: dict[str, object] = {}
    cycle["self"] = cycle
    for bad in (MappingProxyType(assessments), {key: cycle}):
        result = asyncio.run(
            _invoke_untyped_fixture(
                check_plugin_quality, root, request, assessments=bad, presentation_request=presentation
            )
        )
        assert _fixture_present(result.blocker).code == "plugin_quality_assessments_invalid"


@pytest.mark.parametrize("value", [{"text": '\u0000\n"\\é' * 1000}, [12345678901234567890, -1.25e100, True, None], {}])
def test_assessment_budget_counts_actual_json_bytes(value: object) -> None:
    """Escapes and large numbers cannot undercount the aggregate admission boundary."""
    size = _compact_json_size(value)
    assert bounded_json_size(value, size) == size
    with pytest.raises(ValueError):
        bounded_json_size(value, size - 1)


def test_cli_reads_assessment_bundle_with_contract_budget(tmp_path: Path) -> None:
    """Only the assessment bundle receives the larger no-follow read limit."""
    limits: dict[str, object] = {}

    def read(path: Path, **kwargs: object) -> bytes:
        limits[path.name] = kwargs.get("max_bytes")
        return b"{}"

    route.run(_cli_assessment_arguments(tmp_path), read, dict)
    assert limits == {
        "request.json": None,
        "assessments.json": model.PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES,
        "presentation.json": None,
    }


def _cli_assessment_arguments(root: Path) -> Namespace:
    return Namespace(
        plugin_root=root,
        request=Path("request.json"),
        assessments=Path("assessments.json"),
        presentation_request=Path("presentation.json"),
        json_output=True,
    )


def test_retained_assessment_aggregate_is_reapplied_to_supplied_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, passed = _passed(tmp_path)
    size = bounded_json_size(_retained_assessments(passed), 10**9)
    raw = passed.model_dump(mode="json")
    partial = {**raw, "status": "blocked", "final_capture": None, "presentation": None}
    partial["blocker"] = {"code": "plugin_quality_presentation_missing", "message": "missing"}
    monkeypatch.setattr(model, "PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES", size - 1)
    _assert_over_budget_results_rejected(passed, raw, partial)
    monkeypatch.setattr(model, "PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES", size)
    assert PluginQualityResult.model_validate(raw) == passed
    blocker = _fixture_present(PluginQualityResult.model_validate(partial).blocker)
    assert blocker.code == "plugin_quality_presentation_missing"
    SchemaRegistry().validate("plugin-quality.v1", raw)


def _retained_assessments(passed: PluginQualityResult) -> dict[str, Any]:
    return {
        child.path: _fixture_present(_fixture_instance(stage.receipt, ContentReviewResult).assessment).model_dump(
            mode="json"
        )
        for child, result in zip(_fixture_present(passed.request).children, passed.children, strict=True)
        for stage in result.stages
        if stage.name == "content-review"
    }


def _assert_over_budget_results_rejected(
    passed: PluginQualityResult, raw: dict[str, Any], partial: dict[str, Any]
) -> None:
    for forged in (raw, partial, passed.model_copy(update={"status": "local_checks_passed"})):
        with pytest.raises(ValidationError, match="aggregate"):
            PluginQualityResult.model_validate(forged)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("plugin-quality.v1", raw)


def test_normalized_assessment_budget_stops_before_child_checks_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Raw defaults can make retained evidence larger than the input."""
    fixture = _PluginFixture.create(tmp_path)
    raw_size = bounded_json_size(fixture.assessments, 10**9)
    normalized = _normalize_assessments(fixture.assessments)
    size = bounded_json_size(normalized, 10**9)
    assert size > raw_size
    _set_assessment_budget(monkeypatch, raw_size)
    for presentation in (False, True):
        _assert_invalid_assessments(fixture.check(presentation=presentation))
    _set_assessment_budget(monkeypatch, size)
    assert fixture.check().status == "local_checks_passed"


def _set_assessment_budget(monkeypatch: pytest.MonkeyPatch, size: int) -> None:
    for module in (service_module, model):
        monkeypatch.setattr(module, "PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES", size)


@pytest.mark.parametrize(
    "payload", [b"[[[[[]]]]]", b"[1,2,3,4,5,6]", b'"x', b"[1]]", b"\xff", b'{"a":[[[[]]]]}', b'{"a":[1,2,3,4]}']
)
def test_cli_structural_scan_rejects_before_materialization(
    tmp_path: Path, payload: bytes, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Lowered limits and malformed JSON block before json.loads or the service runs."""
    monkeypatch.setattr(plugin_cli, "_MAX_JSON_DEPTH", 4)
    monkeypatch.setattr(plugin_cli, "_MAX_JSON_NODES", 5)
    reached: list[str] = []
    real_loads = json.loads
    monkeypatch.setattr(route.json, "loads", lambda *a, **k: reached.append("loads"))
    monkeypatch.setattr(service_module, "check_plugin_quality", lambda *a, **k: reached.append("service"))
    arguments = {"plugin_root": tmp_path, "request": Path("r"), "assessments": None, "presentation_request": None}
    route.run(Namespace(**arguments, json_output=True), lambda path, **kw: payload, dict)
    assert reached == []
    assert real_loads(capsys.readouterr().out)["blocker"]["code"] == "plugin_quality_input_invalid"


def test_cli_structural_scan_admits_valid_neighbours() -> None:
    """Large strings and escaped delimiters stay accepted."""
    route._scan_json_structure(json.dumps({"a": "x" * 2_000_000, "s": 'q } ] "', "b": [1, None, {"c": 1.5}]}))
