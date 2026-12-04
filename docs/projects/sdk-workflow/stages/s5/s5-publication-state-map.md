# S5 publication state map

This map follows one checked package version at one private registry
destination. The SDK implements **local preparation** today.
`prepare_private_registry_candidate` returns `registry-preparation/v1`
with `prepared` or `blocked`. Both `publication_performed` and
`mutation_performed` are false. The registry owns the published version and
its visibility. An SDK preparation receipt records local evidence about the
candidate, package, manifest and registry identity.

Arrows name an event and its guard in brackets. **Planned** marks target
adapter behaviour. The diagram labels are documentation states for this
process. After a verified publication, the
[installation state map](s5-installation-state-map.md) covers the separate
host attempt.

```mermaid
stateDiagram-v2
    direction TB
    state "Local candidate prepared" as Prepared
    state "Publication attempt recorded" as Submitted
    state "Readback required" as Readback
    state "Retry eligible" as Retry
    state "Publication on hold" as Hold
    state "Publication verified" as Verified
    [*] --> Prepared: Prepare [implemented, receipt prepared]
    Prepared --> Submitted: Submit [planned, explicitly authorised]
    Submitted --> Readback: Record result [planned]
    Readback --> Verified: Read back [planned, match]
    Readback --> Retry: Read back [planned, safe absence]
    Readback --> Hold: Hold [planned, conflict or unknown]
    Hold --> Readback: Recheck [planned, read-only]
    Retry --> Submitted: Retry [planned, authorised and idempotent]
    Verified --> [*]
```

A blocked local preparation ends before this map's starting point. Follow its
typed blocker, correct the responsible input and prepare again. The initial
managed destination is the private Tessl workspace described in the
[registry transition](../../../../workflow.md#registry-transition). Publication
requires separate authority for the destination and exact checked version.

## What readback decides

| Event or result | Required evidence | Next action |
| --- | --- | --- |
| Prepare locally | Retain the package and hardening receipts and the `prepared` registry receipt. Keep the portable and destination export digests distinct and prove which checked candidate produced each. | Submit only when the planned adapter, release gates and explicit publication authority are in place. |
| Submit or lose the response | Record the target, exact version, candidate and submitted artifact identity. A timeout or unavailable response leaves the remote outcome unknown. | Read back the same destination and version before considering a repeat submission. |
| Readback matches | The exact version is present with the expected private visibility and artifact identity. Retain the evidence that ties the remote version to the checked candidate. | Record verified publication and pass the verified version to the separately authorised install route. |
| Readback shows a conflict or is inconclusive | A different artifact, unexpected visibility or unavailable readback leaves publication unresolved. | Stop dependent mutation. Preserve the attempt and use read-only reconciliation. |
| Readback confirms absence | Establish from authoritative readback and the adapter's request guarantees that the earlier attempt cannot still commit. Prove the supported idempotency or duplicate-request protections for the same request. | A retry becomes eligible under the applicable authority. Preserve the original attempt and record any new submission. |

The [local preparation service](../../../../../src/skills_sdk/distribution/private_registry.py)
and its [receipt contract](../../../../../src/skills_sdk/models/registry.py) define what the
SDK can prove today. [Delivery and proof](../../../../workflow.md#delivery-and-proof) owns
the recovery and retry rules. The [stage checklist](../../tasks.md#ordered-checklist)
tracks S5 implementation and proof.
