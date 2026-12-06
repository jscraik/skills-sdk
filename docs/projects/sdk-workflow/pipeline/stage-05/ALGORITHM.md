# Stage 05 algorithm · Local evaluation

The caller runs the local comparison under the declared model lane and controls.
This responsibility is tracked in the [S4 delivery slice](../../stages/s4/ALGORITHM.md).

## Functional requirements

| ID | Required behaviour |
| --- | --- |
| FR1 | Send a candidate to cloud handoff only after a completed local candidate decision with no required regression. |

## Non-functional requirements

| ID | Evidence constraint |
| --- | --- |
| NFR1 | Apply the same declared controls to both variants and retain any blocker and completed pairs. |

## Input–process–output

| Input | Process | Output |
| --- | --- | --- |
| Local plan, both calibration bundles, ten-case batch and callback budget | Admit the inputs, execute matched pairs and derive the comparison decision | Local receipt, eligible cloud input or evidence for regression |

## Algorithm

```text
Validate plan, source and safety bindings, calibration and budget.
Run both variants under the local lane controls. Stop on a blocking guard.
Retain the execution receipt and derive selection and regression.
Route affected cases to regression. Offer a cloud handoff only for a completed candidate decision with no regression.
```

## Step review

The lane executor stops on missing prerequisites or budget exhaustion. The receipt service then derives the decision from the retained observations. See the [matched callback boundary](../../stages/s4/ALGORITHM.md#step-review) for silence.

## Worked case and coverage

A completed local run with no qualifying lift ends without a cloud handoff. [Fixture evidence](../../../../../tests/test_matched_handoff.py#L89)

Live local quality and actual settings application still need proof. The invocation budget alone cannot stop a silent callback.

## Entry point and handoff

The SDK runs the comparison through [execute_matched_lane](../../../../../src/skills_sdk/evaluation/matched_execution.py#L126). The offline CLI route is documented under [matched evaluation](../../../../cli.md#matched-evaluation).

Prepare the [cloud handoff](../stage-06/ALGORITHM.md) only for a completed local candidate decision with no required regression.

## State map and build direction

Use the [stage state map](STATE-MAP.md) for the attempt outcomes and recovery paths.

SDK evaluation maintainers own the next build step. Verify actual settings application and matched local execution with a supported driver.

**Completion evidence.** Retain paired observations and the selection decision. Cover a qualifying winner and an unchanged or regression result that supplies no cloud handoff.
