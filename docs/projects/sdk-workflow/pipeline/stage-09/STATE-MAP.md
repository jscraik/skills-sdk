# Stage 09 state map · Runtime

One runtime apply or verification attempt is the scope of this map. The host owns the installed files and applied lock. An SDK plan describes intended state. Host apply and recovery transitions are planned.
Arrows show an event and its guard. The [stage algorithm](ALGORITHM.md)
defines the rules and the [next build step](ALGORITHM.md#state-map-and-build-direction).

```mermaid
stateDiagram-v2
    direction TB
    state "Local inputs supplied" as Supplied
    state "Local attempt blocked" as Blocked
    state "Local plan ready" as Planned
    state "Host attempt open" as Attempt
    state "Runtime verified" as Verified
    state "Stopped before mutation" as Stopped
    state "Rollback required" as Rollback
    state "Further writes held" as Held
    state "Previous runtime verified" as Recovered
    Supplied --> Blocked: Plan locally [required input fails]
    Supplied --> Planned: Plan locally [receipt passes]
    Planned --> Attempt: Start host attempt [planned, download, authority and live lock agree]
    Attempt --> Verified: Verify host [planned, all required observations agree]
    Attempt --> Stopped: Stop [planned, absence of mutation confirmed]
    Attempt --> Rollback: Recover [planned, failure follows known mutation]
    Attempt --> Held: Reconcile [planned, mutation or outcome uncertain]
    Rollback --> Recovered: Verify recovery [planned, prior lock and runtime match]
    Rollback --> Held: Verify recovery [planned, recovery failed or remains unverified]
```

| From | Event | Guard | Effect | To | Algorithm rule |
| --- | --- | --- | --- | --- | --- |
| Local inputs supplied | Plan locally | Required input fails | Retain the blocker. | Local attempt blocked | FR1 |
| Local inputs supplied | Plan locally | Receipt passes | Retain the local receipt. | Local plan ready | FR1 |
| Local plan ready | Start host attempt | Planned, download, authority and live lock agree | Apply the intended operation or verify the existing installation. | Host attempt open | FR1 |
| Host attempt open | Verify host | Planned, all required observations agree | Retain the verified installation and runtime evidence. | Runtime verified | FR1 |
| Host attempt open | Stop | Planned, absence of mutation confirmed | Retain the blocker for correction. | Stopped before mutation | FR1 |
| Host attempt open | Recover | Planned, failure follows known mutation | Retain the journal and verify restoration. | Rollback required | NFR1 |
| Host attempt open | Reconcile | Planned, mutation or outcome uncertain | Hold dependent writes while checking the host. | Further writes held | NFR1 |
| Rollback required | Verify recovery | Planned, prior lock and runtime match | Retain recovery proof and the original failure. | Previous runtime verified | NFR1 |
| Rollback required | Verify recovery | Planned, recovery failed or remains unverified | Retain the journal and blocker. | Further writes held | NFR1 |

Failure after a known mutation leads to rollback verification. An uncertain outcome or unverified recovery holds further writes.

The [installation delivery map](../../stages/s5/s5-installation-state-map.md)
links the local planner and target host recovery rules. Planned transitions follow the
[workflow policy](../../../../workflow.md#ordered-gates-and-correction-loops).
