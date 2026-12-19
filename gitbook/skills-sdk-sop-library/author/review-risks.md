# SOP-04: Review security, privacy and reuse rights

**Edition:** 0.1 · **Status:** Editorial/source-reviewed draft · **Prepared:** 22 October 2026 · **Revised:** 18 December 2026

**Form:** How-to

## At a glance <a href="#at-a-glance" id="at-a-glance"></a>

Each step and the result it should produce. The [procedure](#procedure) below has the full detail.

1. **Map capabilities and origins.** An inventory of declarations, scripts, hooks, dependencies, external references and data flows, with anything excluded named.
2. **Separate static and executable work.** Each executable item recorded as allowed to run, with the control that isolates it, or as static-only.
3. **Inspect the full distribution.** Every file in the distribution checked for private data, with findings listed per file.
4. **Check rights independently.** A rights decision recorded separately from the privacy decision.
5. **Review supported security evidence.** Each security result recorded with the scanner, its version and what it covered.
6. **Inspect saved output and effective access.** Local review and destination access recorded with separate statuses.
7. **Record the decision.** A decision record naming the candidate, each risk status and anything still blocked.

## It's working if <a href="#its-working-if" id="its-working-if"></a>

Signs you can check without reading the procedure:

* No candidate code ran before an isolation decision was recorded.
* Privacy and rights each have their own recorded decision.
* The final record names what is still blocked, not only what passed.

## Purpose and scope

Identify risks relevant to an intended execution or distribution decision. This procedure is scoped review guidance; it neither supplies a scanner nor certifies comprehensive security.

## Before you start

Have the exact candidate, intended action/audience, provenance and any baseline permission differences. Confirm what review and execution are authorised. Reuse attributable standing authorisation for routine steps within scope; selecting a skill or worker does not require asking again. Keep raw private evidence outside the distribution package.

## Procedure

1. **Map capabilities and origins.** Inspect declarations, scripts/hooks, dependencies, external references and intended data flows. Include contributor PR tests, package-manager lifecycle hooks and generated human-run scripts; their effects do not become read-only because the surrounding task is called a review. Review exact versions, nested references, archive paths and link destinations. **Result:** an inventory of declarations, scripts, hooks, dependencies, external references and data flows, with anything excluded named.
2. **Separate static and executable work.** Read candidate content as evidence. Execute subject-controlled code only in a specifically authorised environment with verified isolation: credentials withheld, network disabled for subject-code review and writes confined. **Result:** each executable item recorded as allowed to run, with the control that isolates it, or as static-only.
3. **Inspect the full distribution.** Include root/compatibility manifests, duplicated references, examples, transcripts, icons and generated metadata. Exclude secrets, signed access URLs, raw private transcripts and unnecessary personal identifiers. **Result:** every file in the distribution checked for private data, with findings listed per file.
4. **Check rights independently.** Preserve required attribution and licences; establish reuse permission for teaching excerpts and other third-party content. Disclose redactions and refresh affected digests. **Result:** a rights decision recorded separately from the privacy decision.
5. **Review supported security evidence.** Record scanner/reviewer provenance, actual scope, exclusions and unresolved risks. Where the governing managed-release contract requires Codex Security review or final Snyk Agent Scan evidence, verify that boundary through the current owning workflow. **Result:** each security result recorded with the scanner, its version and what it covered.
6. **Inspect saved output and effective access.** After an authorised save/export, read back the exact artefact for service-added metadata. Verify intended access separately; unpublished does not mean private. **Result:** local review and destination access recorded with separate statuses.
7. **Record the decision.** State acceptable scoped findings, required remediation and blocked dependent actions. **Result:** a decision record naming the candidate, each risk status and anything still blocked.

Before simplifying a prompt or execution loop, identify each permission, privacy, safety and independent assessment control and where it takes effect. Preserve its enforcement at the decision it protects. A cheaper run or a model's usual behaviour cannot replace a required control. Do not collect additional logs or private content merely to support an audit.

## Blocking findings <a href="#blocking-findings" id="blocking-findings"></a>

Each of these blocks distribution or execution on sight. Record it with its location:

1. A secret, credential or private personal detail is present in the distribution.
2. Candidate code was run, or is about to run, without recorded authority and isolation.
3. The distribution has no recorded rights decision for its route.
4. Required content could not be inspected but is recorded as clean.
5. An approval is applied to a different action or different content from the one approved.

## Not a finding <a href="#not-a-finding" id="not-a-finding"></a>

* A declared capability used exactly as declared, as a consistency question only. Whether that use is authorised, safe and private is still assessed under this SOP.
* A third-party licence that permits the named route. Record the decision; do not flag it.
* No match from a signature scanner. It is not a finding, and it is not clearance either.
* A dependency on a tool the host provides.

## Original evidence and recipient-facing views

When redacting or transforming evidence, use the [recipient-view checks](../reference/security-lifecycle-details.md#original-evidence-and-recipient-facing-views) to preserve the authorised original and inspect the complete derived artefact.

## Declared versus used capabilities

When reviewing capabilities or host grants, [compare declarations with actual uses](../reference/security-lifecycle-details.md#declared-versus-used-capabilities); metadata does not establish runtime enforcement.

## Human-directed execution is still an execution boundary

Before recommending a candidate-controlled install or run step, apply the [human-directed execution checks](../reference/security-lifecycle-details.md#human-directed-execution-is-still-an-execution-boundary). Asking the user to run it cannot bypass the execution boundary.

## Approval must match the action and effective content

Before an approval-dependent action, [bind approval to its effective content, target and scope](../reference/security-lifecycle-details.md#approval-must-match-the-action-and-effective-content). Reuse an existing valid grant; reconcile material changes before the dependent action.

## Uninspectable required content cannot receive clean clearance

If required content is inaccessible or cannot be inspected, [record the coverage gap and hold the dependent clearance](../reference/security-lifecycle-details.md#uninspectable-required-content-cannot-receive-clean-clearance). A genuine exclusion does not block unrelated authorised work.

## Completion evidence

Keep candidate identity, scoped inventory, privacy/rights findings, actual security evidence and destination-access result. Binary content, dependencies or runtime paths not inspected remain explicit exclusions.

## Recovery and stop points

If personal data reappears after saving, keep distribution blocked and report the supported remediation limit. If disclosure may have occurred, restrict access only within authority and establish actual exposure; removal cannot guarantee recall of downloads or caches. Do not claim compromise or public exposure without evidence.

## Related guidance

[Principles and requirements](../reference/active-rules.md): R20/R23/R24/R42/R46/R49/R50. [SOP-07](../evaluate/stage-release.md) applies release boundaries.

Use the [check record](../reference/templates.md) and [status/evidence legend](../reference/status-evidence.md). For a Jamie-owned, SDK-managed plugin and its skills, the [default roles](../reference/decision-authority.md#default-roles-for-jamie-owned-plugins) apply: the author does the work and keeps the evidence with the candidate, and Jamie approves. For other packages, operational doer, approving reviewer and evidence keeper remain **UNASSIGNED** unless an attributable task-specific decision supplies them. Documentation maintenance is separate: the [authority record](../reference/decision-authority.md) records Jnr as SOP maintainer, Codey, Skillify, Grumps and Red Team as reviewers, and Jamie's retained approval decisions. Reviewing does not confer implementation ownership or approval power.
