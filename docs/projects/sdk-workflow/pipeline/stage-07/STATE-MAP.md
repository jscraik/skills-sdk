# Stage 07 state map · Staging

One staging attempt for the checked candidate is the scope of this map. The SDK owns local build and archive evidence. Managed readiness also requires the destination and final evidence checks.
Arrows show an event and its guard. The [stage algorithm](ALGORITHM.md)
defines the rules and the [next build step](ALGORITHM.md#state-map-and-build-direction).

```mermaid
stateDiagram-v2
    direction TB
    state "Candidate captured" as Captured
    state "Local staging blocked" as Blocked
    state "Local archive verified" as Verified
    state "Release evidence held" as Held
    state "Managed staging ready" as Ready
    Captured --> Blocked: Prepare archive [local check fails]
    Captured --> Verified: Prepare and verify archive [resource and mode evidence agrees]
    Verified --> Held: Assess release evidence [planned, selection or required release evidence unresolved]
    Verified --> Ready: Assess release evidence [planned, selected candidate and applicable evidence agree]
```

| From | Event | Guard | Effect | To | Algorithm rule |
| --- | --- | --- | --- | --- | --- |
| Candidate captured | Prepare archive | Local check fails | Retain the blocker and refresh the affected input before another attempt. | Local staging blocked | FR1 |
| Candidate captured | Prepare and verify archive | Resource and mode evidence agrees | Retain the checked archive evidence. | Local archive verified | FR1 |
| Local archive verified | Assess release evidence | Planned, selection or required release evidence unresolved | Hold publication and retain the missing gate. | Release evidence held | FR1, NFR1 |
| Local archive verified | Assess release evidence | Planned, selected candidate and applicable evidence agree | Hand off the bound artefact and evidence for publication review. | Managed staging ready | FR1, NFR1 |

Local archive verification preserves the captured resources and modes. The managed handoff still depends on the applicable export and final release proof.

The [archive fixture](../../../../../tests/test_plugin_archive_emission.py#L20)
checks a synthetic whole-plugin round-trip. Planned transitions follow the
[workflow policy](../../../../workflow.md#ordered-gates-and-correction-loops).
