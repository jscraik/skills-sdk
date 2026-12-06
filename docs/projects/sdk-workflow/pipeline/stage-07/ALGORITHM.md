# Stage 07 algorithm · Staging

The caller prepares a portable artefact and binds the required release evidence.
This responsibility is tracked in the [S5 delivery slice](../../stages/s5/ALGORITHM.md).

## Functional requirements

| ID | Required behaviour |
| --- | --- |
| FR1 | Bind build, hardening and archive verification to the same checked candidate, including resources and modes. |

## Non-functional requirements

| ID | Evidence constraint |
| --- | --- |
| NFR1 | Keep portable and destination export digests distinct and preserve the relationship between them. |

## Input–process–output

| Input | Process | Output |
| --- | --- | --- |
| Checked plugin, complete capture and applicable hardening evidence | Build, harden, emit and verify the archive. Join destination and release evidence where supported | Checked archive evidence or a blocker |

## Algorithm

```text
Build and harden the captured candidate. Stop on a blocker.
Emit the deterministic ZIP. Verify archive resources, modes and round-trip evidence.
For managed staging, require a selected release candidate, applicable
prior evidence, destination export binding and final release evidence.
Hold publication when the required evidence is absent or inconsistent.
```

## Step review

The packaging services process the captured manifest and stop on mismatch. The planned release reviewer holds incomplete evidence. Stalled filesystem access and external final evidence need separate stopping or hold behaviour.

## Worked case and coverage

A synthetic plugin with matching build and hardening evidence round-trips through archive verification. [Fixture evidence](../../../../../tests/test_plugin_archive_emission.py#L20)

Destination export binding and the final release gate still need joined proof. The local capture has no verified wall-clock bound.

## Entry point and handoff

The [packaging API](../../../../../src/skills_sdk/packaging/manifest.py#L304) provides build, hardening, archive emission and verification.

Pass the staged candidate to [publication review](../stage-08/ALGORITHM.md) once the required export and final release evidence agree.

## State map and build direction

Use the [stage state map](STATE-MAP.md) for the attempt outcomes and recovery paths.

SDK packaging maintainers own the next build step. Join archive verification, destination export binding and applicable final release evidence to the same checked candidate.

**Completion evidence.** Round-trip a complete archive, verify portable and destination digests and reject a changed resource or mode before release preparation completes.
