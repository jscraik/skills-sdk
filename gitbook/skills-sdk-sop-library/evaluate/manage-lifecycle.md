# SOP-10: Version, monitor, deprecate or retire

**Edition:** 0.1 · **Status:** Editorial draft; operational checks not performed · **Prepared:** 23 October 2026 · **Revised:** 18 December 2026

**Form:** How-to

## At a glance <a href="#at-a-glance" id="at-a-glance"></a>

Each step and the result it should produce. The [procedure](#procedure) below has the full detail.

1. **Classify the change and choose the applicable policy.** A version decision with its policy, or a named owner or contract gap.
2. **Bind the change record.** A changelog entry bound to the candidate revision.
3. **Prepare recovery before authorised mutation.** A recovery plan naming a supported rollback operation (a command or a host interface) and its prerequisites, or the mutation recorded as blocked.
4. **Set review and monitoring responsibilities.** A review plan with an owner and a date.
5. **Decide deprecation when needed.** A deprecation plan marked approved or proposed, with open decisions listed.
6. **Retire only under explicit authority.** A retirement record naming its authority, or the action recorded as blocked.
7. **Read back and hand off.** A handoff record listing outcomes and unknowns.

## It's working if <a href="#its-working-if" id="its-working-if"></a>

Signs you can check without reading the procedure:

* Every version change has a changelog entry bound to a revision.
* Each review plan has an owner and a date.
* No retirement happened without a recorded authority.

## Purpose and scope <a href="#purpose-and-scope" id="purpose-and-scope"></a>

Maintain traceable plugin changes and plan a supported recovery or end of life. This procedure provides decision and evidence steps, not guessed commands, automatic release permission or a universal versioning scheme.

## Before you start <a href="#before-you-start" id="before-you-start"></a>

Have the exact current candidate/release, owning source, requested lifecycle action, relevant consumers/hosts and authorised scope. Resolve the applicable version/release contract and decision owner through the [contract register](../reference/contracts-gates.md) and [authority record](../reference/decision-authority.md). Preserve the current working artefact.

## Procedure <a href="#procedure" id="procedure"></a>

1. **Classify the change and choose the applicable policy.** Identify changed behaviour, interfaces, dependencies, compatibility, security impact and affected consumers. Record the governing version scheme and its bump rule; use semantic versioning only where adopted. For a new draft, mark a proposed initial version separately from a published release. **Result:** a version decision with its policy, or a named owner or contract gap.
2. **Bind the change record.** Record source revision, candidate/release version, complete artefact digest, change summary, compatibility/migration notes, known limitations and actual checks. Never attach old evidence to a materially changed candidate without reviewing its validity. **Result:** a changelog entry bound to the candidate revision.
3. **Prepare recovery before authorised mutation.** Retain the previous authorised artefact, relevant lock/configuration state and required evidence under the retention/access policy. Identify the actual supported rollback operation, prerequisites and reversibility limits from the owning host/workflow. Plan a separately authorised safe recovery check where appropriate; record it as not run until performed. If no route is established, do not call the release recovery-ready. **Result:** a recovery plan naming a supported rollback operation (a command or a host interface) and its prerequisites, or the mutation recorded as blocked.
4. **Set review and monitoring responsibilities.** Record the owner, material host/model/dependency/security/source-change triggers, permitted observations, response route and review timing justified by risk. If ownership or monitoring authority is unassigned, retain the gap. Do not create background jobs or collect runtime data without authority. When a named recurring task warrants a loop, use the [conditional maintenance design](../reference/security-lifecycle-details.md#design-recurring-maintenance-only-for-a-named-job). **Result:** a review plan with an owner and a date.
5. **Decide deprecation when needed.** Document rationale, affected versions/consumers, replacement or migration route, notice channel/period under the applicable contract and approving authority. Distinguish a drafted notice from an authorised notice actually sent. **Result:** a deprecation plan marked approved or proposed, with open decisions listed.
6. **Retire only under explicit authority.** Verify dependencies and consumers, required records/retention, remaining access and any supported removal/revocation route. Record who approved which retirement action and its verified result. Do not delete artefacts, revoke access or remove installations merely because a plan exists. **Result:** a retirement record naming its authority, or the action recorded as blocked.
7. **Read back and hand off.** Verify version/identity and actual destination/runtime state for actions performed through SOP-07/SOP-08. On rollback, verify the restored lock/runtime state; if unsupported or unsuccessful, report the real state and blocker. **Result:** a handoff record listing outcomes and unknowns.

## Review rules and retained evidence <a href="#review-rules-and-retained-evidence" id="review-rules-and-retained-evidence"></a>

For maintenance or evidence reuse, [review applicable rules and the prior check’s dependencies](../reference/security-lifecycle-details.md#review-rules-and-retained-evidence). Preserve historical results, reassess affected claims and keep applicable requirements until an authorised decision changes them.

When a model, tool or host changes, revisit only affected assumptions, workarounds and measured settings. Preserve the original failure case and any still-valid controls. Use the [comparison guidance](../reference/evaluation-recovery-details.md#compare-an-optional-runtime-component) before claiming an efficiency gain. Do not initiate monitoring, spend or retuning without authority.

## Removal must account for persistent effects <a href="#removal-must-account-for-persistent-effects" id="removal-must-account-for-persistent-effects"></a>

Before claiming retirement or recovery, [inspect attributable persistent state](../reference/security-lifecycle-details.md#removal-must-account-for-persistent-effects). Use supported cleanup, preserve unrelated data and required records, and report residue or unknowns.

## Revocation follows verified identity, not only a name <a href="#revocation-follows-verified-identity-not-only-a-name" id="revocation-follows-verified-identity-not-only-a-name"></a>

For revocation, [check supported identity, aliases, distribution paths and enforcement](../reference/security-lifecycle-details.md#revocation-follows-verified-identity-not-only-a-name). Record coverage and false-match limits; uninstalling a package does not establish recall of prior copies.

## Completion evidence <a href="#completion-evidence" id="completion-evidence"></a>

Use the [lifecycle record](../reference/templates.md). Retain source/version/digest bindings, policy/owner decisions, change and migration notes, recovery readiness, authorised actions, readback and remaining risks. A lifecycle document does not establish runtime success or efficacy.

## Recovery and stop points <a href="#recovery-and-stop-points" id="recovery-and-stop-points"></a>

Uncertain saves, rollback or retirement results require state reconciliation before retrying. Missing authority blocks the dependent action, not independent drafting. No fixed notice period, mandatory semver bump or executable recovery command is supplied without its owning contract. Apply the existing task authority and evaluation prerequisites to any dependent verification.

## Related guidance <a href="#related-guidance" id="related-guidance"></a>

[Principles and requirements](../reference/active-rules.md): R4/R5/R20/R21/R23/R31/R42/R48/R49/R51. [SOP-02](../author/update-plugin.md); [SOP-07](stage-release.md); [SOP-08](verify-runtime.md); [SOP-09](diagnose.md).

For a Jamie-owned, SDK-managed plugin and its skills, the [default roles](../reference/decision-authority.md#default-roles-for-jamie-owned-plugins) apply: the author does the work and keeps the evidence with the candidate, and Jamie approves. For other packages, operational doer, approving reviewer and evidence keeper remain **UNASSIGNED** unless an attributable task-specific decision supplies them. Documentation maintenance is separate: the [authority record](../reference/decision-authority.md) records Jnr as SOP maintainer, Codey, Skillify, Grumps and Red Team as reviewers, and Jamie's retained approval decisions. Reviewing does not confer implementation ownership or approval power.
