# S5 installation state map

This map follows one install or update attempt for an exact checked version
and one runtime target. The SDK implements **local install planning** today.
`plan_runtime_install` returns `install-plan/v1` with `planned` or
`blocked` and `mutation_performed: false`. A planned operation can be
`install`, `update` or `no_change`. The host owns files and the applied
lock. SDK models validate adapter-supplied observations of that state.

Arrows name an event and its guard in brackets. **Planned** marks target
adapter behaviour. The `planned` operation can be composed locally before
publication. Applying it requires the exact version from the
[publication state map](s5-publication-state-map.md), verified download
evidence and separate authority for the chosen host.

```mermaid
stateDiagram-v2
    direction TB
    state "Local install plan available" as Planned
    state "Host attempt open" as Attempt
    state "Installation verified" as Verified
    state "Stopped before mutation" as Stopped
    state "Rollback required" as Rollback
    state "Previous runtime verified" as Recovered
    state "Dependent mutation blocked" as Hold
    [*] --> Planned: Plan [implemented, plan status planned]
    Planned --> Attempt: Begin [planned, version and host authority verified]
    Attempt --> Verified: Verify [planned, required host evidence passed]
    Attempt --> Stopped: Stop [planned, failure before mutation confirmed]
    Attempt --> Rollback: Recover [planned, failure after mutation]
    Attempt --> Hold: Stop [planned, mutation or outcome uncertain]
    Rollback --> Recovered: Verify recovery [planned, previous lock and runtime proved]
    Rollback --> Hold: Stop [planned, rollback failed or remains unverified]
    Verified --> [*]
    Stopped --> [*]
    Recovered --> [*]
    Hold --> [*]
```

The host attempt groups the future apply and observation steps in one state.
It has separate evidence for installation, discovery, activation and actual
runtime behaviour. The SDK's narrower [existing-copy maintenance](../../../../runtime-copy-integration.md)
can repair an entrypoint under its own contract. Package installation and
rollback still require the planned host integration.

## Apply, verify and recover

| Event or result | Required evidence | Next action |
| --- | --- | --- |
| Plan locally | Bind the package and preparation receipts, the target and the supplied current lock. Retain the current lock digest as the rollback identity. | Correct a blocked plan locally. A passing plan describes intended state. |
| Start the host attempt | Verify the downloaded bytes from the selected checked version, confirm host authority, and reconcile the live target with the expected lock before applying. Preserve the previous working installation until the replacement is verified. | For `install` or `update`, record application against the plan. For `no_change`, verify the existing installation without claiming a mutation. |
| Verify the installed version | Bind installation, discovery, activation and runtime observations to the selected candidate, version and target. | Close the installation lane only once the required host evidence passes. |
| Fail before mutation | The host evidence establishes that the attempt made no runtime changes. | Stop and correct the responsible gate. Record the failure without a rollback claim. |
| Fail after mutation | Retain the candidate-bound installation result and rollback journal. Record the rollback outcome and verify the previous lock digest and previous runtime. | A verified recovery allows correction and a fresh attempt. It closes recovery, with the original installation failure retained. |
| Mutation uncertain, or rollback failed or unverified | Preserve the attempted action, lock and host observations, journal and typed blocker where available. | Block dependent writes. Reconcile the host and lock before any further apply. |

The [planner](../../../../../src/skills_sdk/lifecycle/planning.py) and
[install-plan contract](../../../../../src/skills_sdk/models/lifecycle.py) define local
planning. [Installation and rollback models](../../../../../src/skills_sdk/models/runtime_installation.py)
and [runtime observation models](../../../../../src/skills_sdk/models/runtime_observation.py)
define the evidence a future adapter supplies. The
[delivery workflow](../../../../workflow.md#delivery-and-proof) owns the recovery rules.
The [stage checklist](../../tasks.md#ordered-checklist) tracks
S5 implementation and proof.
