"""Exercise Codex completion times at the boundary of a GitHub finding second."""

import pytest
from test_review_readiness import HEAD, _completed

from scripts import review_readiness as gate


@pytest.mark.parametrize(
    ("completion", "passes"),
    [
        ("2026-01-01T23:59:59.999999Z", False),
        ("2026-01-02T00:00:00.000000Z", False),
        ("2026-01-02T00:00:00.999999Z", False),
        ("2026-01-02T00:00:01Z", True),
        ("2026-01-02T00:00:01.000001Z", True),
    ],
)
def test_completion_follows_the_full_reported_finding_second(completion: str, passes: bool) -> None:
    body = _completed(completion)["body"]
    assert gate.providers.completed(body, "📝 **Code Review**", HEAD, "2026-01-02T00:00:00Z") is passes
