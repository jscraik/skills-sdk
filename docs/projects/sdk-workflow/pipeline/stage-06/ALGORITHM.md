# Stage 06 algorithm · Cloud evaluation

The caller compares a refined candidate against the exact selected local candidate.
This responsibility is tracked in the [S4 delivery slice](../../stages/s4/ALGORITHM.md).

## Functional requirements

| ID | Required behaviour |
| --- | --- |
| FR1 | Verify the frozen handoff, local receipt, exact baseline and comparison controls before accessing cloud capabilities. |

## Non-functional requirements

| ID | Evidence constraint |
| --- | --- |
| NFR1 | Compare both cloud variants within one declared cloud lane and retain the lineage and observed receipt. |

## Input–process–output

| Input | Process | Output |
| --- | --- | --- |
| Qualified local receipt, cloud plan, calibration bundles and complete cloud batch | Freeze the plan, revalidate the handoff and execute the cloud comparison | Cloud receipt or typed blocker |

## Algorithm

```text
Prepare the handoff using the exact local winner as the cloud baseline.
If the handoff is unready or has drifted, block before accessing capabilities.
Check the cloud calibration and batch. Run both variants under cloud controls.
Return the cloud execution and retain any cases that require regression.
```

## Step review

Handoff verification consumes supplied receipts and returns before dispatch on invalid evidence. After admission, cloud execution uses the same [bounded batch and callback contract](../../stages/s4/ALGORITHM.md#step-review) as the local lane.

## Worked case and coverage

A mismatched handoff blocks before capability access. Corrected evidence can recover. [Fixture evidence](../../../../../tests/test_matched_handoff.py#L56)

Live cloud quality and the managed staging handoff still need proof. A silent callback requires a supported stopping mechanism.

## Entry point and handoff

Use [prepare_matched_cloud_handoff and execute_matched_cloud](../../../../../src/skills_sdk/evaluation/matched_feedback.py) for the frozen plan and the cloud execution receipt.

Proceed to [staging](../stage-07/ALGORITHM.md) only after a separate release-candidate selection. A completed cloud comparison supplies evidence for that decision.

## State map and build direction

Use the [stage state map](STATE-MAP.md) for the attempt outcomes and recovery paths.

SDK evaluation maintainers own the next build step. Verify the guarded handoff and matched cloud execution with a supported driver under separate run authority.

**Completion evidence.** Show the exact local winner becomes the cloud baseline. A changed handoff must block before capability access. Retain the cloud decision and regression evidence.
