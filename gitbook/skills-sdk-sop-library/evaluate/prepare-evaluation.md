# SOP-05: Prepare an evaluation

**Edition:** 0.1 · **Status:** Editorial/source-reviewed draft · **Prepared:** 22 October 2026 · **Revised:** 20 December 2026

**Form:** How-to

## At a glance <a href="#at-a-glance" id="at-a-glance"></a>

Each step and the result it should produce. The [procedure](#procedure) below has the full detail.

1. **Define the decision.** A written decision rule, with benefit, forbidden regressions and stopping conditions, dated before results from the planned evaluation exist.
2. **Bind the subjects and inputs.** Candidate, fixtures, criteria and checker each recorded with a revision or digest, the baseline too when the plan has one, and every target model named with its effort.
3. **Choose cases.** A case list that labels each case as task, near miss, valid neighbour or invalid control, with held-out cases stored apart.
4. **Design judging.** Every criterion written as a binary predicate or an anchored scale, with a calibration plan.
5. **Specify execution prerequisites.** Authority, isolation, settings, budget and required evidence each recorded as met, blocked or not run.
6. **Review coverage and scope.** A go or no-go for SOP-06, with the reason for any blocker.

## It's working if <a href="#its-working-if" id="its-working-if"></a>

Signs you can check without reading the procedure:

* The decision rule is dated before results from the planned evaluation exist.
* Every case is labelled, and held-out cases are stored where the run cannot see them.
* Someone else could run the plan without asking what counts as success.

## Purpose and scope <a href="#purpose-and-scope" id="purpose-and-scope"></a>

Prepare a bounded plan for the decision and evidence you need. Ordinary task acceptance does not by itself require a managed comparison. Use SOP-06 when the authorised plan calls for that comparison; applicable gates still govern. Carry valid task authority forward without expanding it or requesting it again.

## Before you start <a href="#before-you-start" id="before-you-start"></a>

Have the candidate, claim, permitted scope and any baseline needed for the comparison. Identify unavailable host/model information rather than filling it from memory. Before freezing the plan, use the applicable [design, formal-check and managed-case details](../reference/evaluation-recovery-details.md#evaluation-design-and-evidence-scope).

## Procedure <a href="#procedure" id="procedure"></a>

1. **Define the decision.** State the outcome, meaningful benefit, forbidden regressions and stopping conditions before the planned evaluation produces results. **Result:** a written decision rule, with benefit, forbidden regressions and stopping conditions, dated before results from the planned evaluation exist.
2. **Bind the subjects and inputs.** Freeze the candidate, any comparison baseline, relevant configuration, fixtures, criteria, required instructions and checker. Record source provenance and constraints in the existing check record. Name each target model and the reasoning effort it runs at, and include at least one case per target model, because a result on one model says nothing about another ([Prove it on both models](../reference/target-models.md#prove-it-on-both-models)). **Result:** candidate, fixtures, criteria and checker each recorded with a revision or digest, the baseline too when the plan has one, and every target model named with its effort.
3. **Choose cases.** Include real task distinctions, genuine near misses, valid neighbours and known invalid controls. For a routing change, pair an ordinary request with a near miss and an explicit call. Hold the catalogue and session conditions steady when comparing names. Keep hidden criteria and claimed held-out cases separate from exposed development examples; label reused or reconstructed cases accurately. Use the [selectable task recipes](../reference/evaluation-recovery-details.md#selectable-task-verification-recipes) when current-state research, session continuation, requested mode or conditional guidance affects the decision. **Result:** a case list that labels each case as task, near miss, valid neighbour or invalid control, with held-out cases stored apart.
4. **Design judging.** Use binary predicates for binary facts and anchored semantic criteria for judgement. Plan calibration against labelled errors, including false passes and false holds. Use the [judging and cost guidance](../reference/evaluation-recovery-details.md#judging-visibility-and-cost-accounting) before a judged or cost comparison; do not invent a universal threshold or assume judge reliability. **Result:** every criterion written as a binary predicate or an anchored scale, with a calibration plan.
5. **Specify execution prerequisites.** Record authority, security/isolation, host/model settings, endpoints, data, budget and required evidence. Static preparation may precede security review; execution cannot skip required review. Give reasons for blocked or not-run prerequisites. **Result:** authority, isolation, settings, budget and required evidence each recorded as met, blocked or not run.
6. **Review coverage and scope.** Check retention and what would make the result inconclusive. Proceed to SOP-06 only when its comparison is authorised and its prerequisites are met; otherwise retain the dependent blocker or finish the requested planning work. **Result:** a go or no-go for SOP-06, with the reason for any blocker.

## Choose the evidence purpose before interpreting results <a href="#choose-the-evidence-purpose-before-interpreting-results" id="choose-the-evidence-purpose-before-interpreting-results"></a>

**Testing an optional instruction.** Compare the current version with one that removes or rewrites a single instruction. Keep all authority, security, privacy, architectural and acceptance requirements in both. Use the same inputs, tools, environment, model and available reasoning settings. Test a model change separately. Record unavailable settings as unknown.

Include the original failure or a labelled reconstruction, a routine success and a nearby case where the instruction should have no effect. For example, remove a repeated reminder about release dates while keeping the rule against inventing facts. Check a missing date, a supplied date and a task with no date requirement.

Decide in advance which outcomes must hold and what improvement matters. Compare correctness, unsupported claims and unnecessary intervention before weighing context use, time or cost. Repeat variable cases where authorised. Retain or restore the instruction if a required outcome regresses. If evidence is inconclusive, preserve the baseline and state what remains unknown. Report any benefit only for the cases tested. Use the existing SOP-06 route for execution.

| Purpose                           | Supported conclusion                                                                               | Does not establish                                                 |
| --------------------------------- | -------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| Structural or deterministic check | The specified invariant passed for these inputs and checker version.                               | Useful behaviour, comprehensive security or general correctness.   |
| Candidate task acceptance         | This candidate met the declared criteria on these tasks.                                           | Improvement over an untested baseline.                             |
| Regression comparison             | No specified regression was observed against the baseline on this suite.                           | Statistical equivalence or general superiority.                    |
| Improvement comparison            | The candidate met a predeclared benefit criterion, with stated uncertainty, costs and regressions. | Benefit outside the tested population, tasks, model or conditions. |
| Intended-host verification        | The identified release was delivered and exercised through the stated host route and checks.       | Automatic selection, other hosts or unexercised branches.          |

Select the evidence that supports the decision; these are not five mandatory stages. Keep outcomes separate, and do not substitute candidate-only acceptance for a required managed comparison. Contract tests remain applicable even when benefit is unmeasured.

Before the relevant checks, follow the [design and counting rules](../reference/evaluation-recovery-details.md#evaluation-design-and-evidence-scope), [formal-check guidance](../reference/evaluation-recovery-details.md#formal-checks) or [managed evaluation contract](../reference/evaluation-recovery-details.md#managed-evaluation-cases). Formal checking is conditional; it is not a mandatory stage.

### Use supplied native calibration where the profile supports it <a href="#use-supplied-native-calibration-where-the-profile-supports-it" id="use-supplied-native-calibration-where-the-profile-supports-it"></a>

For the local native-quality route, follow the [receipt bindings and API instructions](../reference/evaluation-recovery-details.md#supplied-native-calibration) before content review. Missing, failed or mismatched calibration blocks that route.

**Check that success means the task was done.** If the task promises a deliverable, include an observable check for the requested result. Try an empty response, an incomplete response and a valid answer. A test that only excludes the word “placeholder” also accepts silence. A required phrase can test presence but cannot establish usefulness. If silence, abstention or no change is the intended result, verify the expected state and the absence of unwanted effects instead. Keep a narrow negative test labelled with the limited claim it supports.

For an optional execution step, apply the same single-change design using the [comparison guidance](../reference/evaluation-recovery-details.md#compare-an-optional-runtime-component). Examples include an extra reviewer, repeated lookup or forced delegation. Keep mandatory checks in both versions.

## Judging visibility and cost accounting <a href="#judging-visibility-and-cost-accounting" id="judging-visibility-and-cost-accounting"></a>

Before a judged or cost comparison, define assessor access, calibration, blinding, order, counting and limitations using the [applicable design guidance](../reference/evaluation-recovery-details.md#judging-visibility-and-cost-accounting). These techniques apply to the decision and owning contract.

### Fresh-eye review without losing the requirements

For a separately assessed visual task, give the reviewer the actual requirements, applicable exceptions, candidate output and evidence needed to judge them. A shortened brief is suitable only if it preserves every acceptance-relevant constraint. Withhold the builder's rationale, self-assessment and proposed verdict until the reviewer records initial findings; then retain the subsequent response or adjudication separately. Record remaining identity cues and unavailable evidence rather than claiming complete blinding.

This selectively adapts [StageShow's fresh-eye review](../reference/changelog.md#2-november-stageshow-review-and-amendment). It is intended to limit anchoring without hiding what the user asked for. Teaching examples remain separate from claimed held-out cases under the rules above. A fresh-eye acceptance review does not by itself establish calibrated judging, comparative improvement or release approval.

## Dated example: a ceiling is not measured improvement <a href="#dated-example-a-ceiling-is-not-measured-improvement" id="dated-example-a-ceiling-is-not-measured-improvement"></a>

The [retained ceiling example](../reference/evaluation-recovery-details.md#dated-example-a-ceiling-is-not-measured-improvement) illustrates bounded regression evidence without measured improvement.

## Completion evidence <a href="#completion-evidence" id="completion-evidence"></a>

Retain candidate bindings, cases, criteria, calibration plan, budgets and allowed actions. Declared coverage and supplied offline fixtures do not establish live judge quality.

## Recovery and stop points <a href="#recovery-and-stop-points" id="recovery-and-stop-points"></a>

Resolve missing inputs needed for the selected decision, including a baseline for a comparison, before dependent design. Revise criteria that cannot distinguish outcomes. Execution needs the applicable authority, isolation, capability and budget. Under the [evaluation authority guidance](../reference/status-evidence.md), reuse valid authority and request a decision only for a material scope change or unresolved prerequisite.

## Related guidance <a href="#related-guidance" id="related-guidance"></a>

[Principles and requirements](../reference/active-rules.md): R5/R23/R25/R34/R37/R49/R52. [SOP-06](run-evaluation.md) covers authorised execution.

Use the [check record](../reference/templates.md) and [status/evidence legend](../reference/status-evidence.md). For a Jamie-owned, SDK-managed plugin and its skills, the [default roles](../reference/decision-authority.md#default-roles-for-jamie-owned-plugins) apply: the author does the work and keeps the evidence with the candidate, and Jamie approves. For other packages, operational doer, approving reviewer and evidence keeper remain **UNASSIGNED** unless an attributable task-specific decision supplies them. Documentation maintenance is separate: the [authority record](../reference/decision-authority.md) records Jnr as SOP maintainer, Codey, Skillify, Grumps and Red Team as reviewers, and Jamie's retained approval decisions. Reviewing does not confer implementation ownership or approval power.
