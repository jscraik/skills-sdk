# SOP-08: Verify an installed release

**Edition:** 0.1 · **Status:** Editorial/source-reviewed draft · **Prepared:** 22 October 2026 · **Revised:** 18 December 2026

**Form:** How-to

## At a glance <a href="#at-a-glance" id="at-a-glance"></a>

Each step and the result it should produce. The [procedure](#procedure) below has the full detail.

1. **Record the target and baseline.** The target host and version, candidate revision and recovery baseline recorded.
2. **Check installation prerequisites if needed.** The installation recorded as allowed with its recovery plan, or as blocked.
3. **Install only if requested and supported.** An installation record naming the host, version and candidate, or a recorded decision not to install.
4. **Inspect discovery and invocation separately.** Discovery and invocation recorded as separate observations for this host and version.
5. **Check delivered guidance and behaviour only within authority.** Delivery and behaviour recorded as separate observations.
6. **Close against the requested outcome.** A result stated for the requested outcome on this host only.

## It's working if <a href="#its-working-if" id="its-working-if"></a>

Signs you can check without reading the procedure:

* The record names the host, its version and the candidate revision it observed.
* Discovery, invocation, delivery and behaviour each have their own observation.
* The conclusion names one host and does not claim portability.

## Purpose and scope

Check a specific release on its intended host. Distinguish installation, discovery, activation, instruction delivery and relevant behaviour.

## Before you start

Have the exact release identity, host/version, authorised verification scope and available baseline evidence. Before any installation or other mutation, also establish installation authority, the previous working state and a supported recovery plan. Behavioural observations must fall within valid task authority and satisfy the applicable evaluation and safe-execution prerequisites; reuse an existing grant within its scope.

## Procedure

1. **Record the target and baseline.** Capture release identity, host/model version, relevant configuration and prior working state without storing secrets. Where consequential, identify the actual endpoint, account and session or stack; a “local” label does not bind them. **Result:** the target host and version, candidate revision and recovery baseline recorded.
2. **Check installation prerequisites if needed.** If installation or a change is needed, verify the supported route, permissions, dependencies and applicable security evidence. **Result:** the installation recorded as allowed with its recovery plan, or as blocked.
3. **Install only if requested and supported.** Read back the installed identity and actual result. **Result:** an installation record naming the host, version and candidate, or a recorded decision not to install.
4. **Inspect discovery and invocation separately.** Determine whether the host discovers the skill, exposes it in the relevant catalogue and permits the intended explicit or automatic route. Check the [invocation decision](../author/draft-skill.md#choose-how-each-skill-is-invoked) against the installed release. For explicit-only skills, verify that the skill stays enabled, leaves the automatic catalogue and loads the intended instructions when selected explicitly. Compare fresh sessions on the same host and model with the same catalogue budget. Record each observation separately. Catalogue absence alone cannot establish explicit access. For plugins, inspect the installed icon in the picker and detail view wherever supported. Compare it with the accepted artwork in light and dark themes. Record the host, release, observed size and any fallback, clipping or stale image in the [icon check record](../reference/templates.md#plugin-icon-record). If a view is unavailable, mark that view unverified. **Result:** discovery and invocation recorded as separate observations for this host and version.
5. **Check delivered guidance and behaviour only within authority.** Compare the loaded identity, complete body and required references with the intended release, then check the promised action/output if authorised. Record fresh versus warm context conditions where material. **Result:** delivery and behaviour recorded as separate observations.
6. **Close against the requested outcome.** Record unchecked branches, host-specific limits and any required next decision. **Result:** a result stated for the requested outcome on this host only.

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
