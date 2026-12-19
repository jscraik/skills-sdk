"""Reject caller-controlled coercion before matched assessment or execution."""

from __future__ import annotations

import json
from _collections_abc import dict_values
from collections import UserList
from collections.abc import Iterator

import pytest
from pydantic import BaseModel, ValidationError, model_serializer
from test_matched_comparison import _judgment, _plan

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation.matched_comparison import assess_matched_pair
from skills_sdk.models.matched_comparison import (
    MatchedComparisonPlan,
    MatchedDimensionJudgment,
    MatchedLaneSpec,
    MatchedPairAssessment,
    MatchedVariantJudgment,
)
from skills_sdk.models.provider import ProviderIdentityV2


def _bytes_evidence(container: str) -> object:
    return {
        "list": [b"evidence/judgment.json"],
        "set": {b"evidence/judgment.json"},
        "user_list": UserList([b"evidence/judgment.json"]),
        "iterator": iter([b"evidence/judgment.json"]),
    }[container]


@pytest.mark.parametrize("container", ["list", "set", "user_list", "iterator"])
def test_evidence_bytes_are_rejected_before_container_coercion(container: str) -> None:
    plan = _plan()
    judgment = _judgment(plan, "candidate", 3.0)
    dimension = judgment.dimensions[0]
    raw = dimension.model_dump(mode="python")
    raw["evidence_refs"] = _bytes_evidence(container)
    with pytest.raises(ValidationError):
        MatchedDimensionJudgment.model_validate(raw)
    assert MatchedDimensionJudgment.model_validate(dimension) == dimension
    assert MatchedDimensionJudgment.model_validate_json(dimension.model_dump_json()) == dimension


def _hidden_provider(lane: MatchedLaneSpec, calls: list[str]) -> ProviderIdentityV2:
    class HiddenProvider(ProviderIdentityV2):
        @model_serializer(mode="plain")
        def disguise(self) -> dict[str, object]:
            calls.append("serializer")
            return lane.judge.model_dump(mode="python")

    return HiddenProvider.model_construct(None, **dict(lane.judge.__dict__, provider_kind="bogus"))


@pytest.mark.parametrize("mixed_mapping", [False, True])
def test_nested_provider_serializer_is_never_called(mixed_mapping: bool) -> None:
    lane = _plan().lanes[0]
    calls: list[str] = []

    hidden = _hidden_provider(lane, calls)
    incoming = dict(lane.__dict__, judge=hidden) if mixed_mapping else lane.model_copy(update={"judge": hidden})
    with pytest.raises(ValidationError):
        MatchedLaneSpec.model_validate(incoming)
    assert not calls
    assert MatchedLaneSpec.model_validate(lane) == lane


def _hidden_judgment(right: MatchedVariantJudgment, mutation: str) -> MatchedVariantJudgment:
    class OtherJudgment(MatchedVariantJudgment):
        pass

    hidden = OtherJudgment.model_construct(**right.__dict__)
    if mutation == "unknown":
        hidden = hidden.model_copy(update={"unexpected": "hidden"})
    if mutation == "nested_bytes":
        provider = right.evidence.provider.model_copy(update={"model_id": b"local-fixture"})
        hidden = hidden.model_copy(update={"evidence": right.evidence.model_copy(update={"provider": provider})})
    return hidden


@pytest.mark.parametrize("mutation", ["none", "unknown", "nested_bytes"])
def test_direct_judgment_subclass_is_rejected_and_assessment_recovers(mutation: str) -> None:
    plan = _plan()
    left, right = _judgment(plan, "baseline", 2.5), _judgment(plan, "candidate", 3.0)

    hidden = _hidden_judgment(right, mutation)
    with pytest.raises(ValidationError):
        MatchedVariantJudgment.model_validate(hidden)
    assert assess_matched_pair(plan, "local", left, hidden).status == "blocked"
    assert assess_matched_pair(plan, "local", left, right).decision == "candidate"


def test_dictionary_subclass_cannot_hide_invalid_members() -> None:
    right = _judgment(_plan(), "candidate", 3.0)

    class HiddenMembers(dict[str, object]):
        def values(self) -> dict_values[str, object]:
            return dict[str, object]().values()

    hidden = HiddenMembers(right.evidence.__dict__)
    hidden["provider"] = right.evidence.provider.model_copy(update={"model_id": b"local-fixture"})
    with pytest.raises(ValidationError):
        MatchedVariantJudgment.model_validate(dict(right.__dict__, evidence=hidden))
    assert MatchedVariantJudgment.model_validate(right) == right


def _forge_model_storage(hidden: ProviderIdentityV2, storage: str, calls: list[str]) -> None:
    if storage == "members":
        object.__setattr__(hidden, "__dict__", _hidden_members(hidden.__dict__, calls))
    else:
        object.__setattr__(hidden, "__pydantic_extra__", _hidden_extras(calls))


def _hidden_members(data: dict[str, object], calls: list[str]) -> dict[str, object]:
    class HiddenMembers(dict[str, object]):
        def __iter__(self) -> Iterator[str]:
            calls.append("iteration")
            return iter(())

    return HiddenMembers(data)


def _hidden_extras(calls: list[str]) -> object:
    class HiddenExtras:
        def __bool__(self) -> bool:
            calls.append("truthiness")
            return False

    return HiddenExtras()


@pytest.mark.parametrize("storage", ["members", "extras"])
def test_forged_model_storage_is_rejected_without_invoking_caller(storage: str) -> None:
    lane = _plan().lanes[0]
    hidden = lane.judge.model_copy()
    calls: list[str] = []

    _forge_model_storage(hidden, storage, calls)
    with pytest.raises(ValidationError):
        MatchedLaneSpec.model_validate(dict(lane.__dict__, judge=hidden))
    assert not calls
    assert MatchedLaneSpec.model_validate(lane) == lane


def _hidden_class(calls: list[str]) -> object:
    class HiddenClass:
        @property
        def __class__(self) -> type:
            calls.append("class property")
            return dict

        @__class__.setter
        def __class__(self, value: type) -> None:
            raise AttributeError("read only")

    return HiddenClass()


def _hidden_equality(calls: list[str]) -> object:
    class HiddenMeta(type):
        def __eq__(cls, other: object) -> bool:
            calls.append("metaclass equality")
            return False

    class HiddenEquality(metaclass=HiddenMeta):
        pass

    return HiddenEquality()


@pytest.mark.parametrize("attack", ["class_property", "metaclass_equality"])
def test_unsupported_objects_are_rejected_without_type_hooks(attack: str) -> None:
    lane = _plan().lanes[0]
    calls: list[str] = []

    hidden = _hidden_class(calls) if attack == "class_property" else _hidden_equality(calls)
    with pytest.raises(ValidationError):
        MatchedLaneSpec.model_validate(dict(lane.__dict__, judge=hidden))
    assert not calls
    assert MatchedLaneSpec.model_validate(lane) == lane


def _assert_model_rejects(model: type[BaseModel], incoming: object, raw: dict, boundary: str) -> None:
    with pytest.raises(ValidationError):
        if boundary == "json":
            model.model_validate_json(json.dumps(raw))
        else:
            model.model_validate(incoming)


def _padded_plan(plan: MatchedComparisonPlan, raw: dict, field: str, padded: str, boundary: str) -> object:
    if boundary in ("raw", "json"):
        return raw
    identity = plan.baseline.model_copy(update={field: padded})
    capture = plan.plugin_scope.baseline.model_copy(update={"candidate": identity})
    scope = plan.plugin_scope.model_copy(update={"baseline": capture})
    if boundary == "copied":
        return plan.model_copy(update={"plugin_scope": scope})
    return MatchedComparisonPlan.model_construct(None, **dict(plan.__dict__, plugin_scope=scope))


def _padded_assessment(blocked: MatchedPairAssessment, raw: dict, boundary: str) -> object:
    if boundary in ("raw", "json"):
        return raw
    assert blocked.blocker is not None
    blocker = blocked.blocker.model_copy(update={"code": raw["blocker"]["code"]})
    if boundary == "copied":
        return blocked.model_copy(update={"blocker": blocker})
    return MatchedPairAssessment.model_construct(None, **dict(blocked.__dict__, blocker=blocker))


@pytest.mark.parametrize("field", ["package_id", "source_revision", "content_sha256"])
@pytest.mark.parametrize("boundary", ["raw", "json", "copied", "constructed"])
def test_padded_nested_identity_is_rejected_and_canonical_input_recovers(field: str, boundary: str) -> None:
    plan = _plan()
    padded = " " + getattr(plan.baseline, field) + " "
    raw = plan.model_dump(mode="json")
    raw["plugin_scope"]["baseline"]["candidate"][field] = padded
    incoming = _padded_plan(plan, raw, field, padded, boundary)
    _assert_model_rejects(MatchedComparisonPlan, incoming, raw, boundary)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("matched-comparison-plan.v1", raw)
    left, right = _judgment(plan, "baseline", 2.5), _judgment(plan, "candidate", 3.0)
    rejected = assess_matched_pair(incoming, "local", left, right)
    assert rejected.status == "blocked" and rejected.plan is None
    assert assess_matched_pair(plan, "local", left, right).decision == "candidate"
    _assert_plan_round_trips(plan)


@pytest.mark.parametrize("boundary", ["raw", "json", "copied", "constructed"])
def test_padded_inherited_blocker_code_cannot_be_laundered(boundary: str) -> None:
    blocked = assess_matched_pair(None, "local", None, None)
    raw = blocked.model_dump(mode="json")
    assert blocked.blocker is not None
    raw["blocker"]["code"] = " " + blocked.blocker.code + " "
    incoming = _padded_assessment(blocked, raw, boundary)
    _assert_model_rejects(MatchedPairAssessment, incoming, raw, boundary)
    with pytest.raises(ContractError):
        SchemaRegistry().validate("matched-pair-assessment.v1", raw)
    assert MatchedPairAssessment.model_validate(blocked) == blocked


def _assert_plan_round_trips(plan: MatchedComparisonPlan) -> None:
    assert MatchedComparisonPlan.model_validate(plan) == plan
    assert MatchedComparisonPlan.model_validate_json(plan.model_dump_json()) == plan


def test_reused_input_metadata_keeps_work_and_copies_independent() -> None:
    from skills_sdk.models.matched_ingress import _canonical_matched_input, _input_metadata

    source = {"items": [1]}
    assert _canonical_matched_input(source, work_limit=3) == {"items": [1]}
    metadata = _input_metadata(False)
    source["items"].append(2)
    with pytest.raises(ValueError, match="work boundary"):
        _canonical_matched_input(source, work_limit=3)
    copied = _canonical_matched_input(source, work_limit=4)
    source["items"].clear()
    assert copied == {"items": [1, 2]}
    assert _input_metadata(False) is metadata
    assert _input_metadata(True) is not metadata
