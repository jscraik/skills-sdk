# Stage 04 state map · Evaluation preparation

One evaluation preparation attempt is the scope of this map. The caller owns the prepared inputs. The SDK validates supplied calibration and rejects binding drift. Readiness here describes the applicable evidence at admission.
Arrows show an event and its guard. The [stage algorithm](ALGORITHM.md)
defines the rules and the [next build step](ALGORITHM.md#state-map-and-build-direction).

```mermaid
stateDiagram-v2
    direction TB
    state "Inputs supplied" as Submitted
    state "Evidence held" as Held
    state "Inputs ready for lane admission" as Ready
    Submitted --> Held: Validate [coverage or calibration invalid]
    Submitted --> Ready: Validate [required evidence agrees]
    Held --> Submitted: Start a fresh attempt [corrected evidence supplied]
```

| From | Event | Guard | Effect | To | Algorithm rule |
| --- | --- | --- | --- | --- | --- |
| Inputs supplied | Validate | Coverage or calibration invalid | Retain the rejected input or blocker and refresh the affected evidence. | Evidence held | FR1 |
| Inputs supplied | Validate | Required evidence agrees | Carry the bound plan and calibration to the selected lane. | Inputs ready for lane admission | FR1, NFR1 |
| Evidence held | Start a fresh attempt | Corrected evidence supplied | Revalidate the current candidate and lane. | Inputs supplied | FR1 |

Caller supplies a new bundle after candidate drift. Validation checks it against the current inputs before the lane can use it. Authentic provider calibration remains open.

The [calibration join test](../../../../../tests/test_matched_plugin_calibration.py#L170)
checks binding drift and corrected-input recovery. Planned transitions follow the
[workflow policy](../../../../workflow.md#ordered-gates-and-correction-loops).
