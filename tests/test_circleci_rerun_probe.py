"""Fail on the first workflow attempt for this disposable hosted probe."""

import os
from pathlib import Path


def test_circleci_failed_only_probe() -> None:
    if os.environ.get("CIRCLE_JOB") != "tests":
        return
    marker = Path(os.environ["SDK_CI_CATALOG"]).with_name("rerun-probe-workflow")
    first_workflow = marker.read_text().strip()
    assert os.environ["CIRCLE_WORKFLOW_ID"] != first_workflow, "Intentional first-attempt failure"
