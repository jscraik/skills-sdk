# Stage 08 algorithm · Publication

The caller targets one authorised registry destination and exact version.
This responsibility is tracked in the [S5 delivery slice](../../stages/s5/ALGORITHM.md).

## Functional requirements

| ID | Required behaviour |
| --- | --- |
| FR1 | After authorised submission, require readback of the expected version, private visibility and artefact identity. |

## Non-functional requirements

| ID | Evidence constraint |
| --- | --- |
| NFR1 | Keep uncertain outcomes on hold until authoritative reconciliation permits retry or verifies publication. |

## Input–process–output

| Input | Process | Output |
| --- | --- | --- |
| Local registry preparation, checked export, exact version, destination and authority | Prepare locally, then submit and read back through the planned registry adapter | Local preparation receipt, or planned verified publication, retry eligibility or hold |

## Algorithm

```text
Prepare the exact candidate for the registry. Return on a blocker.
Planned: verify the export and authority, then submit once.
Read back the same version and destination after any submission outcome.
If version, visibility and artefact match, return verified publication.
If absence is authoritative, the prior request cannot commit and a repeat
request is idempotent, return retry eligibility under applicable authority.
Otherwise hold downstream writes and retain the attempt.
```

## Step review

Local preparation consumes supplied evidence. The planned adapter attempts one submission and holds unavailable readback. Request and readback deadlines still need adapter proof.

## Worked case and coverage

The local fixture returns a deterministic bound receipt with publication and mutation flags false. [Fixture evidence](../../../../../tests/test_registry_preparation.py#L129)

The Tessl submission and readback contract still needs proof, including deadlines and recovery after an unavailable response.

## Entry point and handoff

[prepare_private_registry_candidate](../../../../../src/skills_sdk/distribution/private_registry.py#L235) returns the local receipt. The registry adapter owns the planned submit and readback operations.

Pass verified destination evidence to [runtime apply](../stage-09/ALGORITHM.md). Local install planning can run before publication.

## State map and build direction

Use the [stage state map](STATE-MAP.md) for the attempt outcomes and recovery paths.

SDK distribution maintainers own the next build step. Implement authorised exact-version private Tessl submission and readback, including reconciliation after an uncertain response.

**Completion evidence.** Use controlled adapter cases for a match, conflicting readback and safe absence. Live proof needs exact version, private visibility and artefact identity at the destination.
