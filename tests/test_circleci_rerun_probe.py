"""Fail on the first workflow attempt for this disposable hosted probe."""

import os
from pathlib import Path


def test_circleci_failed_only_probe() -> None:
    if os.environ.get("CIRCLE_JOB") != "tests":
        return
    first_workflow = Path("/tmp/sdk-ci/test-results/rerun-probe-workflow").read_text().strip()
    assert os.environ["CIRCLE_WORKFLOW_ID"] != first_workflow, "Intentional first-attempt failure"
