# Stage 4 algorithm · Matched evaluation

The caller compares a baseline and candidate using the SDK's implemented
local and cloud execution routes. The [state map](matched-evaluation-state-map.md)
shows the receipt transitions. Real-provider calibration and quality proof
remain delivery work.

## Functional requirements

| ID | Required behaviour |
| --- | --- |
| FR1 | Validate the plan, calibration bundles, ten active cases and the lane's callback budget before execution. Compare both variants under that lane's declared controls. |
| FR2 | Derive the decision and regression requirement from retained observations. Only a completed local `candidate` decision with no regression qualifies for cloud handoff. |
| FR3 | Freeze the qualified local candidate as the cloud baseline, retain the local receipt and verify the handoff before accessing cloud capabilities. |
| FR4 | Route affected cases to S6 and retain blockers and any completed pairs when execution stops. |

## Non-functional requirements

| ID | Constraint and verification |
| --- | --- |
| NFR1 | Reject invalid handoffs before provider or judge access. A runtime source or safety drift must prevent retention of the affected pair. Verify with controlled callbacks. |

## Input–process–output

| Input | Process | Output |
| --- | --- | --- |
| Bound plan, both calibration bundles, batch and callback budget | Check admission and compare the pinned variants across the finite batch. | `matched-execution/v1`, with a summary on completion or a blocker on failure. |
| Qualified local receipt and cloud plan | Check lineage, exact baseline and controlled inputs. | Frozen `matched-cloud-handoff/v1` or a blocker. |
| Ready handoff, cloud batch and cloud calibration | Revalidate and execute the cloud lane under its own declared controls. | `matched-cloud-execution/v1` with execution and applicable lineage. |

## Algorithm

```text
A  Admit the lane inputs. Return a blocker if admission fails.
   Run each admitted matched pair under the declared controls and budget.
   If a required runtime guard or callback fails, stop and retain completed pairs.
B  Derive selection and regression from a completed receipt.
   If regression is required, retain the affected cases for S6.
   If the local result is not candidate or requires regression, end the handoff path.
C  If the caller requests cloud execution, check exact baseline and frozen controls.
   Return a blocked or ready cloud handoff.
D  Revalidate the handoff before accessing cloud capabilities.
   Run the cloud lane through A and derive its result through B.
   Return the cloud receipt and retain any regression for S6.
```

The [matched evaluation API](../../../../api.md#matched-whole-plugin-evaluation)
describes the plan and services. The [handoff implementation](../../../../../src/skills_sdk/evaluation/matched_feedback.py)
owns C–D.

## Step review

| Step | Progress and unavailable inputs | Silence |
| --- | --- | --- |
| A | Iterate over the admitted batch subject to the invocation budget. Missing evidence or capabilities block. | The invocation count alone provides no wall-clock bound for an unresponsive callback. |
| B | Derive the result from a finite receipt. Only completion supports selection. | Local calculation with no external dependency. |
| C | Verify the supplied local receipt and cloud plan once. Ineligible or mismatched inputs block. | The handoff calculation uses supplied inputs. |
| D | Revalidate once, then run the finite cloud batch. Missing or invalid inputs block. | Cloud callback silence has the same open bound as A. |

## Worked cases and coverage

| Case and requirements | Expected outcome | Evidence |
| --- | --- | --- |
| Qualifying local winner · FR1, FR2, FR3 | The exact winner becomes the cloud baseline and cloud execution retains its lineage. | [Fixture](../../../../../tests/test_matched_handoff.py#L32) |
| Mismatched handoff · FR3, NFR1 | Block before capability access. A corrected handoff can run. | [Fixture](../../../../../tests/test_matched_handoff.py#L56) |
| Candidate regression · FR2, FR4 | Block cloud handoff and keep the completed local result for follow-up. | [Fixture](../../../../../tests/test_matched_handoff.py#L101) |
| Actual settings and same-lane quality · FR1 | A supported driver applies the declared settings and yields calibrated local and cloud receipts. | Live proof remains open. |

See the [regression algorithm](../s6/ALGORITHM.md) for the rerun and closure rules.
