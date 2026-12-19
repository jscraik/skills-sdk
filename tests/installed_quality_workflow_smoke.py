"""Installed API/CLI proof with repository fixtures prepared in a separate process."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

from installed_observed_calibration_smoke import _fixture_instance

import skills_sdk
from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.evaluation import ContentReviewInput, check_local_quality
from skills_sdk.models import LocalCheckResultV2, PackageSafetyReviewer
from skills_sdk.models.content_review import ContentReviewExecutionResult

REQUEST_FILE = "request.json"
ASSESSMENT_FILE = "assessment.json"
PACKAGE_DIRECTORY = "synthetic-skill"
RECEIPT_SCHEMA = "local-check.v2"


class FixtureReviewer:
    """Execute a synthetic callback; never claim general semantic accuracy."""

    reviewer = PackageSafetyReviewer(adapter_id="fixture-review", adapter_version_or_digest="1", method="manual_review")

    def __init__(self, assessment: dict[str, object]) -> None:
        """Store the synthetic assessment returned by the review callback."""
        self.assessment = assessment

    async def review(self, inputs: ContentReviewInput) -> object:
        """Return fixture evidence after checking that the callback received its candidate."""
        assert self.assessment["candidate"] == inputs.candidate.model_dump(mode="json")
        return self.assessment


def prepare(root: Path) -> None:
    """Use the existing test fixture only before entering the installed environment."""
    from test_quality_workflow import _assessment, _package_path, _request

    root.mkdir()
    request = _request(root)
    package = _package_path(root)
    (root / REQUEST_FILE).write_text(json.dumps(request), encoding="utf-8")
    (root / ASSESSMENT_FILE).write_text(json.dumps(_assessment(package)), encoding="utf-8")


def _cli(root: Path) -> tuple[int, dict[str, object]]:
    """Run the installed quality CLI and return its exit code and parsed JSON result."""
    result = subprocess.run(_cli_command(root), cwd=root, capture_output=True, text=True, check=False)
    assert not result.stderr, result.stderr
    return result.returncode, json.loads(result.stdout)


def _cli_command(root: Path) -> list[str]:
    """Build the installed invocation using the prepared local input files."""
    executable = Path(sys.executable).with_name("skills-sdk.exe" if sys.platform == "win32" else "skills-sdk")
    return [
        str(executable),
        "check-quality",
        str(root / PACKAGE_DIRECTORY),
        "--request",
        str(root / REQUEST_FILE),
        "--assessment",
        str(root / ASSESSMENT_FILE),
        "--json",
        "--robot",
    ]


def _api(root: Path, request: dict[str, object], assessment: dict[str, object]) -> None:
    """Exercise supplied and observed API paths with a source-bound synthetic assessment."""
    package = root / PACKAGE_DIRECTORY
    for intent in ("create", "external-check", "update"):
        selected, baseline = _select_intent(package, request, intent)
        result = asyncio.run(check_local_quality(package, selected, baseline_root=baseline, assessment=assessment))
        assert result.status == "local_checks_passed"
        SchemaRegistry().validate(RECEIPT_SCHEMA, result.model_dump(mode="json"))
    _check_api_recovery(package, request, assessment)
    _check_observed_api(package, request, assessment)


def _select_intent(package: Path, request: dict[str, object], intent: str) -> tuple[dict[str, object], Path | None]:
    """Bind updates to the captured baseline and select the supplied intent."""
    selected = {**request, "intent": intent}
    if intent == "update":
        selected["update_baseline"] = request["candidate"]
        return selected, package
    return selected, None


def _check_api_recovery(package: Path, request: dict[str, object], assessment: dict[str, object]) -> None:
    """Check malformed assessment evidence blocks only content review before recovery."""
    rejected = asyncio.run(check_local_quality(package, request, assessment={}))
    assert rejected.blocked_stage == "content-review"
    recovered = asyncio.run(check_local_quality(package, request, assessment=assessment))
    assert recovered.status == "local_checks_passed" and recovered.stages[:-1] == rejected.stages[:-1]


def _check_observed_api(package: Path, request: dict[str, object], assessment: dict[str, object]) -> None:
    """Verify a real fixture callback and the resulting authority flags."""
    observed = asyncio.run(
        check_local_quality(
            package,
            {**request, "content_review_mode": "observed"},
            adapter=FixtureReviewer(assessment),
        )
    )
    assert (
        observed.status == "local_checks_passed"
        and _fixture_instance(observed.stages[-1].receipt, ContentReviewExecutionResult).adapter_invoked
    )
    assert observed.evaluation_executed is False and observed.promotion_authorized is False


def check(root: Path) -> None:
    """Prove installed provenance, rejection and exact recovery with no source imports."""
    assert "site-packages" in str(Path(skills_sdk.__file__).resolve())
    assert "pytest" not in sys.modules
    request = json.loads((root / REQUEST_FILE).read_text(encoding="utf-8"))
    assessment_path = root / ASSESSMENT_FILE
    assessment = json.loads(assessment_path.read_text(encoding="utf-8"))
    _api(root, request, assessment)
    _check_cli_recovery(root, assessment_path, assessment)
    assert not any("agent_skills" in name or "skills_foundry" in name for name in sys.modules)
    print("installed local quality API/CLI acceptance, rejection, recovery and callback: pass")


def _check_cli_recovery(root: Path, assessment_path: Path, assessment: dict[str, object]) -> None:
    """Verify malformed content review blocks and restoring it recovers the same receipt."""
    code, accepted = _cli(root)
    assert code == 0 and accepted["status"] == "local_checks_passed"
    LocalCheckResultV2.model_validate(accepted)
    assessment_path.write_text("{}", encoding="utf-8")
    code, blocked = _cli(root)
    assert code == 2 and blocked["blocked_stage"] == "content-review"
    SchemaRegistry().validate(RECEIPT_SCHEMA, blocked)
    assessment_path.write_text(json.dumps(assessment), encoding="utf-8")
    assert _cli(root) == (0, accepted)


def main() -> int:
    """Dispatch fixture preparation or installed validation for the supplied directory."""
    mode, directory = sys.argv[1:]
    root = Path(directory).resolve()
    if mode == "--prepare":
        prepare(root)
    elif mode == "--check":
        check(root)
    else:
        raise ValueError("select --prepare or --check")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
