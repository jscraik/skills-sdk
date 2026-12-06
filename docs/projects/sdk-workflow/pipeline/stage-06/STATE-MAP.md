# Stage 06 state map · Cloud evaluation

One guarded cloud evaluation attempt is the scope of this map. The SDK owns the handoff and execution receipts. The caller supplies a refined candidate and the bound cloud inputs.
Arrows show an event and its guard. The [stage algorithm](ALGORITHM.md)
defines the rules and the [next build step](ALGORITHM.md#state-map-and-build-direction).

```mermaid
stateDiagram-v2
    direction TB
    state "Cloud inputs supplied" as Submitted
    state "Attempt blocked" as Blocked
    state "Cloud comparison complete" as Complete
    state "Regression required" as Regression
    Submitted --> Blocked: Revalidate or run [handoff, admission or execution fails]
    Submitted --> Complete: Assess receipt [execution completes without regression]
    Submitted --> Regression: Assess receipt [completed receipt requires regression]
```

| From | Event | Guard | Effect | To | Algorithm rule |
| --- | --- | --- | --- | --- | --- |
| Cloud inputs supplied | Revalidate or run | Handoff, admission or execution fails | Retain the blocker and available lineage. An invalid handoff blocks before capability access. | Attempt blocked | FR1 |
| Cloud inputs supplied | Assess receipt | Execution completes without regression | Retain the decision and original local lineage. | Cloud comparison complete | NFR1 |
| Cloud inputs supplied | Assess receipt | Completed receipt requires regression | Retain the cloud receipt and affected cases for S6. | Regression required | NFR1 |

The exact local winner becomes the cloud baseline. Changing the handoff can block the attempt before any cloud capability is accessed.

The [changed-handoff test](../../../../../tests/test_matched_handoff.py#L56)
checks early rejection and corrected-input recovery. Planned transitions follow the
[workflow policy](../../../../workflow.md#ordered-gates-and-correction-loops).
