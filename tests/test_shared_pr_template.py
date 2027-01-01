"""Check the SDK mirror and the optional evidence fields in the shared template."""

import hashlib

from test_pr_template_contract import REPOSITORY_ROOT, _filled_body, _load_validator, _template


def test_matches_reviewed_master_bytes() -> None:
    """Pin jscraik/.github at bb984918a5e54af2698bdc7797b228ab998eba1c for offline checks."""
    mirror = REPOSITORY_ROOT / ".github/PULL_REQUEST_TEMPLATE.md"
    expected = "6773c23898f07314f908943b72ed8d035788d61e8341aabe51baf82275b0e53d"
    assert hashlib.sha256(mirror.read_bytes()).hexdigest() == expected


def test_accepts_omitted_advisory_fields() -> None:
    body = _filled_body()
    for label in ("PR structure", "Evidence categories", "PR artifacts"):
        body = body.replace(f"- {label}: repo-relative evidence\n", "")
    assert _load_validator().validate_pr_body(_template(), body) == []


def test_rejects_old_compatibility_label() -> None:
    body = _filled_body().replace("- Compatibility:", "- Compatibility impact:")
    errors = _load_validator().validate_pr_body(_template(), body)
    assert "Missing required field in ## Impact and risk: Compatibility:" in errors


def test_accepts_explained_nonexecution_as_evidence_only() -> None:
    body = _filled_body().replace("-> pass", "-> not run (worker unavailable)")
    body = body.replace("- [x] Required validation", "- [ ] **(Pending)** Required validation")
    assert _load_validator().validate_pr_body(_template(), body) == []


def test_requires_reason_for_skipped_check() -> None:
    body = _filled_body().replace("-> pass", "-> not run")
    assert any("Invalid Command evidence" in err for err in _load_validator().validate_pr_body(_template(), body))
