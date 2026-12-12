"""Portable, non-executing evaluation services."""

from importlib import import_module
from typing import TYPE_CHECKING

from skills_sdk.evaluation.deterministic import evaluate_scenario_set
from skills_sdk.evaluation.deterministic_v2 import evaluate_scenario_set_v2

if TYPE_CHECKING:
    from skills_sdk.evaluation.content_review import (
        ContentReviewDocument,
        ContentReviewInput,
        OfflineContentReviewAdapter,
        execute_content_review,
    )
    from skills_sdk.evaluation.coverage import assess_scenario_coverage
    from skills_sdk.evaluation.live_selected_case import (
        SelectedCaseJudgeAdapter,
        SelectedCaseJudgeInput,
        execute_selected_case_with_judge,
    )
    from skills_sdk.evaluation.matched_admission import (
        MatchedCaseExecution,
        MatchedCompleteProviderAdapter,
        MatchedProviderAdapter,
        MatchedStreamingProviderAdapter,
        MatchedTrialAdapters,
        MatchedVariantExecution,
    )
    from skills_sdk.evaluation.matched_calibration import (
        DimensionalJudgeAdapter,
        DimensionalJudgeInput,
        execute_matched_calibration,
    )
    from skills_sdk.evaluation.matched_comparison import assess_matched_pair
    from skills_sdk.evaluation.matched_execution import execute_matched_lane
    from skills_sdk.evaluation.matched_feedback import (
        execute_matched_cloud_regression,
        execute_matched_regression,
    )
    from skills_sdk.evaluation.matched_handoff import (
        execute_matched_cloud,
        prepare_matched_cloud_handoff,
    )
    from skills_sdk.evaluation.matched_plugin_context import (
        PluginDeliveryProbe,
        PluginExecutionContext,
        prepare_matched_plugin_context,
        prepare_plugin_delivery_probe,
    )
    from skills_sdk.evaluation.native_matched import (
        assess_native_matched_pair,
        execute_native_matched_calibration,
    )
    from skills_sdk.evaluation.observed_calibration import (
        CalibrationProbeExecution,
        CalibrationTrialAdapters,
        execute_native_calibration,
        execute_scorer_calibration,
    )
    from skills_sdk.evaluation.plugin_quality import check_plugin_quality
    from skills_sdk.evaluation.plugin_safety import (
        assess_plugin_pre_execution_safety,
        screen_plugin_security,
    )
    from skills_sdk.evaluation.pre_execution_safety import (
        SelectedCaseExecutionInput,
        assess_pre_execution_safety,
    )
    from skills_sdk.evaluation.quality import (
        ScenarioQualityPolicy,
        assess_scenario_quality,
    )
    from skills_sdk.evaluation.quality_workflow import check_local_quality
    from skills_sdk.evaluation.scorer_calibration import assess_scorer_calibration
    from skills_sdk.evaluation.scorer_quality import assess_scorer_quality
    from skills_sdk.evaluation.selected_case import (
        SelectedCaseDefinition,
        SuppliedTextProviderAdapter,
        execute_selected_case,
        load_selected_case,
    )
    from skills_sdk.evaluation.skill_context import prepare_selected_case_context


__all__ = [
    "CalibrationProbeExecution",
    "CalibrationTrialAdapters",
    "ContentReviewDocument",
    "ContentReviewInput",
    "DimensionalJudgeAdapter",
    "DimensionalJudgeInput",
    "MatchedCaseExecution",
    "MatchedCompleteProviderAdapter",
    "MatchedProviderAdapter",
    "MatchedStreamingProviderAdapter",
    "MatchedTrialAdapters",
    "MatchedVariantExecution",
    "OfflineContentReviewAdapter",
    "PluginDeliveryProbe",
    "PluginExecutionContext",
    "ScenarioQualityPolicy",
    "SelectedCaseDefinition",
    "SelectedCaseExecutionInput",
    "SelectedCaseJudgeAdapter",
    "SelectedCaseJudgeInput",
    "SuppliedTextProviderAdapter",
    "assess_matched_pair",
    "assess_native_matched_pair",
    "assess_plugin_pre_execution_safety",
    "assess_pre_execution_safety",
    "assess_scenario_coverage",
    "assess_scenario_quality",
    "assess_scorer_calibration",
    "assess_scorer_quality",
    "check_local_quality",
    "check_plugin_quality",
    "evaluate_scenario_set",
    "evaluate_scenario_set_v2",
    "execute_content_review",
    "execute_matched_calibration",
    "execute_matched_cloud",
    "execute_matched_cloud_regression",
    "execute_matched_lane",
    "execute_matched_regression",
    "execute_native_calibration",
    "execute_native_matched_calibration",
    "execute_scorer_calibration",
    "execute_selected_case",
    "execute_selected_case_with_judge",
    "load_selected_case",
    "prepare_matched_cloud_handoff",
    "prepare_matched_plugin_context",
    "prepare_plugin_delivery_probe",
    "prepare_selected_case_context",
    "screen_plugin_security",
]

_LAZY_EXPORTS = {
    "CalibrationProbeExecution": "observed_calibration",
    "CalibrationTrialAdapters": "observed_calibration",
    "ContentReviewDocument": "content_review",
    "ContentReviewInput": "content_review",
    "DimensionalJudgeAdapter": "matched_calibration",
    "DimensionalJudgeInput": "matched_calibration",
    "MatchedCaseExecution": "matched_admission",
    "MatchedCompleteProviderAdapter": "matched_admission",
    "MatchedProviderAdapter": "matched_admission",
    "MatchedStreamingProviderAdapter": "matched_admission",
    "MatchedTrialAdapters": "matched_admission",
    "MatchedVariantExecution": "matched_admission",
    "OfflineContentReviewAdapter": "content_review",
    "PluginDeliveryProbe": "matched_plugin_context",
    "PluginExecutionContext": "matched_plugin_context",
    "ScenarioQualityPolicy": "quality",
    "SelectedCaseDefinition": "selected_case",
    "SelectedCaseExecutionInput": "pre_execution_safety",
    "SelectedCaseJudgeAdapter": "live_selected_case",
    "SelectedCaseJudgeInput": "live_selected_case",
    "SuppliedTextProviderAdapter": "selected_case",
    "assess_matched_pair": "matched_comparison",
    "assess_native_matched_pair": "native_matched",
    "assess_plugin_pre_execution_safety": "plugin_safety",
    "assess_pre_execution_safety": "pre_execution_safety",
    "assess_scenario_coverage": "coverage",
    "assess_scenario_quality": "quality",
    "assess_scorer_calibration": "scorer_calibration",
    "assess_scorer_quality": "scorer_quality",
    "check_local_quality": "quality_workflow",
    "check_plugin_quality": "plugin_quality",
    "execute_content_review": "content_review",
    "execute_matched_calibration": "matched_calibration",
    "execute_matched_cloud": "matched_handoff",
    "execute_matched_cloud_regression": "matched_feedback",
    "execute_matched_lane": "matched_execution",
    "execute_matched_regression": "matched_feedback",
    "execute_native_calibration": "observed_calibration",
    "execute_native_matched_calibration": "native_matched",
    "execute_scorer_calibration": "observed_calibration",
    "execute_selected_case": "selected_case",
    "execute_selected_case_with_judge": "live_selected_case",
    "load_selected_case": "selected_case",
    "prepare_matched_cloud_handoff": "matched_handoff",
    "prepare_matched_plugin_context": "matched_plugin_context",
    "prepare_plugin_delivery_probe": "matched_plugin_context",
    "prepare_selected_case_context": "skill_context",
    "screen_plugin_security": "plugin_safety",
}


def __getattr__(name: str) -> object:
    """Load optional evaluation services only when requested."""
    module = _LAZY_EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(f".{module}", __name__), name)
