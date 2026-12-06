# Stage 08 state map · Publication

One publication attempt at an exact version and destination is the scope of this map. The registry owns the saved version and visibility. The SDK currently owns the local preparation receipt. Remote transitions are planned.
Arrows show an event and its guard. The [stage algorithm](ALGORITHM.md)
defines the rules and the [next build step](ALGORITHM.md#state-map-and-build-direction).

```mermaid
stateDiagram-v2
    direction TB
    state "Local inputs supplied" as Supplied
    state "Local attempt blocked" as Blocked
    state "Local preparation ready" as Prepared
    state "Readback required" as Reconcile
    state "Publication verified" as Verified
    state "Retry eligible" as Retry
    state "Publication held" as Held
    Supplied --> Blocked: Prepare locally [required input fails]
    Supplied --> Prepared: Prepare locally [receipt passes]
    Prepared --> Reconcile: Submit once [planned, exact export and publication authority verified]
    Reconcile --> Verified: Read back [planned, version, visibility and artefact match]
    Reconcile --> Retry: Read back [planned, authoritative safe absence and idempotency]
    Reconcile --> Held: Read back [planned, a conflict or uncertainty remains]
    Held --> Reconcile: Recheck [planned, read-only evidence available]
    Retry --> Reconcile: Retry [planned, same request still authorised]
```

| From | Event | Guard | Effect | To | Algorithm rule |
| --- | --- | --- | --- | --- | --- |
| Local inputs supplied | Prepare locally | Required input fails | Retain the blocker. | Local attempt blocked | FR1 |
| Local inputs supplied | Prepare locally | Receipt passes | Retain the local receipt. | Local preparation ready | FR1 |
| Local preparation ready | Submit once | Planned, exact export and publication authority verified | Retain the attempt even when the submission response is lost. | Readback required | FR1 |
| Readback required | Read back | Planned, version, visibility and artefact match | Retain exact destination evidence for the runtime caller. | Publication verified | FR1 |
| Readback required | Read back | Planned, authoritative safe absence and idempotency | Allow a separately authorised repeat of the same request. | Retry eligible | NFR1 |
| Readback required | Read back | Planned, a conflict or uncertainty remains | Block dependent writes and retain the attempt. | Publication held | NFR1 |
| Publication held | Recheck | Planned, read-only evidence available | Reconcile the original attempt without resubmitting. | Readback required | NFR1 |
| Retry eligible | Retry | Planned, same request still authorised | Record the new submission and retain prior evidence. | Readback required | NFR1 |

An interrupted response leaves the remote outcome unknown. Read back the original version. A match verifies publication and an unresolved conflict holds it.

The [publication delivery map](../../stages/s5/s5-publication-state-map.md)
links the local preparation service and target recovery rules. Planned transitions follow the
[workflow policy](../../../../workflow.md#ordered-gates-and-correction-loops).
