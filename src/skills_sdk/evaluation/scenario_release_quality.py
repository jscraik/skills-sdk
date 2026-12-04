"""Release scenario-set selection and quality thresholds."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, cast

from skills_sdk.evaluation.scenario_case_quality import _finding, _text, _text_list
from skills_sdk.models.scenario_quality import ScenarioQualityFinding
from skills_sdk.validation.diagnostics import render_untrusted_identifiers, safe_diagnostic_identifier


@dataclass(frozen=True, slots=True)
class ScenarioQualityPolicy:
    minimum_release_cases: int = 5
    target_release_cases: int = 8
    maximum_release_cases: int = 10
    minimum_pressure_or_regression: int = 1
    minimum_negative_or_edge: int = 1

    def __post_init__(self) -> None:
        if (
            self.minimum_release_cases,
            self.target_release_cases,
            self.maximum_release_cases,
            self.minimum_pressure_or_regression,
            self.minimum_negative_or_edge,
        ) != (5, 8, 10, 1, 1):
            raise ValueError("scenario-quality/v1 uses the fixed portable 5/8/10 and 1/1 release policy")


def _release_sets(
    payload: Mapping[object, object],
    findings: list[ScenarioQualityFinding],
    *,
    active_v2: bool = False,
    selected_set_id: str | None = None,
) -> list[Mapping[object, object]]:
    items = _declared_sets(payload.get("release_scenario_sets"), findings)
    valid_sets = _valid_release_sets(items, active_v2, selected_set_id, findings)
    if not _unique_sets(valid_sets):
        findings.append(_finding("invalid_scenario_set", "release scenario set identifiers must be unique"))
        return []
    return valid_sets


def _valid_release_sets(
    items: list[object], active_v2: bool, selected_set_id: str | None, findings: list[ScenarioQualityFinding]
) -> list[Mapping[object, object]]:
    return [
        cast(Mapping[object, object], item)
        for item in items
        if _release_set_valid(item, active_v2, selected_set_id, findings)
    ]


def _declared_sets(raw_sets: object, findings: list[ScenarioQualityFinding]) -> list[object]:
    if raw_sets is None:
        return []
    if not isinstance(raw_sets, list):
        findings.append(_finding("invalid_scenario_set", "release scenario sets must be a list"))
        return []
    if not raw_sets:
        findings.append(_finding("invalid_scenario_set", "release scenario sets must not be empty"))
    return raw_sets


def _unique_sets(scenario_sets: list[Mapping[object, object]]) -> bool:
    return len(scenario_sets) == len({item["id"] for item in scenario_sets})


def _release_set_valid(
    item: object, active_v2: bool, selected_set_id: str | None, findings: list[ScenarioQualityFinding]
) -> bool:
    issue = _release_set_issue(item, active_v2, selected_set_id)
    if issue is not None:
        findings.append(_finding("invalid_scenario_set", issue))
    return issue is None


def _release_set_issue(item: object, active_v2: bool, selected_set_id: str | None) -> str | None:
    if not isinstance(item, Mapping) or not _text(item.get("id")):
        return "release scenario set identifiers must be non-empty text"
    identifier = cast(str, item["id"])
    budget_issue = _budget_issue(item, active_v2, identifier == selected_set_id)
    if budget_issue is not None:
        return budget_issue
    if not _has_release_cases(item):
        return "release scenario set groups or cases must contain text IDs"
    return _set_identifier_issue(identifier)


def _set_identifier_issue(identifier: str) -> str | None:
    if identifier != identifier.strip():
        return "release scenario set identifiers must not have surrounding whitespace"
    if safe_diagnostic_identifier(identifier) is None:
        return "release scenario set identifiers must be bounded public text without display controls"
    return None


def _has_release_cases(item: Mapping[object, object]) -> bool:
    return _has_case_groups(item) or _text_list(item.get("cases"))


def _has_case_groups(item: Mapping[object, object]) -> bool:
    groups = item.get("groups")
    return isinstance(groups, Mapping) and bool(groups) and all(map(_text_list, groups.values()))


def _budget_issue(item: Mapping[object, object], active_v2: bool, selected: bool) -> str | None:
    declared = (item.get("minimum_scenarios"), item.get("target_scenarios"), item.get("maximum_scenarios"))
    allowed, expected = _allowed_budgets(active_v2, selected)
    if _valid_budget(declared, allowed):
        return None
    return "release scenario set budget must declare integer minimum/target/maximum values of " + expected


def _allowed_budgets(active_v2: bool, selected: bool) -> tuple[set[tuple[int, int, int]], str]:
    if not selected:
        return {(5, 8, 10), (10, 10, 10)}, "5/8/10 or 10/10/10"
    if active_v2:
        return {(10, 10, 10)}, "10/10/10"
    return {(5, 8, 10)}, "5/8/10"


def _valid_budget(declared: tuple[object, ...], allowed: set[tuple[int, int, int]]) -> bool:
    if not all(map(_integer_budget_value, declared)):
        return False
    return cast(tuple[int, int, int], declared) in allowed


def _integer_budget_value(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _release_set_case_ids(release_set: Mapping[object, object]) -> list[str]:
    groups = release_set.get("groups")
    if isinstance(groups, Mapping):
        return [cast(str, value) for values in groups.values() for value in cast(list[object], values)]
    return [cast(str, value) for value in cast(list[object], release_set["cases"])]


def _select_release_cases(
    cases: list[object],
    release_sets: list[Mapping[object, object]],
    scenario_set_id: str | None,
    findings: list[ScenarioQualityFinding],
) -> list[object]:
    if scenario_set_id is None:
        return cases
    selected_ids = _matching_set_ids(release_sets, scenario_set_id)
    if not selected_ids:
        findings.append(_finding("invalid_scenario_set", "selected release scenario set is missing or empty"))
        return []
    return _resolve_case_ids(cases, selected_ids, findings)


def _matching_set_ids(release_sets: list[Mapping[object, object]], identifier: str) -> list[str]:
    matching = [item for item in release_sets if item.get("id") == identifier]
    return _release_set_case_ids(matching[0]) if len(matching) == 1 else []


def _resolve_case_ids(
    cases: list[object], selected_ids: list[str], findings: list[ScenarioQualityFinding]
) -> list[object]:
    by_id = _cases_by_id(cases)
    _check_unknown_ids(by_id, selected_ids, findings)
    return [by_id[item] for item in selected_ids if item in by_id]


def _check_unknown_ids(
    by_id: dict[object, object], selected_ids: list[str], findings: list[ScenarioQualityFinding]
) -> None:
    unknown = [item for item in selected_ids if item not in by_id]
    if unknown:
        rendered = render_untrusted_identifiers(unknown)
        findings.append(_finding("unknown_scenario_id", f"release scenario set contains unknown ids: {rendered}"))


def _cases_by_id(cases: list[object]) -> dict[object, object]:
    return {case["id"]: case for case in cases if isinstance(case, Mapping) and _text(case.get("id"))}


def _release_scope_counts(
    cases: list[object],
    findings: list[ScenarioQualityFinding],
    policy: ScenarioQualityPolicy,
    version: Literal["v1", "v2"],
    scope: Literal["all", "release"],
) -> tuple[int, int]:
    if scope == "all":
        return 0, 0
    pressure, negative = _release_category_counts(cases)
    findings.extend(_release_eligibility_findings(cases))
    findings.extend(_count_findings(len(cases), policy, version))
    findings.extend(_category_findings(pressure, negative, policy))
    return pressure, negative


def _release_category_counts(cases: list[object]) -> tuple[int, int]:
    categories = [str(case.get("category")) for case in cases if isinstance(case, Mapping)]
    pressure = sum(value in {"pressure", "regression"} for value in categories)
    negative = sum(value in {"negative", "edge"} for value in categories)
    return pressure, negative


def _release_eligibility_findings(cases: list[object]) -> list[ScenarioQualityFinding]:
    return [
        _finding(
            "release_case_not_eligible",
            "release scenario set cases must include release in eval_modes",
            safe_diagnostic_identifier(str(case.get("id") or "")),
        )
        for case in cases
        if isinstance(case, Mapping) and not _release_eligible(case.get("eval_modes"))
    ]


def _release_eligible(modes: object) -> bool:
    return isinstance(modes, list) and all(isinstance(mode, str) for mode in modes) and "release" in modes


def _count_findings(
    count: int, policy: ScenarioQualityPolicy, version: Literal["v1", "v2"]
) -> list[ScenarioQualityFinding]:
    findings = []
    if count < policy.minimum_release_cases:
        minimum = policy.minimum_release_cases
        findings.append(_finding("release_case_floor", f"release scenario set requires at least {minimum} cases"))
    if count > policy.maximum_release_cases:
        maximum = policy.maximum_release_cases
        findings.append(_finding("release_case_ceiling", f"release scenario set permits at most {maximum} cases"))
    if version == "v2" and count != 10:
        findings.append(_finding("active_case_count", "active scenario set requires exactly ten cases"))
    return findings


def _category_findings(pressure: int, negative: int, policy: ScenarioQualityPolicy) -> list[ScenarioQualityFinding]:
    findings = []
    if pressure < policy.minimum_pressure_or_regression:
        findings.append(
            _finding("release_pressure_floor", "release scenario set requires pressure or regression coverage")
        )
    if negative < policy.minimum_negative_or_edge:
        findings.append(_finding("release_negative_floor", "release scenario set requires negative or edge coverage"))
    return findings
