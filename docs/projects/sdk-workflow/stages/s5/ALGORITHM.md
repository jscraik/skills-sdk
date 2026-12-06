# Stage 5 algorithm · Publication and installation

The caller prepares a checked plugin and plans delivery for a specific
destination and host. Build, hardening, deterministic ZIP emission, registry
preparation and install planning are local operations. The managed publish,
readback and host apply sequence is planned.

## Functional requirements

| ID | Required behaviour |
| --- | --- |
| FR1 | Bind local preparation and the archive to the checked candidate and its complete resources and modes. Before publication, verify the destination export and applicable final release evidence. |
| FR2 | Publish only with authority for the exact version and destination. Verify the resulting version, private visibility and artifact identity by readback. |
| FR3 | After an uncertain submission, reconcile the same target. Retry only after authoritative absence, proof that the earlier attempt cannot commit and supported idempotency. |
| FR4 | Require separate host apply authority and exact download and lock evidence. Verify installation, discovery, activation and runtime behaviour. If failure follows mutation, verify recovery of the previous lock and runtime before further writes. |

## Non-functional requirements

| ID | Constraint and verification |
| --- | --- |
| NFR1 | Local preparation and planning must report no registry or host mutation. Verify receipt flags and run these operations with no live service. |
| NFR2 | Preserve distinct portable and destination artifact digests and reconcile partial failure before dependent writes. Verify by archive round-trip and controlled interruption cases. |

## Input–process–output

| Input | Process | Output |
| --- | --- | --- |
| Candidate source, hardening evidence, manifest and registry identity | Build and harden locally. Emit and verify the archive and prepare the registry receipt. The managed export and final scan join remains open. | Archive bytes and local receipts, or a blocker. |
| Checked export, exact destination and version, authority | Planned submission and authoritative readback. | Verified publication, retry eligibility or hold. |
| Package and preparation receipts, target and supplied current lock | Compute an install plan. Applying it also requires verified download and live host authority. | `install-plan/v1`, then planned host verification, recovery or hold. |

## Algorithm

```text
A  Build and harden the candidate. Emit and verify the archive from the bound source.
   Prepare the registry receipt. Return on a blocker.
B  Planned: check export binding, applicable release proof and publication authority.
   Submit once and read back the same destination and version.
   If version, visibility and artifact match, retain verified publication.
   If readback proves safe absence and retry guarantees hold, return retry eligible.
   Otherwise hold and prevent dependent writes.
C  Plan install, update or no_change from supplied receipts and lock.
   Return on a blocked plan.
D  Planned: verify download, host authority and live lock. Apply or verify no_change.
   If required host observations pass, return verified installation.
   If failure happened before mutation, stop with the blocker.
   If mutation is uncertain, hold for reconciliation.
   If failure followed mutation, record rollback and verify the prior lock and runtime.
   Hold further writes if recovery remains unverified.
```

The [publication map](s5-publication-state-map.md) and
[installation map](s5-installation-state-map.md) show the separate attempts.
The locally computed install plan can exist before publication.

## Step review

| Step | Progress and unavailable inputs | Silence |
| --- | --- | --- |
| A | Local capture and archive checks run in a finite sequence. Invalid or missing required evidence blocks. | Stalled filesystem access has no documented wall-clock bound here. |
| B | Planned operator and registry adapter make one submission per attempt. Unresolved readback holds the version. | Request and readback deadlines require an adapter contract. |
| C | Local planner evaluates supplied receipts, target and lock once. Invalid input blocks. | No external service is needed for the planning calculation. |
| D | Planned host adapter applies once and checks the resulting state. Preserve the previous working installation until verification. | Host timeout and reconciliation behaviour after a lost response remain open. |

## Worked cases and coverage

| Case and requirements | Expected outcome | Evidence |
| --- | --- | --- |
| Matching hardened archive · FR1, NFR2 | The synthetic plugin round-trips through archive verification. | [Fixture](../../../../../tests/test_plugin_archive_emission.py#L20) |
| Valid local registry preparation · FR1, NFR1 | Deterministic preparation binds the inputs and reports no publication or mutation. | [Fixture](../../../../../tests/test_registry_preparation.py#L129) |
| Submission response lost · FR2, FR3, NFR2 | Matching private version and artifact close publication. Conflict or unclear readback holds the version. | Planned adapter case. |
| Host fails after mutation · FR4, NFR2 | Verify restoration of the prior lock and runtime, or block further writes. | Planned host case. |

See the [resume point](../../tasks.md#proof-lanes-and-resume-point) for the
archive and live verification work.
