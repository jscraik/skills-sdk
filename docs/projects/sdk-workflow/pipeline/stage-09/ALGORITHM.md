# Stage 09 algorithm · Runtime

The caller plans installation for the exact checked version and selected host.
This responsibility is tracked in the [S5 delivery slice](../../stages/s5/ALGORITHM.md).

## Functional requirements

| ID | Required behaviour |
| --- | --- |
| FR1 | Verify the download, live lock and host authority before applying. Verify installation, discovery, activation and runtime behaviour afterwards. |

## Non-functional requirements

| ID | Evidence constraint |
| --- | --- |
| NFR1 | After mutation failure, require verified recovery of the prior lock and runtime before further writes. |

## Input–process–output

| Input | Process | Output |
| --- | --- | --- |
| Package and preparation receipts, exact version, target and supplied current lock | Plan locally, then verify and apply through the planned host adapter | Local plan, or planned verified runtime, recovery or hold |

## Algorithm

```text
Plan install, update or no_change. Stop if the plan is blocked.
Planned: verify exact download, authority and live lock. Apply or verify no_change.
If host and runtime observations pass, retain verified installation.
On failure, stop if absence of mutation is confirmed.
If mutation is uncertain, hold further writes while reconciling the host.
If failure follows confirmed mutation, roll back and verify the previous lock
and runtime. Hold further writes if recovery remains unverified.
```

## Step review

The planner evaluates supplied inputs once. The planned host adapter applies once and holds uncertain outcomes. A host request deadline and reconciliation mechanism remain open.

## Worked case and coverage

Local planning calculates intended state without mutating the host. [Fixture evidence](../../../../../tests/test_installation_planning.py)

Live host apply, activation and rollback still need proof. Host timeouts and uncertain-state reconciliation require adapter evidence.

## Entry point and handoff

[plan_runtime_install](../../../../../src/skills_sdk/lifecycle/planning.py#L143) computes the local plan. The host owns applied files and the runtime lock.

Retain host failure or recovery evidence for [regression and consumer transition](../../stages/s6/ALGORITHM.md) where applicable.

## State map and build direction

Use the [stage state map](STATE-MAP.md) for the attempt outcomes and recovery paths.

SDK runtime integration maintainers own the next build step. Implement host apply, observation and rollback for a supported runtime under separate host authority.

**Completion evidence.** Exercise install, no change and mutation failure. Verify the selected runtime on success and the prior lock and runtime after recovery.
