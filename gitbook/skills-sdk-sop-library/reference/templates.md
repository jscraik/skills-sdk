# Templates and check records

**Edition:** 0.1 · **Status:** Editorial/source-reviewed draft · **Prepared:** 22 October 2026 · **Revised:** 18 December 2026

**Form:** Reference

Use these records where they reduce ambiguity. They are human documentation conventions, not mandatory skill headings or implemented SDK schemas. Do not add ceremony to a small correction.

## Choose the record you need

Use a **task brief** to establish the outcome and scope; a **candidate-bound check record** to report one check; and a **closeout** to summarise the requested work. Use the release, lifecycle or contract/source-sync sections only when the task reaches those decisions. A small authorised correction may need only a concise change and check note. An applicable governing contract can still require fuller evidence.

For a pull request, use the [optional PR description pattern](templates.md#optional-pr-description-pattern) to summarise existing evidence within the repository's required format.

Keep records in the task's existing authorised evidence location. Do not create another tracker, expose private material, or fill unknown fields with guessed values to complete a form. Definitions of candidate, baseline, binding and readback are in [Understand the parts](../start/concepts.md).

## Task brief

* **Task and mode:** Create, review, edit, validate or prepare.
* **Reader and outcome:** Who needs what result?
* **Subject:** Exact source, baseline or candidate identity.
* **Scope and exclusions:** Allowed changes, preserved content and stop points.
* **Inputs and unknowns:** Required sources, relevant host/version and consequential gaps; distinguish required bundled resources, external prerequisites and optional aids.
* **Authority:** Approved action and destination; further decisions needed.
* **Completion evidence:** Which observation will establish the requested result?

### Resource or handoff contract

For a component or handoff that needs clarification, use the brief to state its **role, required inputs and loading/eligibility condition, output and consequential effects, completion evidence and failure or recovery outcome**. Apply this to references, procedures, composites, routers, scripts or configuration as relevant; it does not add package fields or require a separate file.

A reference identifies the decisions it supports and when reading it is required or useful. A script with effects distinguishes required and optional operations and completed, partial and failed outcomes. A delegated task names its owner, permitted writes, bounds and return contract. Preserve material constraints, decisions and uncertainty between producer and consumer. For a cross-session handoff, identify accessible retained artefacts and unfinished work; a temporary path alone is insufficient evidence of durable availability. Where a runtime, session, cache or other stateful resource is reused, identify the served task/identity/configuration, permitted sharing, validity period and cleanup or handoff owner; distinguish created resources from pre-existing ones. Apply the conditional [shared-state checks in SOP-06](../evaluate/run-evaluation.md#shared-state-and-resource-lifetime), preserving legitimate shared pools and immutable data.

## Authorship and attribution record

Use the [authorship and attribution convention](governance.md#authorship-and-attribution). Keep only relevant details in existing package documentation; these are documentation prompts, not mandatory new files or machine fields.

* **Work and version:** The skill, plugin, reference, script or asset being credited.
* **Roles:** Original creator, current maintainer and, if relevant, adapter or publishing brand. Name a reviewer only with an actual reviewed revision and scope.
* **Adapted material:** Contributor/source, stable locator and inspected revision or dated version; what was used and what changed. Omit this entry when no material was adapted.
* **Distribution:** Where the applicable credits and required licence/notices are included in each authorised delivery unit.

### Metadata examples

These are **excerpts, not complete files**. Use them only when the selected contract permits them and the attribution is accurate. For an original skill by Jamie under the Agent Skills contract:

{% code collapsedlinecount="10" %}
```yaml
metadata:
  author: "Jamie Scott Craik"
```
{% endcode %}

If a real credits file accompanies adapted material, a custom string can point to it:

{% code collapsedlinecount="10" %}
```yaml
metadata:
  credits: "See CREDITS.md for adapted material and sources."
```
{% endcode %}

These custom keys are optional; keep all metadata values strings. Use the second excerpt alongside accurate authorship for the actual work, and retain original contributors in the documented credit. Do not paste Jamie's name over an upstream author's credit.

For an original plugin by Jamie under Agent Plugins 1.0.0:

{% code collapsedlinecount="10" %}
```json
{
  "author": {
    "name": "Jamie Scott Craik"
  }
}
```
{% endcode %}

The complete manifest still needs its contract's required fields. Use accompanying documentation for maintenance, publishing-brand or detailed contribution information that the selected fields cannot express. Optional contact details should be accurate and appropriate for the intended audience. These examples do not establish host display, loading or validation results; their source contracts and scope are recorded in the governance convention.

### Jamie’s developer metadata profile

Use Jamie Scott Craik and https://jscraik.com for Jamie’s author or developer details on packages where he holds that role. Include his email only when he explicitly approves it for that package. If he has not approved it, omit the field and record any developer metadata check that requires it as blocked. Choose and record the category for each package before validation. Use a category accepted by the destination for an OpenAI listing. Preserve supplier and third-party authorship and required notices.

For an original skill, add the applicable fields below to the existing `SKILL.md` frontmatter. Replace the email placeholder with the approved address or omit the line. The category shown is an example. Use the value agreed for the skill. These are local string-valued metadata keys.

{% code collapsedlinecount="10" %}
```yaml
metadata:
  author: "Jamie Scott Craik"
  email: "<approved email>"
  url: "https://jscraik.com"
  category: "Developer Tools"
```
{% endcode %}

For a Jamie-authored plugin, set `author.name` and `author.url` in the manifest that supplies package identity. Add `author.email` only with Jamie’s approval for that package. If Jamie only publishes the plugin, preserve the manifest’s original author fields, additional credits and required notices. Use Jamie’s details in the listing fields only when the destination identifies Jamie in that role. For a portable root manifest with an OpenAI listing, set `developerName`, `websiteURL` and `category` in `extensions.com.openai.interface`. When that inline extension is absent, an applicable compatibility manifest supplies the listing through its root `interface`. A Codex-only package uses `.codex-plugin/plugin.json` for both the author and interface. A portable-only root manifest has no category field.

A public OpenAI listing displays the selected verified developer identity. Verify the chosen identity and saved listing fields on the host. [OpenAI listing metadata](https://developers.openai.com/plugins/deploy/submission#listing-metadata).

### Managed plugin template <a href="#managed-plugin-template" id="managed-plugin-template"></a>

Start a new Jamie-owned, SDK-managed plugin from the [template in the SDK repository](https://github.com/jscraik/skills-sdk/tree/main/examples/managed-plugin-template). It already carries the fields that rows 1, 3 and 4 of the [managed plugin checklist](../author/check-package.md#managed-plugin-checklist) check: the Agent Plugins `$schema`, name, version, description, Jamie's author details, the listing fields and per-skill `metadata`. An SDK test keeps those three rows passing on the template.

1. Copy the template to a new plugin root and rename `example-plugin` and `skills/example-skill`. The skill folder name must match its `name` field.
2. Replace every placeholder description and prompt with text that matches what the skills actually do. Remove the template email from the manifest and each skill unless Jamie explicitly approves it for this package.
3. Set the category agreed in the task brief in the listing and in each skill's `metadata`. The template uses `Developer Tools` as an example.
4. Add the approved artwork at `assets/icon.png`, or change `logo` and `composerIcon` to its actual path. Row 5 fails until approved artwork exists; the template deliberately ships no placeholder image.
5. Run the full checklist on the new candidate. Passing rows 1, 3 and 4 on the copy says nothing about rows 2 and 5 to 9.

## Principle application note

Use this only where it clarifies a real decision; it is not a mandatory per-task form or skill schema.

* **Applicable principle and R identifiers:** Which guidance matters here?
* **Purpose and expected behaviour:** What outcome or decision should the guidance support?
* **Mandatory requirements and authority:** Which constraints apply, and who owns them?
* **Permitted exceptions and selected technique:** What is actually allowed, and why does this approach fit?
* **Check and evidence limit:** What observation will establish the claim, and what remains untested?

## SOP control record

* **SOP ID/title and version:** Stable identifier and meaningful name.
* **Status:** Draft, editorially reviewed, operationally verified or superseded, with actual scope.
* **Owner/reviewer:** Confirmed role or explicitly unassigned.
* **Sources:** Owning source/revision and applicable host/SDK version.
* **Review trigger:** Material source, contract, dependency or host change.
* **Procedure:** When it applies, purpose, prerequisites and authority, ordered actions or decisions, expected results and owning checks, recovery and completion evidence. Keep constraints beside the steps they govern; link shared records rather than duplicating them.
* **Changes:** What changed, why and which checks must be repeated.

## Candidate-bound check record

* **Check and criterion:** The specific claim assessed.
* **Applicability and source:** Why this check applies to the selected task mode, destination and delivery profile; exact governing contract/version, or the bounded review criterion if it is judgement guidance. State the reason for genuine inapplicability separately from unavailable evidence.
* **Check owner:** The validator, reviewer, trusted host, orchestrator, archive verifier or host adapter responsible for this check; distinguish the component from any confirmed human decision authority.
* **Subject:** Candidate revision/digest and relevant configuration.
* **Context:** Tool/version, host/model where applicable, time and authorised scope.
* **Evidence type:** Observed, supplied, inferred or missing.
* **Action:** Static inspection or exact authorised executable operation.
* **Expected/actual result:** Include useful exit/error information without secrets and the positive completion observation where needed. Preserve the primary result through wrappers and cleanup; record a material cleanup failure separately.
* **Status:** Pass, fail, blocked, not run or not applicable, with reason.
* **Coverage and limits:** What the check establishes and leaves unresolved. Where discovery controls the conclusion, identify the relevant source/consumer boundary and whether the result is complete, sampled, truncated, failed or valid-empty.
* **Failure consequence:** Which dependent action stops, what diagnostic or correction is needed, and what independent work can continue. Record how a required refusal, error, stale or missing result reaches the consuming verdict, including the actual status of a permitted fallback.
* **Change impact:** Which later changes would make this result stale? Identify the final returned/saved candidate after the last material edit and the affected checks actually repeated or left unresolved; do not attach an earlier draft's pass to changed text.

Use only material fields for a small correction; an existing supported record can satisfy them without a second form. Bind each check to the same intended candidate identity and its own relevant captured inputs. Different checks can legitimately inspect different projections of that candidate. The [ownership mapping](contracts-gates.md#place-the-check-at-its-owning-component) explains where evidence comes from; recording a component name does not implement the check.

### Add detail where the conclusion depends on it

Extend the same record, rather than creating a second mandatory ledger:

| Field                                       | Record when material                                                                                                                                                                                                                                                                                                                                                                         |
| ------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Evidence purpose                            | Structural/deterministic check, candidate task acceptance, regression comparison, improvement comparison or intended-host verification; use the distinctions in SOP-05.                                                                                                                                                                                                                      |
| Reviewed dependencies                       | Actual source, fixture/task, criteria/rubric, required instruction/reference, checker and configuration identities on which this conclusion depends, including materially relevant fetched instructions and resolved tools. Record unavailable identity rather than inventing it.                                                                                                            |
| Historical result and current applicability | Preserve the original result and date. Separately state whether it remains applicable, is stale, or has unresolved applicability; give the changed dependency and reason. These are not new pass/fail outcomes.                                                                                                                                                                              |
| Run and assessment design                   | Cases, turns, repetitions and context grouping; candidate/baseline order; assessor role and evidence access; blinding, calibration and unavailable model/settings details. A fresh answer worker is not automatically an independent assessor.                                                                                                                                               |
| Failure and rerun lineage                   | Original candidate/run/result, defect, corrected candidate, changed criteria, affected-check rationale, actual targeted or complete rerun, and scope not rerun. Retain first outputs and failed attempts.                                                                                                                                                                                    |
| Counting boundary                           | Name the unit and denominator: assertions, cases, responses, independent contexts, files or rendered interactions. Do not add unlike units or count authored cases as executed.                                                                                                                                                                                                              |
| Gate invocation                             | Selected host event/configuration, actual entrypoint, inputs and decision semantics, propagated result and consuming gate; supported contexts and evidence of the invoked path. See [SOP-03](../author/check-package.md).                                                                                                                                                                    |
| Formal-check scope, when used               | Property; relevant model/code identities and correspondence evidence; assumptions and any finite exploration bounds or other material limits; effective tools/settings; which obligations were checked, broken or left unexamined; and material warnings. Keep the model result distinct from its implementation claim. This detail adds no required formal-checking stage or outcome label. |

**Working trees with local changes:** When a conclusion depends on an edited checkout, record the full source revision and identify the relevant staged, unstaged and untracked content through an authorised patch or snapshot, or a content manifest with its digest. A changed-file count alone does not identify the subject. State unavailable identity explicitly; preserve unrelated work and the existing privacy limits on retained evidence.

**Skipped and excluded checks:** When an omission could affect the conclusion, retain the check identifier, stated reason, raw-result reference and consequence for the claim. If the reason is unavailable, record that uncertainty. Do not count the check as passed or assume it is irrelevant. Inspect existing evidence before proposing another run; the omission does not automatically require an unrelated rerun.

A review binding identifies the material reviewed, not its truth. Keep mutable result records outside any input digest that would otherwise depend on those same results; check required record existence separately. Use an existing supported schema where one exists. These documentation fields do not implement a schema, signer, sandbox or enforcement gate.

### Record a per-skill disclosure check

For the [Jamie-owned disclosure profile](validation-details.md#check-progressive-disclosure-for-each-skill), extend this same candidate-bound record with the included skill inventory, entrypoint and resource identities, resource roles/loading conditions, task-route matrix, shared-policy owners, constraint-preservation review, relevant task probes and consuming gate. Keep structure, design review, observed delivery and task behaviour outcomes separate. Use the selected checker's supported record format; these fields do not by themselves implement an SDK schema, trusted review or gate. Maintain the record outside the skill's ordinary loading path and refresh affected evidence after changes. A useful single-path skill needs no invented branches.

### Optional visual rehearsal detail

For a visual or animated output, extend the same candidate-bound check record only where useful. Use its existing subject, dependencies and context fields to bind the source/candidate, checker and relevant tool versions, captured artefacts, run and configuration.

* **Brief and exemplar:** Required result and destination; the starting example, if used, and what changed.
* **Observed coverage:** Actual viewport widths, product states, relevant transitions or loop seam, and reduced-motion setting where applicable. Keep requested coverage separate from captures actually inspected.
* **Accessibility and host behaviour, where applicable:** Meaningful text and its actual background/state; the received accessible name or equivalent description; the user's operable motion control in the shipped host. A pictured pause icon or a separate development viewer does not establish that the delivered control works. Distinguish token calculations from browser observations and keep the relevant requirement and exceptions explicit.
* **Located finding:** Frame or state reference → visible fault → proposed or applied correction → affected recheck and actual result.
* **Review:** Assessor role and evidence access; initial findings before builder self-assessment; later response or adjudication.
* **Lineage and limits:** First-run evidence, corrected candidate and actual rerun; unresolved, omitted and unchecked properties. Distinguish still inspection, sampled geometry and watched real-time motion.

This adapts [StageShow's rehearsal handover](changelog.md#2-november-stageshow-review-and-amendment). It requires no separate `REHEARSAL.md`, fixed viewport or new schema. A filmed illustration of another system does not establish that the depicted operation occurred.

### Worked record: a narrow edit with limited evidence

**Fictional teaching example—not a test performed for this library.** Suppose a user authorises one sentence change in a release-note file, requires the JSON below it to remain unchanged, and permits a save. In the scenario, the editor compares the final saved text with the source but does not run the application or a wider suite. The following illustrates how to report that scope. The short snapshot names are illustrative identifiers, not real releases or computed digests.

| Field               | Example entry                                                                                                                                                                  |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Task and subject    | Edit only the Summary sentence. Source snapshot `example-source-A`; final saved snapshot `example-draft-B`.                                                                    |
| Criterion           | Preserve the protected string `{"status":"not_run"}` exactly and leave all text outside Summary unchanged.                                                                     |
| Action and evidence | Manual source-to-saved-text comparison, observed by the editor within this fictional scenario. No executable checker invoked.                                                  |
| Result              | Pass for the stated text-preservation check: the protected string and text outside Summary match the source. This is not a byte-for-byte binary or rendered-layout comparison. |
| Coverage and limits | One file and the stated preservation criterion. Application behaviour and the wider regression suite: not run. Publication: not performed.                                     |
| Freshness           | A later change to the protected content or saved file requires reassessing this check's applicability. The result does not automatically transfer to another revision.         |

An appropriate illustrative closeout is: “Updated the Summary sentence and compared the final saved text with the source. The protected JSON and text outside Summary are unchanged. No application test, wider regression run or publication was performed.” In real work, retain actual source/saved identities, comparison evidence and the relevant environment/time; never borrow this example's pass.

## Plugin icon record <a href="#plugin-icon-record" id="plugin-icon-record"></a>

Use this record for the [plugin icon acceptance check](../author/check-package.md#plugin-icon-acceptance). Add it to the existing candidate evidence. A separate file is optional.

* **Identity** — plugin, version, revision or archive digest, intended host and artwork owner.
* **Design** — task represented, related icons compared, distinguishing shape and reuse rights.
* **Package** — manifest fields, resolved paths, file type, dimensions and decode result. Explain any host-managed fields.
* **Preview** — light and dark results at 20 and 32 pixels, crop and contrast observations, reviewer, date and evidence location.
* **Delivery** — separate results for the candidate, stored release and installed views. Record pass, fail, unverified or not applicable with a reason for each. Name the owner and next action for any gap.

## Located review finding

**Location → observation → reader or operational impact → evidence → smallest supported correction → authority or capability needed.**

Keep source defects, product defects, ownership gaps, execution blockers and publication/access problems distinct. Do not label a guess as a confirmed cause.

## Closeout

“Prepared \[artefact and identity]. Performed \[checks] with \[results]. \[Material gaps] remain. \[Save/sync/preview/publication/runtime] reached \[actual state].”

Replace every bracket with known information or remove inapplicable clauses. Never fill a missing result with an assumed pass. For a review-only task, the deliverable may be findings and no change.

Where a repair occurred, distinguish the first-run outcome from the corrected candidate's actual rerun. Name a targeted rerun as targeted. Where a conclusion relies on retained reports, say that they were inspected rather than rerun. Keep the opening and closing conclusion within the same verified scope.

## Optional PR description pattern

Use this when a change needs a pull request description. It summarises existing evidence for a reviewer; it is not a second check ledger or permission to run tests, post, merge or release. The headings below are optional writing guidance within the repository's required format.

Read the actual diff, any relevant available issue or specification, repository instructions and existing PR template first. Preserve required fields and the reason for the change. Use the project's glossary when available; otherwise retain terminology from the issue and repository without creating a glossary just for this task.

| Part              | What the reviewer needs                                                                                                                                                                                                                                                                                           |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Summary           | The problem, why the change is needed and the resulting behaviour. Use concise prose; add a small diagram, tree or shaped diff only when it clarifies the change. Keep essential meaning available in text.                                                                                                       |
| Evidence          | Identify the actual candidate and relevant checks, results and limitations. Link the existing check record or supplied reports where available. Distinguish supplied results from checks performed for this work; illustrative pseudocode is not an execution receipt.                                            |
| Risk and recovery | Identify affected users, consumers, services or data; explain reversibility, the supported recovery route where known, and material uncertainty or gaps. A one-way/two-way description can help, but code rollback may leave data changes or external effects intact. State whether recovery was actually tested. |

Use the [candidate-bound check record](templates.md#candidate-bound-check-record) for revision, edited-working-tree identity, consequential omissions and evidence references. Keep missing evidence visible with the existing [result labels](status-evidence.md); do not invent a pass to complete the description. Share only evidence authorised for the PR's audience.

### Match evidence to the claim

* **Bug fix:** Use a meaningful failing-before/passing-after reproduction when available; disclose an unavailable baseline.
* **Behaviour-preserving refactor:** Relevant checks may pass on both versions. Describe what they cover without manufacturing a failing test.
* **Visual change:** Comparable screenshots support appearance claims; interaction and accessibility claims need their own relevant observations.
* **Documentation or performance change:** Use source/content checks for documentation claims and comparable measurements for performance claims, with scope and limits.

Refresh affected statements after a material change to the diff, candidate or supporting evidence. Preserve historical results and identify current applicability; do not borrow an earlier revision's pass. A writer's risk classification is a reviewable judgement, not approval. Required checks and merge controls remain in their owning workflow.

### Worked example: a behaviour-preserving refactor

**Fictional teaching example—not a project change or an executed test.** The identifiers and reports below are stipulated fixture facts; real PRs need actual candidate identities and inspectable evidence.

**Summary:** Extract the report-formatting helper so both report routes share its implementation. The intended output remains unchanged.

**Evidence:** Fictional reports for snapshots `example-A` and `example-B` record the same empty-report and Unicode-label checks passing before and after. The integration check is **blocked (not executed)** in this scenario because its prerequisite external service is unavailable, so integration behaviour remains unverified. No check was executed to produce this teaching example.

**Risk and recovery:** Under the fixture's assumptions, the change affects report formatting and introduces no API change or persistent write. Reverting the extraction would restore the previous code layout; recovery has not been tested. The reviewer still needs to confirm the affected callers and the stated assumptions.

This is a selective adaptation of [Matt Pocock's PR skill](https://github.com/mattpocock/skills/blob/4ae2317ddb22b046e26455e4f9c9b3aaaf62212d/skills/engineering/pr/SKILL.md) and its [companion guide](https://github.com/mattpocock/skills/blob/4ae2317ddb22b046e26455e4f9c9b3aaaf62212d/docs/engineering/pr.md), written for this library. The source credits Dex Horthy / Humanlayer for its visual guidance. Attribution, licence and review limits are retained in the [source register](changelog.md), under **1 November PR-writing adaptation**.

### PR Shepherd evidence from a read-only SDK pilot

For an SDK PR, follow the template selected by the target base and put exact commands and outcomes in its evidence section. Use PR Writer to explain the change, PR Review to verify findings and PR Green Sweep to check current readiness where the task calls for each role. The repository’s checks, receipts and approval rules govern the decision.

The read-only PR #185 pilot at `0fadf65870c89eee5537c61a94f89edd3d6202ba` reported passing CircleCI checks, a skipped CodeRabbit review and blocked closeout. Record the PR number and exact head beside each result. Keep the review outcome visible, check the required independent evidence and leave unresolved findings open until evidence supports a disposition. Refresh affected evidence when the head changes.

[Skills SDK PR #185](https://github.com/jscraik/skills-sdk/pull/185) · [SDK template at the inspected revision](https://github.com/jscraik/skills-sdk/blob/2dab1bdeea582ba809e04386845470f6df9a54be/.github/PULL_REQUEST_TEMPLATE.md)

## Release decision record

Record exact complete-plugin artefact, required gate outcomes, security/privacy/rights decisions, destination/version/visibility, approval scope, actual save/readback, and installation status if separately authorised. Keep credentials and signed access links out of the record.

For a consequential write, follow [pre-write consumption](release-runtime-details.md#consume-the-release-decision-before-the-write). Extend this existing record with the governing requirement set and coverage, reviewed evidence reuse, recovery-readiness reference, consuming entrypoint, exact request identity/concurrency guard and observed consumption before invocation. Keep the prepared decision, provider result and readback as separate observations. Record missing or unsupported parts; do not fill them from the intended outcome.

### Readback and delivery detail

Record the requested and actual verification coverage: complete package, all text, changed files, selected contents or inventory only. Give the denominator, missing/size-limited paths and binary exclusions. Distinguish exact bytes from parsed/semantic agreement after a documented service transformation; an inventory/size match alone does not establish content identity. Bind every readback batch to the same saved release, or reconcile a mismatch before combining results.

Keep destination-stored identity, consumer-installed identity and actually loaded guidance separate. Explicit invocation, automatic selection, delivered references and task behaviour each need their own applicable observations. A successful save does not establish a refreshed session or rendered icon. For a scheduled consumer, retain the specific run's identity/time, loaded candidate and supporting receipt when observable; configured intent or a future schedule is not an observed run. Preserve unavailable evidence as such, without inventing a failed deployment.

### Original and distributed evidence

When evidence is transformed for distribution, identify the authorised retained original, recipient-facing view, transformation and new identity, actual citation targets, audience/retention scope and content-review limits. Never include withheld originals or private redaction specifications merely to make the record self-contained. Redaction is not sharing authority.

See [status and evidence](status-evidence.md) for definitions and [source governance](governance.md) for retention and access.

## Lifecycle and recovery record

* **Subject:** Source revision, candidate/release version and complete artefact digest.
* **Policy/decision:** Exact version/retention contract and confirmed decision authority, or UNRESOLVED/UNASSIGNED.
* **Change:** Behaviour, compatibility, dependency/security impact, migration notes and known limits.
* **Evidence:** Actual checks and still-valid prior evidence, with scope and exclusions.
* **Recovery:** Previous authorised artefact/configuration, supported operation source/version, prerequisites, reversibility limits and actual test/readback status.
* **Monitoring/review:** Owner, permitted observations, risk-based timing and triggers; distinguish proposed from running.
* **Deprecation/retirement:** Owner decision, affected consumers, replacement, applicable notice requirements, authorised actions and actual result.

## Contract/gate and source-sync records

For a gate, record applies-when, exact owning source/version, required evidence, producing SOP, check implementation/owner, confirmed decision authority, candidate binding, status, failure consequence and permitted exception. Reuse the check record above; do not invent a gate when the source is unresolved. A material automated invariant also needs evidence that its checker detects the prohibited case, accepts legitimate variation and recognises the correction, with consequential error paths and the invoked gate path covered as described in SOP-03. Select relevant examples from the [dated HumanLayer fixture backlog](changelog.md#humanlayer-fixture-backlog); they are proposed controls, not additional active scenarios or executed results.

For synchronisation, record source identity/revision or digest, destination base and saved revision, date, inspected scope, diff summary, reviewer, unresolved drift and verification performed. A checksum establishes identity, not accuracy or authority. Use the [contract register](contracts-gates.md) and [source governance](governance.md).
