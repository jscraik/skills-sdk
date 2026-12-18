# SOP-08: Verify an installed release

**Edition:** 0.1 · **Status:** Editorial/source-reviewed draft · **Prepared:** 22 October 2026 · **Revised:** 13 December 2026

**Form:** How-to

## At a glance <a href="#at-a-glance" id="at-a-glance"></a>

Each step and the result it should produce. The [procedure](#procedure) below has the full detail.

1. **Record the target and baseline.** A known subject and recovery starting point.
2. **Check installation prerequisites if needed.** A safe authorised action or a blocked installation.
3. **Install only if requested and supported.** Installation evidence, not activation or task success.
4. **Inspect discovery and invocation separately.** Bounded observations for this host and version.
5. **Check delivered guidance and behaviour only within authority.** Separate delivery and behaviour evidence.
6. **Close against the requested outcome.** No portability claim from one session.

## Purpose and scope

Check a specific release on its intended host. Distinguish installation, discovery, activation, instruction delivery and relevant behaviour.

## Before you start

Have the exact release identity, host/version, authorised verification scope and available baseline evidence. Before any installation or other mutation, also establish installation authority, the previous working state and a supported recovery plan. Behavioural observations must fall within valid task authority and satisfy the applicable evaluation and safe-execution prerequisites; reuse an existing grant within its scope.

## Procedure

1. **Record the target and baseline.** Capture release identity, host/model version, relevant configuration and prior working state without storing secrets. Where consequential, identify the actual endpoint, account and session or stack; a “local” label does not bind them. **Result:** the test subject and recovery starting point are known.
2. **Check installation prerequisites if needed.** If installation or a change is needed, verify the supported route, permissions, dependencies and applicable security evidence. **Result:** a safe authorised action or a blocked installation; read-only verification can continue independently.
3. **Install only if requested and supported.** Read back the installed identity and actual result. **Result:** installation evidence, not automatic activation or task success.
4. **Inspect discovery and invocation separately.** Determine whether the host discovers the skill, exposes it in the relevant catalogue and permits the intended explicit or automatic route. Check the [invocation decision](../author/draft-skill.md#choose-how-each-skill-is-invoked) against the installed release. For explicit-only skills, verify that the skill stays enabled, leaves the automatic catalogue and loads the intended instructions when selected explicitly. Compare fresh sessions on the same host and model with the same catalogue budget. Record each observation separately. Catalogue absence alone cannot establish explicit access. For plugins, inspect the installed icon in the picker and detail view wherever supported. Compare it with the accepted artwork in light and dark themes. Record the host, release, observed size and any fallback, clipping or stale image in the [icon check record](../reference/templates.md#plugin-icon-record). If a view is unavailable, mark that view unverified. **Result:** bounded observations for this host/version.
5. **Check delivered guidance and behaviour only within authority.** Compare the loaded identity, complete body and required references with the intended release, then check the promised action/output if authorised. Record fresh versus warm context conditions where material. **Result:** separate delivery and behaviour evidence.
6. **Close against the requested outcome.** Record unchecked branches, host-specific limits and any required next decision. **Result:** no portability claim based on one session.

## Verify the loaded identity, not only the saved label

Before claiming loaded guidance, selection or enforcement, apply the [identity and delivery checks](../reference/release-runtime-details.md#verify-the-loaded-identity-not-only-the-saved-label) to the actual host/session, including composite and scheduled consumers where relevant.

### Check declared output properties

Before claiming behavioural success, verify the [promised positive outcome and output properties](../reference/release-runtime-details.md#check-declared-output-properties) within the authorised task.

### Dated example: Harvard Referencing 0.1.2

The [retained mismatch example](../reference/release-runtime-details.md#dated-example-harvard-referencing-012) separates successful saved-source verification from unverified fresh-session behaviour.

### Verify a database integration

For a database integration, follow the [host, tool and intended-service checks](../reference/release-runtime-details.md#verify-a-database-integration); keep workspace evidence and target-service evidence separate.

When a completion, limit or recovery claim depends on host behaviour, follow the [runtime checks](../reference/release-runtime-details.md#trace-a-runtime-decision) for the affected path. Distinguish observed behaviour from settings and from what the agent was told.

## Prepare and verify lifecycle recovery

Before mutation or stateful resource reuse, establish the [ownership, cleanup and recovery route](../reference/release-runtime-details.md#prepare-and-verify-lifecycle-recovery); report its actual verification status.

## Registry-to-host identity handoff

For the selected Tessl distribution route, compare the installed candidate with the [exact registry-version readback](../reference/release-runtime-details.md#registry-to-host-identity-handoff) before claiming the handoff succeeded.

## Completion evidence

Retain exact installed release, host/configuration/time, discovery/activation/delivery observations and any authorised behaviour results. Actual target-runtime proof was unverified in the supplied operating map; these steps are conditional guidance.

## Recovery and stop points

Before mutation, classify a failure without claiming rollback ran. After mutation, use only the supported authorised rollback route and verify the previous lock/runtime state. If rollback is unavailable or fails, report the actual state and blocker; do not claim restoration.

## Related guidance

[Principles and requirements](../reference/active-rules.md): R22/R23/R45/R46/R50/R51/R53. [SOP-09](diagnose.md).
