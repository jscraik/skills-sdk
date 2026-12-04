"""Compatibility imports for candidate-bound scenario coverage contracts."""

from skills_sdk.models.scenario_quality import (
    ClaimCoverage,
    CoverageClaim,
    CoverageGap,
    ScenarioCoveragePlan,
    ScenarioCoverageResult,
)
from skills_sdk.models.scenario_quality import (
    CoverageId as CoverageId,
)
from skills_sdk.models.scenario_quality import (
    ExactCaseId as ExactCaseId,
)

__all__ = ["ClaimCoverage", "CoverageClaim", "CoverageGap", "ScenarioCoveragePlan", "ScenarioCoverageResult"]
