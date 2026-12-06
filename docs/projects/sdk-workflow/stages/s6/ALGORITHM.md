# Stage 6 algorithm · Regression and consumer cutover

Maintainers use the implemented regression service to rerun failed or
declining matched cases. Planned work routes failures automatically and
verifies legacy consumer cutover or retirement. The
[regression map](s6-regression-state-map.md) and
[cutover map](s6-consumer-cutover-state-map.md) show those lifecycles.

## Functional requirements

| ID | Required behaviour |
| --- | --- |
| FR1 | Retain the original execution. Require exactly one named owner per affected case and a corrected plan with matching comparison controls. Revalidate original lineage for cloud reruns. |
| FR2 | Before dispatch, reject invalid assignments, controls, fixture capture or lineage. After execution, close only when the full rerun clears regression and both passing corrected fixture captures match. |
| FR3 | For each legacy consumer, verify a pinned released replacement through the real caller in a clean environment, or record an approved retirement and verify that no active caller needs the route. |

## Non-functional requirements

| ID | Constraint and verification |
| --- | --- |
| NFR1 | Preserve original and rerun evidence. A blocked cloud request can omit lineage fields, so retain the original receipt separately. Verify admission and closure with controlled reruns. |
| NFR2 | Cutover proof uses the released SDK with sibling checkouts absent. Exercise accepted and rejected inputs and record deliberate differences. |

## Input–process–output

| Input | Process | Output |
| --- | --- | --- |
| Initial execution, case assignments, corrected plan and fixture | Validate affected cases and controls, capture the fixture and run all ten matched cases. Recapture and decide closure. | `blocked`, `open` or `closed` feedback, with applicable receipts and evidence. |
| Consumer inventory, released replacement or retirement decision | Planned parity check, clean-room invocation and dependant reconciliation. | Held, moved or retired disposition with the evidence and owner. |

## Algorithm

```text
A  Derive affected cases from the original execution. Validate the assignments
   and corrected plan. For cloud, revalidate original local and cloud lineage.
   Capture the corrected fixture. Return blocked if admission fails.
B  Run all ten cases with the retained comparison controls. Capture the fixture again.
   Return closed only if the rerun completed, regression cleared and both
   passing captures match. Otherwise return open and retain the evidence.
C  Planned: inventory one consumer and propose a replacement or retirement.
   Verify a replacement through the real caller against the pinned release.
   Hold if proof fails or a decision is missing. Record the verified move.
   Retire an old route only with the applicable authority and cleared dependants.
```

The [regression service](../../../../../src/skills_sdk/evaluation/matched_feedback.py)
owns A–B. The [capability inventory](../../../../migration-map.md#capability-disposition)
records the consumer disposition for C.

## Step review

| Step | Progress and unavailable inputs | Silence |
| --- | --- | --- |
| A | Validate finite case and receipt data and take one initial capture. Invalid or missing evidence blocks before rerun. | Fixture access has no documented wall-clock bound here. |
| B | Delegate the finite batch to S4, then take a second capture and decide closure. A failed rerun or capture cannot close feedback. | The rerun depends on the [S4 callback boundary](../s4/ALGORITHM.md#step-review). |
| C | Planned. The maintainer verifies one inventoried consumer at a time. Missing proof or outstanding dependants hold the change. | The live consumer or external owner's response has no defined deadline here. |

## Worked cases and coverage

| Case and requirements | Expected outcome | Evidence |
| --- | --- | --- |
| Failed candidate, then corrected rerun · FR1, FR2, NFR1 | First feedback stays open. The complete corrected rerun closes with retained evidence. | [Fixture](../../../../../tests/test_matched_feedback.py#L31) |
| Fixture changes during rerun · FR2, NFR1 | Feedback stays open. Matching passing captures on a fresh run allow closure. | [Fixture](../../../../../tests/test_matched_feedback.py#L137) |
| Replacement relies on sibling checkout · FR3, NFR2 | Hold cutover until the released SDK works through the real caller in a clean environment. | Planned consumer case. |

See the [resume point](../../tasks.md#proof-lanes-and-resume-point) for
automated routing and consumer verification.
