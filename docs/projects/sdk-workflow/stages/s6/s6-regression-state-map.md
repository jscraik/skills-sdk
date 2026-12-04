# S6 regression state map

This map follows one matched regression attempt from a completed evaluation
with a candidate failure or score decline. Start with the original execution
receipt, assign each affected case to an owner, and submit a corrected plan
for a full rerun. The SDK implements this explicit route today. Automatic
capture, owner routing and rerun initiation are **planned**.

Arrows name the event and its guard. The receipt status ends the current
attempt. Where another attempt is needed, retain the original evidence and
submit fresh inputs.

```mermaid
stateDiagram-v2
    direction TB
    state "Regression required" as Required
    state "Rerun inputs submitted" as Submitted
    state "Controlled rerun admitted" as Admitted
    state "Attempt blocked" as Blocked
    state "Feedback open" as Open
    state "Feedback closed" as Closed
    [*] --> Required: Retain failed execution [implemented]
    Required --> Submitted: Supply owners and correction [implemented]
    Required --> Submitted: Capture, route and queue [planned]
    Submitted --> Blocked: Reject [implemented, admission fails]
    Submitted --> Admitted: Admit [implemented, controls match]
    Admitted --> Open: Record rerun [implemented, closure fails]
    Admitted --> Closed: Record rerun [implemented, closure passes]
    Blocked --> [*]
    Open --> [*]
    Closed --> [*]
```

| Event or result | Evidence and next action |
| --- | --- |
| Identify affected cases | Retain the completed execution receipt. A candidate check or evaluation failure, or a matched score decline, can require regression even when the overall decision is inconclusive. |
| Submit owners and correction | Supply exactly one owner for each affected case and a corrected plan bound to the candidate being rerun. Retain the baseline, model lane, case coverage, scenario, assertions, checks and scoring controls. For cloud feedback, also retain the original cloud receipt and revalidate the handoff from its original qualified local selection. |
| Admission fails | The service returns `blocked` before the rerun for invalid ownership, changed controls, invalid fixture capture or invalid cloud lineage. Correct the rejected input and submit a new attempt. |
| Admission passes | Run all ten matched cases on the observed lane. The service records the rerun and takes a second fixture capture for the corrected candidate. |
| Closure fails | The receipt records `open` when the rerun fails to complete or clear the regression, or the fixture capture fails or differs. Inspect the rerun and both captures before preparing a new attempt. |
| Closure passes | The receipt records `closed` when the complete rerun clears the regression and both passing fixture captures match. Retain the original receipt, owners and rerun evidence. Closure carries no promotion authority. |

Use the [matched CLI reference](../../../../cli.md#matched-evaluation) or the
[matched API reference](../../../../api.md#matched-whole-plugin-evaluation) for the local
and cloud operations. The [regression service](../../../../../src/skills_sdk/evaluation/matched_feedback.py)
and [receipt model](../../../../../src/skills_sdk/models/matched_feedback.py) define
admission and closure. The [feedback tests](../../../../../tests/test_matched_feedback.py)
and [cloud handoff tests](../../../../../tests/test_matched_handoff.py) use controlled
callbacks. Live provider and automatic intake evidence are separate. Return
to the [S6 checklist](../../tasks.md#ordered-checklist).
