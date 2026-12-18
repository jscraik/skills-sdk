# SOP-09: Diagnose a failed stage

**Edition:** 0.1 · **Status:** Editorial/source-reviewed draft · **Prepared:** 22 October 2026 · **Revised:** 12 December 2026

**Form:** How-to

## At a glance <a href="#at-a-glance" id="at-a-glance"></a>

Each step and the result it should produce. The [procedure](#procedure) below has the full detail.

1. **Classify the symptom.** The failing stage named: discovery, selection, delivered guidance, tool use or checker.
2. **Inspect action and result.** Observations and inferred causes recorded in separate lists.
3. **Inspect misleading checks.** Each finding labelled as candidate violation, checker failure, unsupported check or heuristic warning.
4. **Choose the smallest diagnostic.** A diagnostic chosen and recorded, with every untested cause kept as a hypothesis.
5. **Repair the owning defect when authorised.** The repaired component (candidate or checker) and its new revision recorded, the candidate identity kept when the candidate is unchanged, and dependent evidence marked stale.
6. **Recheck affected claims and close.** Each affected claim rechecked or marked stale, with the next evidence needed named.

## It's working if <a href="#its-working-if" id="its-working-if"></a>

Signs you can check without reading the procedure:

* The failing stage is named before any fix is written.
* Untested causes stay labelled as hypotheses in the record.
* A recovery claim covers only what the repair was rechecked against.

## Purpose and scope

Locate the observed failure before changing instructions, permissions or tooling. Use static investigation and proportionate verification within the authorised task; apply the execution prerequisites to checks that need them.

## Before you start

Have the exact symptom, candidate identity, relevant host/configuration and available evidence. Preserve the last reliable state. Do not treat an error message as a confirmed root cause.

If a package check blocks, use [Fix a blocked SDK validation](../start/fix-blocked-validation.md) to identify the failure and rerun the check.

## Procedure

1. **Classify the symptom.** For a missing catalogue entry, inspect discovery, eligibility and list limits. For wrong selection, inspect the prompt, description and near misses. For incomplete guidance, inspect delivered content and required reads. **Result:** the failing stage named: discovery, selection, delivered guidance, tool use or checker.
2. **Inspect action and result.** Compare delivered instructions, constraints and artefact. For tool failure, inspect inputs, errors, dependencies, permissions and side effects. In composed workflows, compare producer output and identity with what the consumer received, including skipped prerequisites and stale inputs. Separate observations from inferred causes. **Result:** observations and inferred causes recorded in separate lists.
3. **Inspect misleading checks.** Examine checker assumptions and coverage. Distinguish candidate violations, parser/dependency failures, unsupported checks and heuristic warnings. Inspect saved artefacts and performed checks before accepting completion; an unresolved mandatory gate blocks only its dependent action. **Result:** each finding labelled as candidate violation, checker failure, unsupported check or heuristic warning.
4. **Choose the smallest diagnostic.** Prefer safe source/configuration comparison and continue static diagnosis when reproduction is unavailable. Retain hypotheses as hypotheses. Executable checks need current authority and verified isolation; behavioural cases need their evaluation grant. **Result:** a diagnostic chosen and recorded, with every untested cause kept as a hypothesis.
5. **Repair the owning defect when authorised.** Preserve unrelated work and guards. Record which component was repaired, the candidate or the checker, with its new revision, and the stale dependent evidence. When only the checker changed, keep the candidate identity. Use the [correction procedure](../reference/evaluation-recovery-details.md#improve-from-observed-results) before changing guidance or a checker. **Result:** the repaired component (candidate or checker) and its new revision recorded, the candidate identity kept when the candidate is unchanged, and dependent evidence marked stale.
6. **Recheck affected claims and close.** Preserve [run and repair lineage](run-evaluation.md#preserve-first-runs-and-repair-lineage). A reduced fixture closes only its exercised scope; apply the [original-task rules](diagnose.md#return-from-the-reproducer-to-the-original-task) before claiming recovery. Retain unknowns, consequential omissions and the specific next evidence needed. **Result:** each affected claim rechecked or marked stale, with the next evidence needed named.

Locate the first divergence between the expected and observed paths. Check the instruction, model response, execution loop, environment and evaluator separately where relevant. Use the [runtime checks](../reference/release-runtime-details.md#trace-a-runtime-decision) to distinguish lost output from incomplete work. Preserve competing explanations when evidence is insufficient.

## Improve from observed results

When guidance or a checker needs correction, follow the [failure-to-adoption procedure](../reference/evaluation-recovery-details.md#improve-from-observed-results); repeated failure alone does not establish a cause. Inspect existing checks before adding another rule.

For maintained verification, follow the [per-property restoration and sync rules](../reference/evaluation-recovery-details.md#maintained-verification-and-restoration). Restoration removes the deliberate control mutation. Retain genuine baseline failures; advance a successful-sync marker only after that property's agreed scope passes.

## Return from the reproducer to the original task

Before claiming the original task repaired, return to its unchanged input and requested scope through an authorised supported route, unless the user changes that scope. If it cannot be rerun, report only the narrower repair and leave full-task verification blocked or not run.

Follow the [fixture and original-task rules](../reference/evaluation-recovery-details.md#original-task-and-diagnostic-fixtures) before reducing inputs, choosing an alternative profile or normalising a visual comparison. Record every omission or substitution and both original and derived identities; a fixture pass does not establish complete-repository support.

### Worked example: a visual repair

**Fictional teaching example, not an executed test.** A brief requires a confirmation message to remain readable at a named narrow width. A captured final state shows that message clipped. Apply the existing diagnosis route as follows:

**Frame or state → fault → smallest fix → affected recheck.** Identify the candidate, viewport and exact captured state; locate the clipped required text and its consequence; correct the compact layout; then recapture that same state and any affected transition or wider layout. Retain the first frame and repaired candidate separately. Hiding the message or omitting the failing state would not meet the brief.

A still supports only the visible-state finding. Motion, interaction and reduced-motion claims need their own relevant observations; missing frames remain unchecked. This adapts StageShow's symptom-to-remedy approach without adopting its visual preferences as universal requirements. Use the [optional visual detail in the existing check record](../reference/templates.md#optional-visual-rehearsal-detail) when useful.

### Dated example: Isometric Atlas 0.14.0 to 0.15.0

See the [retained Atlas recovery example](../reference/evaluation-recovery-details.md#dated-example-isometric-atlas-0.14.0-to-0.15.0) for reduced-scope diagnosis, a distinct large-project route and a harness-only visual correction.

### Recover from a Stage 1 or Stage 2 blocker

For these SDK routes, use the [attempt, deadline, handoff and fresh-capture recovery steps](../reference/evaluation-recovery-details.md#recover-from-a-stage-1-or-stage-2-blocker) before retrying. After a submission exception, inspect queued work before releasing its reservation.

### Dated example: 7 December 2026 validator and formal-check qualification

See the [retained PR Shepherd and StageOneCaller qualification](../reference/evaluation-recovery-details.md#dated-example-7-december-2026-validator-and-formal-check-qualification), including the unresolved lifetime counterexample and the bounded synthetic-fixture results.

## Communicate the finding and preserve lifecycle decisions

Size updates to the operator's decision: report supported progress, actual blockers and material uncertainty without redundant narration. Where useful, identify which guidance changed the proposed correction, but verify the decision rather than treating a citation as proof of influence. These are R38/R39 application points, not a mandatory influence ledger.

After a change affecting a released artefact, hand version, monitoring-trigger, deprecation or retirement questions to [SOP-10](manage-lifecycle.md). Repeated failures do not appoint an owner or authorise monitoring or evaluation outside the existing task scope.

## Completion evidence

Record symptom, actual versus expected state, evidence, confirmed or possible cause, action taken and remaining gap. A warm/fresh difference needs host/context details; one successful session does not establish portability.

## Recovery and stop points

Do not blindly retry failed executable checks, reinstall, widen permissions or switch environments. Reconcile uncertain state first. If no supported repair exists, retain the observed defect and ask for the missing decision or capability. Continue independent authorised work.

## Related guidance

[Principles and requirements](../reference/active-rules.md): R5/R19/R23/R32/R33/R38/R39/R42/R45/R46/R48/R49. [SOP-02](../author/update-plugin.md); [SOP-03](../author/check-package.md).

Use the [check record](../reference/templates.md) and [status/evidence legend](../reference/status-evidence.md). For a Jamie-owned, SDK-managed plugin and its skills, the [default roles](../reference/decision-authority.md#default-roles-for-jamie-owned-plugins) apply: the author does the work and keeps the evidence with the candidate, and Jamie approves. For other packages, operational doer, approving reviewer and evidence keeper remain **UNASSIGNED** unless an attributable task-specific decision supplies them. Documentation maintenance is separate: the [authority record](../reference/decision-authority.md) records Jnr as SOP maintainer, Codey, Skillify, Grumps and Red Team as reviewers, and Jamie's retained approval decisions. Reviewing does not confer implementation ownership or approval power.
