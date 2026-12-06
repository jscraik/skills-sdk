# Stage 05 state map · Local evaluation

One local matched evaluation attempt is the scope of this map. The SDK retains a local execution receipt. The caller decides whether to request the eligible cloud handoff.
Arrows show an event and its guard. The [stage algorithm](ALGORITHM.md)
defines the rules and the [next build step](ALGORITHM.md#state-map-and-build-direction).

```mermaid
stateDiagram-v2
    direction TB
    state "Local inputs supplied" as Submitted
    state "Attempt blocked" as Blocked
    state "Cloud handoff eligible" as Eligible
    state "Comparison ended" as Ended
    state "Regression required" as Regression
    Submitted --> Blocked: Admit or run [a required check fails]
    Submitted --> Eligible: Assess receipt [completed candidate decision without regression]
    Submitted --> Ended: Assess receipt [completed without a qualifying winner or regression]
    Submitted --> Regression: Assess receipt [completed receipt requires regression]
```

| From | Event | Guard | Effect | To | Algorithm rule |
| --- | --- | --- | --- | --- | --- |
| Local inputs supplied | Admit or run | A required check fails | Retain the blocker and any completed pairs. | Attempt blocked | NFR1 |
| Local inputs supplied | Assess receipt | Completed candidate decision without regression | Retain the qualifying receipt and exact local winner. | Cloud handoff eligible | FR1 |
| Local inputs supplied | Assess receipt | Completed without a qualifying winner or regression | Retain the result and end the handoff path. | Comparison ended | FR1 |
| Local inputs supplied | Assess receipt | Completed receipt requires regression | Retain affected cases for S6. | Regression required | FR1 |

A qualifying result only makes the cloud handoff eligible. A completed comparison can instead end or require regression.

The [matched delivery map](../../stages/s4/matched-evaluation-state-map.md)
links the local receipt rules and fixtures. Planned transitions follow the
[workflow policy](../../../../workflow.md#ordered-gates-and-correction-loops).
