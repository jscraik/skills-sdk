"""Actual dimensional callbacks, recomputation, tamper rejection and recovery."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import fields, replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from installed_observed_calibration_smoke import _fixture_instance
from observed_calibration_fixtures import NumericJudge
from pydantic import ValidationError
from test_live_selected_case import _Provider
from test_matched_comparison import _plan
from test_observed_calibration import _batch
from test_selected_case_evaluation import _evidence

from skills_sdk.evaluation import SelectedCaseDefinition
from skills_sdk.evaluation.matched_calibration import DimensionalJudgeInput, execute_matched_calibration
from skills_sdk.evaluation.observed_calibration import CalibrationProbeExecution, CalibrationTrialAdapters
from skills_sdk.models.matched_calibration import MatchedCalibrationReceipt
from skills_sdk.models.matched_comparison import (
    MatchedDimensionJudgment,
    MatchedRubricDimension,
    MatchedVariantJudgment,
)
from skills_sdk.models.native_judge import CodexNativeJudgeParameters
from skills_sdk.models.observed_calibration import ObservedCalibrationPlan, ObservedCalibrationReceipt
from skills_sdk.models.provider import ProviderIdentityV2
from skills_sdk.models.provider_execution import ProviderExecutionRequest
from skills_sdk.models.scorer_quality import ScorerJudgeParameters


class DimensionJudge[P: ScorerJudgeParameters | CodexNativeJudgeParameters]:
    identity: ProviderIdentityV2
    definition: SelectedCaseDefinition
    request: ProviderExecutionRequest

    def __init__(
        self, numeric: NumericJudge | DimensionJudge | SimpleNamespace, score: float, events: list[str], parameters: P
    ) -> None:
        self.identity, self.parameters = numeric.identity, parameters
        self.definition, self.request = numeric.definition, numeric.request
        self.score, self.events = score, events

    async def judge(self, inputs: object) -> MatchedVariantJudgment:
        assert isinstance(inputs, DimensionalJudgeInput)
        self.events.append("dimensional_judge")
        assert "expected_label" not in {field.name for field in fields(inputs)}
        assert "expected_label" not in str(inputs.selected.request.model_dump(mode="json"))
        evidence = _evidence(self.definition, self.request, inputs.selected.output_text)
        return MatchedVariantJudgment(
            evidence=evidence,
            confidence="medium",
            dimensions=tuple(
                MatchedDimensionJudgment.model_validate(self._dimension(item)) for item in inputs.rubric.dimensions
            ),
        )

    def _dimension(self, item: MatchedRubricDimension) -> dict[str, object]:
        return {
            "dimension_id": item.dimension_id,
            "score": self.score,
            "rationale": "Retained evidence supports this judgment.",
            "evidence_refs": ["evidence/assertion-review.json"],
        }

    async def cleanup(self) -> None:
        self.events.append("dimensional_cleanup")


def _dimensions(
    root: Path, count: int = 6, trials: int = 1, provider_identity: ProviderIdentityV2 | None = None
) -> tuple[ObservedCalibrationPlan, tuple[CalibrationProbeExecution, ...], list[str]]:
    """Build dimensional probes with alternating labels and fresh adapters per trial."""
    plan, batch, events = _batch(root, provider_identity)
    texts = [f"observed held-out output {index}" for index in range(count)]
    plan = _dimensional_plan(plan, texts, trials)
    frames = tuple(_dimension_frame(batch[0], plan, events, index, text) for index, text in enumerate(texts))
    return plan, frames, events


def _dimensional_plan(plan: ObservedCalibrationPlan, texts: list[str], trials: int) -> ObservedCalibrationPlan:
    raw = plan.model_dump(mode="json")
    ids = [f"held-out-{index}" for index in range(len(texts))]
    raw["parameters"]["trial_count"] = trials
    raw["scorer"]["calibration_probe_ids"] = ids
    raw["probes"] = [
        {
            "probe_id": identifier,
            "output_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "expected_label": "pass" if index % 2 == 0 else "fail",
        }
        for index, (identifier, text) in enumerate(zip(ids, texts, strict=True))
    ]
    return ObservedCalibrationPlan.model_validate(raw)


def _dimension_frame(
    frame: CalibrationProbeExecution, plan: ObservedCalibrationPlan, events: list[str], index: int, text: str
) -> CalibrationProbeExecution:
    score = 4.5 if index % 2 == 0 else 0.5
    judge = DimensionJudge(_fixture_instance(frame.judge, NumericJudge), score, events, plan.parameters)
    trials = tuple(
        CalibrationTrialAdapters(
            _Provider(frame.request, events, text), DimensionJudge(judge, score, events, judge.parameters)
        )
        for _ in range(plan.parameters.trial_count - 1)
    )
    return replace(frame, provider=_Provider(frame.request, events, text), judge=judge, trial_adapters=trials)


def test_six_dimensional_callbacks_retain_recomputable_scores(tmp_path: Path) -> None:
    plan, batch, events = _dimensions(tmp_path)
    result = asyncio.run(execute_matched_calibration(plan, _plan().rubric, batch))
    assert result.status == "pass" and len(result.judgments) == 6
    assert events.count("dimensional_judge") == 6
    assert [item.score for item in _fixture_instance(result.calibration, ObservedCalibrationReceipt).results] == [
        0.9,
        0.1,
    ] * 3
    assert not result.promotion_authorized and not result.external_authenticity_verified
    assert MatchedCalibrationReceipt.model_validate_json(result.model_dump_json()) == result


def _malformed_cleanup(cleanup: Callable[[], Awaitable[None]], result: object) -> Callable[[], Awaitable[object]]:
    async def malformed() -> object:
        await cleanup()
        return result

    return malformed


@pytest.mark.parametrize("invalid_result", [False, {"cleanup": "invalid"}])
def test_dimensional_cleanup_return_is_not_discarded_then_recovers(
    tmp_path: Path, invalid_result: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan, batch, events = _dimensions(tmp_path)
    judge = batch[0].judge
    with monkeypatch.context() as patch:
        patch.setattr(judge, "cleanup", _malformed_cleanup(judge.cleanup, invalid_result))
        blocked = asyncio.run(execute_matched_calibration(plan, _plan().rubric, batch))
    assert blocked.status == "blocked" and not blocked.judgments
    assert events.count("provider") == events.count("dimensional_judge") == 1
    assert events.count("dimensional_cleanup") == 1
    events.clear()
    assert asyncio.run(execute_matched_calibration(plan, _plan().rubric, batch)).status == "pass"


def test_maximum_declared_batch_retains_all_dimensions(tmp_path: Path) -> None:
    plan, batch, events = _dimensions(tmp_path, count=64, trials=2)
    raw = _plan().rubric.model_dump(mode="json")
    raw["dimensions"] = [
        {"dimension_id": f"dimension-{index}", "criterion": "Assess the retained evidence.", "weight": 0.0625}
        for index in range(16)
    ]
    result = asyncio.run(execute_matched_calibration(plan, raw, batch))
    assert result.status == "pass" and len(result.judgments) == 128
    assert all(len(item.dimensions) == 16 for item in result.judgments)
    assert events.count("dimensional_judge") == 128
    assert MatchedCalibrationReceipt.model_validate_json(result.model_dump_json()) == result


def test_larger_receipt_still_rejects_cycles_oversize_and_copied_extras(tmp_path: Path) -> None:
    plan, batch, _ = _dimensions(tmp_path)
    result = asyncio.run(execute_matched_calibration(plan, _plan().rubric, batch))
    cycle: list[object] = []
    cycle.append(cycle)
    for malformed in (cycle, list(range(65537))):
        with pytest.raises(ValidationError, match=r"nesting or work boundary|work boundary|cycle"):
            MatchedCalibrationReceipt.model_validate(result.model_copy(update={"judgments": malformed}))
    _assert_dimension_extras_rejected(result)
    assert MatchedCalibrationReceipt.model_validate(result).status == "pass"


def _assert_dimension_extras_rejected(result: MatchedCalibrationReceipt) -> None:
    row = result.judgments[0]
    first = row.dimensions[0].model_copy(update={"unknown": "discarded"})
    forged = row.model_copy(update={"dimensions": (first, *row.dimensions[1:])})
    with pytest.raises(ValidationError, match="unknown fields"):
        MatchedCalibrationReceipt.model_validate(
            result.model_copy(update={"judgments": (forged, *result.judgments[1:])})
        )


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("judgments", 0, "dimensions", 0, "score"), 1.0),
        (("judgments", 0, "dimensions", 0, "rationale"), "Altered rationale."),
        (("rubric", "dimensions", 0, "dimension_id"), "changed-dimension"),
        (("rubric", "dimensions", 0, "criterion"), "Different scoring criterion."),
        (("promotion_authorized",), True),
        (("judgments", -1), None),
    ],
    ids=["score", "reason", "rubric", "criterion", "promotion", "missing"],
)
def test_retained_calibration_tampering_rejects(path: tuple, value: object, tmp_path: Path) -> None:
    plan, batch, _ = _dimensions(tmp_path)
    result = asyncio.run(execute_matched_calibration(plan, _plan().rubric, batch))
    raw = result.model_dump(mode="json")
    _alter_calibration(raw, path, value)
    with pytest.raises(ValidationError):
        MatchedCalibrationReceipt.model_validate(raw)
    assert MatchedCalibrationReceipt.model_validate(result).status == "pass"


def _alter_calibration(raw: dict, path: tuple, value: object) -> None:
    target = raw
    for part in path[:-1]:
        target = target[part]
    if value is None:
        del target[path[-1]]
    else:
        target[path[-1]] = value


def test_incomplete_batch_has_zero_callbacks_then_recovers(tmp_path: Path) -> None:
    plan, batch, events = _dimensions(tmp_path)
    result = asyncio.run(execute_matched_calibration(plan, _plan().rubric, batch[:1]))
    assert result.status == "blocked" and not result.judgments and not events
    assert asyncio.run(execute_matched_calibration(plan, _plan().rubric, batch)).status == "pass"


def test_false_positive_is_observed_then_rejected_and_recovers(tmp_path: Path) -> None:
    plan, batch, events = _dimensions(tmp_path)
    judge = batch[1].judge
    assert isinstance(judge, DimensionJudge)
    judge.score = 4.5
    result = asyncio.run(execute_matched_calibration(plan, _plan().rubric, batch))
    assert result.blocker is not None
    assert result.status == "blocked" and result.blocker.code == "calibration_policy_failed"
    assert events.count("dimensional_judge") == 6 and len(result.judgments) == 6
    judge.score = 0.5
    assert asyncio.run(execute_matched_calibration(plan, _plan().rubric, batch)).status == "pass"
