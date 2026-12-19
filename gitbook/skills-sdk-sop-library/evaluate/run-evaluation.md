# SOP-06: Run an authorised evaluation

**Edition:** 0.1 · **Status:** Editorial/source-reviewed draft · **Prepared:** 22 October 2026 · **Revised:** 18 December 2026

**Form:** How-to

## At a glance <a href="#at-a-glance" id="at-a-glance"></a>

Each step and the result it should produce. The [procedure](#procedure) below has the full detail.

1. **Check authority and prerequisites.** Authority and every prerequisite recorded as met, or the run recorded as blocked.
2. **Verify bindings and settings.** Digests, model identity, configuration, tool versions and run time recorded for both sides.
3. **Run the authorised local comparison.** Outputs, errors, costs and regressions recorded for every matched case.
4. **Decide from declared criteria.** A decision against the declared rule, with raw judgements and every outcome kept.
5. **Use the cloud branch only where required and authorised.** A cloud comparison from the frozen local baseline; a recorded reason it was not needed; or, when it is required but a prerequisite is unmet, such as authority or remaining budget, the comparison recorded as blocked with that reason.
6. **Close with bounded claims.** A report giving denominators, variability, costs, regressions and omissions, bound to exact versions.

## It's working if <a href="#its-working-if" id="its-working-if"></a>

Signs you can check without reading the procedure:

* Both sides of the comparison have recorded digests and settings.
* Rejected, inconclusive and unchanged outcomes appear in the report alongside the winners.
* The report gives denominators and costs, not only a headline score.

## Purpose and scope

Run the authorised comparison prepared in SOP-05, using matched observations and its applicable prerequisites. This route does not make comparative or cloud evaluation mandatory for every plugin. Carry valid authority forward within scope; planning completion alone does not require another approval.

## Before you start

Have an approved comparison plan, frozen variants, calibrated judging evidence, authorised budget and a verified safe environment. Confirm endpoints and data for provider calls; candidate-controlled code remains subject to isolation. Before delegated work or shared-resource use, apply the [delegation rules](../reference/evaluation-recovery-details.md#delegated-evaluations) and [resource-lifetime rules](run-evaluation.md#shared-state-and-resource-lifetime) where relevant.

## Procedure

1. **Check authority and prerequisites.** Check scope, safety, capability, calibration and budget. Reuse valid authority; readiness labels and handoffs cannot expand it. Record dependent blockers and continue independent authorised work. **Result:** authority and every prerequisite recorded as met, or the run recorded as blocked.
2. **Verify bindings and settings.** Record candidate/baseline digests, model identity, configuration, tools, versions and time. Bind fixtures, criteria, required references and checker inputs. Include relevant staged, unstaged and untracked changes in the existing record; do not claim controls the adapter cannot apply. **Result:** digests, model identity, configuration, tool versions and run time recorded for both sides.
3. **Run the authorised local comparison.** Use the verified owning route with matched cases and same-model controls. Record outputs, errors, costs and regressions. Controlled/offline proof remains distinct from live lift. **Result:** outputs, errors, costs and regressions recorded for every matched case.
4. **Decide from declared criteria.** Preserve raw judgements and adjudications, including unchanged, rejected, inconclusive and not-selected outcomes. A low score does not automatically require rewriting. **Result:** a decision against the declared rule, with raw judgements and every outcome kept.
5. **Use the cloud branch only where required and authorised.** Take the qualifying frozen local selection as baseline with same-cloud-model controls. Preserve supported, origin-verified provider-managed exemptions. Comparing local and cloud scores does not measure skill lift. **Result:** a cloud comparison from the frozen local baseline; a recorded reason it was not needed; or, when it is required but a prerequisite is unmet, such as authority or remaining budget, the comparison recorded as blocked with that reason.
6. **Close with bounded claims.** Report denominators, variability, costs, regressions, omissions and plausible alternative explanations. Bind the selection or uncertainty to the exact versions. **Result:** a report giving denominators, variability, costs, regressions and omissions, bound to exact versions.

## Record the planned measurement boundaries

Apply the planned [measurement boundaries](../reference/evaluation-recovery-details.md#measurement-boundaries): preserve required arm/order data, raw outputs, usage records, departures and limits. For delegated work, follow the [role, eligibility, integration and result-propagation rules](../reference/evaluation-recovery-details.md#delegated-evaluations) before workers begin.

### Shared state and resource lifetime

Before shared-state reuse, ownership transfer or concurrent submission, follow the [resource-lifetime rules](../reference/evaluation-recovery-details.md#shared-state-and-resource-lifetime). An exception may occur after enqueue. Release a reservation only when its owning work is known not to exist or has reached the supported completion boundary; inspect partial effects before retry or cleanup.

When testing runtime efficiency, use the agreed [comparison guidance](../reference/evaluation-recovery-details.md#compare-an-optional-runtime-component). Report the cost of unsuccessful attempts as well as successful ones. If the host omits usage or stop reasons, identify the affected comparison as incomplete.

## Preserve first runs and repair lineage

Before diagnosis or repair, preserve first outputs, errors, judgements and candidate/input/criterion/checker identities. Record: original candidate/run/result → observed defect → corrected candidate and changed criteria → affected-check rationale → actual rerun → scope not rerun. Do not silently replace failures or combine partial reruns into a complete final-candidate run.

Use the [result-preservation rules](../reference/evaluation-recovery-details.md#repair-lineage-and-result-preservation) before changing expectations, filtering output, handling cleanup or deciding from a tie. Retain the primary outcome and material cleanup failures separately.

### Dated example: Hemmingway 0.2.0

See the [retained Hemmingway repair example](../reference/evaluation-recovery-details.md#dated-example-hemmingway-0.2.0) for a targeted rerun whose scope remains separate from the earlier full run.

## Completion evidence

Keep observed outputs and check records separate from supplied results or inference. A tied comparison does not establish equivalence. A structural or calibration pass does not prove that the real provider honoured every setting.

## Recovery and stop points

Stop on scope mismatch, unexpected real data, unsafe behaviour or budget limits. Inspect partial state and failed calls before retrying. If capability or isolation is unavailable, retain static findings and block the dependent run. Corrected candidates invalidate affected earlier evidence.

## Related guidance

[Principles and requirements](../reference/active-rules.md): R23/R25/R34/R37/R42/R47/R48/R49/R52. [SOP-05](prepare-evaluation.md); [SOP-07](stage-release.md).

Use the [check record](../reference/templates.md) and [status/evidence legend](../reference/status-evidence.md). For a Jamie-owned, SDK-managed plugin and its skills, the [default roles](../reference/decision-authority.md#default-roles-for-jamie-owned-plugins) apply: the author does the work and keeps the evidence with the candidate, and Jamie approves. For other packages, operational doer, approving reviewer and evidence keeper remain **UNASSIGNED** unless an attributable task-specific decision supplies them. Documentation maintenance is separate: the [authority record](../reference/decision-authority.md) records Jnr as SOP maintainer, Codey, Skillify, Grumps and Red Team as reviewers, and Jamie's retained approval decisions. Reviewing does not confer implementation ownership or approval power.
