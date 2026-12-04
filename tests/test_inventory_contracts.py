from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from skills_sdk.core.errors import ContractError
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.models import (
    MantraStatus,
    PackageDisposition,
    PackageInventory,
    PackageInventoryRecord,
    PackageInventoryRecordV2,
    PackageInventoryV2,
    PackageType,
    RecommendedMechanism,
    ValueDecision,
    ValueDecisionV2,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/inventory"

_MANTRA_PRINCIPLES = (
    "taste",
    "thin_surfaces",
    "strong_guardrails",
    "simplicity",
    "progressive_disclosure",
    "durable_memory",
    "valuemaxxing",
    "self_improvement",
    "professional_output",
)


def _mantra(status: str = "pass") -> dict[str, object]:
    principle = {"status": status, "evidence": ["tests/test_inventory_contracts.py"]}
    return {
        "source_revision": "1" * 40,
        "content_sha256": "a" * 64,
        **dict.fromkeys(_MANTRA_PRINCIPLES, principle),
        "overall": status,
    }


_INVENTORY_RECORD = {
    "package_type": PackageType.SKILL,
    "current_path": "skills/synthetic-skill",
    "declared_version": "0.1.0",
    "owner": "synthetic-owner",
    "user_outcome": "make a source-bound package admission decision",
    "distinctive_value": "keeps package identity and rights evidence together",
    "maintenance_cost": "one catalog record and one SDK contract",
    "context_cost": "loaded only during inventory or admission review",
    "overlap_with_existing": (),
    "recommended_mechanism": RecommendedMechanism.STANDALONE_SKILL,
    "value_decision": ValueDecision.RETAIN,
    "source": {
        "repository": "https://example.invalid/source.git",
        "revision": "1" * 40,
        "path": "skills/synthetic-skill",
        "content_sha256": "a" * 64,
    },
    "rights": {
        "basis": "authored",
        "license": "Apache-2.0",
        "evidence_ref": "evidence/rights.json",
    },
    "direct_consumers": ("tests/fixtures/synthetic-skill/SKILL.md",),
    "runtime_visibility": (),
    "intended_disposition": PackageDisposition.ADMIT_TO_FOUNDRY,
}


def _record(package_id: str = "synthetic-skill") -> PackageInventoryRecord:
    return PackageInventoryRecord.model_validate(dict(_INVENTORY_RECORD, package_id=package_id, mantra=_mantra()))


def test_inventory_record_is_frozen_and_versioned() -> None:
    record = _record()
    assert record.schema_version == "package-inventory/v1"
    assert record.mantra.overall is MantraStatus.PASS
    with pytest.raises(ValidationError):
        field_name = "current_path"
        setattr(record, field_name, "other/path")


def test_inventory_rejects_absolute_or_escaping_paths() -> None:
    with pytest.raises(ValidationError, match="invalid_portable_path"):
        PackageInventoryRecord.model_validate(
            _record().model_dump() | {"current_path": "/" + "tmp/skills/synthetic-skill"}
        )
    with pytest.raises(ValidationError, match="invalid_portable_path"):
        PackageInventoryRecord.model_validate(_record().model_dump() | {"current_path": "../skills/synthetic-skill"})


def test_duplicate_disposition_requires_distinct_target() -> None:
    with pytest.raises(ValidationError, match="duplicate_of"):
        PackageInventoryRecord.model_validate(_record().model_dump() | {"intended_disposition": "reject_duplicate"})


def test_unknown_provenance_is_a_typed_owner_decision() -> None:
    payload = _record().model_dump()
    payload.update(
        source=None,
        rights=None,
        blocker_codes=("provenance_unknown",),
        mantra=_mantra("revise"),
        intended_disposition=PackageDisposition.NEEDS_OWNER_DECISION,
    )
    record = PackageInventoryRecord.model_validate(payload)
    assert record.blocker_codes == ("provenance_unknown",)


def test_mantra_status_rollup_and_candidate_binding_are_enforced() -> None:
    invalid_overall = _mantra()
    invalid_overall["overall"] = "revise"
    with pytest.raises(ValidationError, match="mantra overall must be pass"):
        PackageInventoryRecord.model_validate(_record().model_dump() | {"mantra": invalid_overall})

    mismatched: dict[str, Any] = _record().model_dump()
    mismatched["mantra"] = _mantra()
    mismatched["mantra"]["content_sha256"] = "b" * 64
    with pytest.raises(ValidationError, match="exact source revision and content digest"):
        PackageInventoryRecord.model_validate(mismatched)


def test_merge_value_decision_requires_overlap_evidence() -> None:
    payload = _record().model_dump()
    payload.update(value_decision=ValueDecision.MERGE, recommended_mechanism=RecommendedMechanism.STANDALONE_SKILL)
    with pytest.raises(ValidationError, match="overlap_with_existing"):
        PackageInventoryRecord.model_validate(payload)


def test_pending_value_review_is_a_typed_blocker() -> None:
    payload = _record().model_dump()
    payload.update(
        schema_version="package-inventory/v2",
        value_decision=ValueDecisionV2.NEEDS_REVIEW,
        blocker_codes=("value_review_required",),
        mantra=_mantra("revise"),
        intended_disposition=PackageDisposition.NEEDS_OWNER_DECISION,
    )
    record = PackageInventoryRecordV2.model_validate(payload)
    assert record.value_decision is ValueDecisionV2.NEEDS_REVIEW


def test_v2_inventory_record_preserves_v1_python_inheritance() -> None:
    assert issubclass(PackageInventoryRecordV2, PackageInventoryRecord)


@pytest.mark.parametrize(
    ("disposition", "blocker_codes"),
    [
        (PackageDisposition.ADMIT_TO_FOUNDRY, ("value_review_required",)),
        (PackageDisposition.NEEDS_OWNER_DECISION, ()),
    ],
)
def test_pending_value_review_rejects_unblocked_or_admitted_candidates(
    disposition: PackageDisposition,
    blocker_codes: tuple[str, ...],
) -> None:
    payload = _record().model_dump()
    payload.update(
        schema_version="package-inventory/v2",
        value_decision=ValueDecisionV2.NEEDS_REVIEW,
        blocker_codes=blocker_codes,
        mantra=_mantra("pass" if disposition == PackageDisposition.ADMIT_TO_FOUNDRY else "revise"),
        intended_disposition=disposition,
    )
    with pytest.raises(ValidationError, match="needs_review value decision"):
        PackageInventoryRecordV2.model_validate(payload)


def test_v1_inventory_rejects_the_v2_pending_review_value() -> None:
    payload = _record().model_dump()
    payload["value_decision"] = "needs_review"
    with pytest.raises(ValidationError, match=r"retain.*merge.*replace.*retire"):
        PackageInventoryRecord.model_validate(payload)


def test_v2_inventory_set_requires_v2_records() -> None:
    record = PackageInventoryRecordV2.model_validate(
        _record().model_dump()
        | {
            "schema_version": "package-inventory/v2",
            "value_decision": "needs_review",
            "blocker_codes": ("value_review_required",),
            "mantra": _mantra("revise"),
            "intended_disposition": "needs_owner_decision",
        }
    )
    inventory = PackageInventoryV2(source_revision="1" * 40, records=(record,))
    assert inventory.schema_version == "package-inventory-set/v2"


def test_v1_inventory_set_rejects_a_constructed_v2_record() -> None:
    record = PackageInventoryRecordV2.model_validate(
        _record().model_dump()
        | {
            "schema_version": "package-inventory/v2",
            "value_decision": "needs_review",
            "blocker_codes": ("value_review_required",),
            "mantra": _mantra("revise"),
            "intended_disposition": "needs_owner_decision",
        }
    )
    with pytest.raises(ValidationError, match=r"set/v1 requires package-inventory/v1"):
        PackageInventory.model_validate({"source_revision": "1" * 40, "records": (record,)})


def test_inventory_rejects_duplicate_package_ids() -> None:
    with pytest.raises(ValidationError, match="package_id values must be unique"):
        PackageInventory(source_revision="1" * 40, records=(_record(), _record()))


def test_v1_inventory_set_accepts_raw_v1_record_mapping() -> None:
    inventory = PackageInventory.model_validate(
        {"source_revision": "1" * 40, "records": (_record().model_dump(mode="json"),)}
    )

    assert inventory.records[0].schema_version == "package-inventory/v1"


def _load(name: str) -> dict[str, object]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_accepted_inventory_fixture_validates_against_model_and_schema() -> None:
    payload = _load("accepted.json")
    record = PackageInventoryRecord.model_validate(payload)
    SchemaRegistry().validate("package-inventory.v1", record.model_dump(mode="json"))
    assert record.mantra.overall.value == "pass"


def test_rejected_inventory_fixture_is_not_silently_coerced() -> None:
    with pytest.raises(ValidationError, match="plugin_bundle"):
        PackageInventoryRecord.model_validate(_load("rejected.json"))


def test_boundary_inventory_fixture_preserves_typed_blockers() -> None:
    record = PackageInventoryRecord.model_validate(_load("boundary.json"))
    assert record.source is None
    assert record.intended_disposition.value == "needs_owner_decision"
    assert set(record.blocker_codes) == {"canonical_source_unknown", "runtime_copy_not_source"}
    assert record.mantra.overall.value == "revise"


def test_v2_pending_value_fixture_preserves_typed_blocker() -> None:
    payload = _load("pending-value-review-v2.json")
    record = PackageInventoryRecordV2.model_validate(payload)
    SchemaRegistry().validate("package-inventory.v2", record.model_dump(mode="json"))
    assert record.value_decision.value == "needs_review"
    assert record.blocker_codes == ("value_review_required",)


def test_v1_model_rejects_the_v2_pending_value_fixture() -> None:
    with pytest.raises(ValidationError):
        PackageInventoryRecord.model_validate(_load("pending-value-review-v2.json"))


@pytest.mark.parametrize(
    "changes",
    [
        {"blocker_codes": []},
        {"intended_disposition": "admit_to_foundry"},
    ],
)
def test_v2_schema_rejects_unblocked_pending_value_review(changes: dict[str, object]) -> None:
    payload = _load("pending-value-review-v2.json")
    payload.update(changes)
    with pytest.raises(ContractError, match=r"package-inventory\.v2 rejected"):
        SchemaRegistry().validate("package-inventory.v2", payload)


def test_v2_registry_applies_record_semantics_after_schema_validation() -> None:
    payload = _load("pending-value-review-v2.json")
    payload["duplicate_of"] = payload["package_id"]
    with pytest.raises(ContractError) as captured:
        SchemaRegistry().validate("package-inventory.v2", payload)
    assert captured.value.code == "contract_validation_failed"
    assert any("duplicate_of must identify a different package" in detail for detail in captured.value.details)


def test_v2_registry_applies_set_semantics_after_schema_validation() -> None:
    record = _load("pending-value-review-v2.json")
    payload = {
        "schema_version": "package-inventory-set/v2",
        "source_revision": "2" * 40,
        "records": [record, record],
    }
    with pytest.raises(ContractError) as captured:
        SchemaRegistry().validate("package-inventory-set.v2", payload)
    assert captured.value.code == "contract_validation_failed"
    assert any("package_id values must be unique" in detail for detail in captured.value.details)


def test_generated_inventory_schemas_have_no_drift() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/generate_schemas.py", "--check"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
