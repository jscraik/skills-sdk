# Release and runtime checks

**Form:** Reference

**Status:** Editorial/source-reviewed reference · **Revised:** 18 December 2026

Use the relevant section from [SOP-07](../evaluate/stage-release.md) or [SOP-08](../evaluate/verify-runtime.md). These sections retain the operative detail and historical evidence moved from those procedures. Follow the selected destination and host contracts; a linked branch does not select a new destination or grant authority.

The following release sections support SOP-07.

## Release preparation and branch records <a href="#release-preparation-and-branch-records" id="release-preparation-and-branch-records"></a>

Use the [contract/gate register](contracts-gates.md) to resolve the exact governing source/version and applies-when decisions; its unresolved rows are not fabricated requirements or passed gates. Confirm the [decision authority](decision-authority.md) for the intended action. Missing authority or contract evidence blocks the dependent action, not independent static preparation.

Before calling an artefact prepared, perform the SOP-03 source-to-archive closure check for each advertised skill and target. Bind required files, reference resolution, source revision, version and final archive digest. Prepare the lifecycle/change and supported recovery records in [SOP-10](../evaluate/manage-lifecycle.md); keep proposed or not-run recovery checks distinct from completed checks.

Reconcile the intended distribution set with the selected manifest and actual archive inventory. Record experimental or retired routes according to the intended release scope; repository presence alone does not select them. Resolve required resources against the installed layout as well as the source layout; distinguish bundled dependencies from declared external prerequisites. A matching version label or valid archive does not establish that the intended set was packaged, installed or loaded.

**Private distribution:** obtain a grant for the exact artefact/version, intended recipients or access class, destination and visibility. Check applicable security/rights requirements and read back the authorised destination and effective access. A private grant does not authorise public release.

**Public release or listing:** obtain separate explicit public-destination authority and the applicable directory/listing/review requirements from their owning contract. Bind approval to the final artefact and verify the actual public result. This is conditional guidance, not a claim that an operational publication adapter exists or that directory review applies universally.

Staging, private distribution, public release and installation have separate decision/evidence records; a task need not perform all branches. Installation remains separately authorised under SOP-08.

## Consume the release decision before the write

Use one maintained operation-specific route to consume the [release decision record](templates.md#release-decision-record) before its consequential provider call. A record prepared after saving cannot establish that a pre-save requirement was met. This section makes the existing gate-consumption obligation explicit; it does not prescribe a universal CLI, new SDK API or additional scanner.

1. **Establish the complete requirement set.** The operator-selected governing contract and authorised brief own applicability. Require every applicable check or review, with any permitted exception and its authority recorded. A missing entry, empty list or self-selected candidate profile cannot turn an unknown requirement into a pass. Keep genuinely inapplicable, not-run, failed, blocked and passed outcomes distinct.
2. **Bind the decision to its actual inputs.** Include the final archive and intended membership, relevant source/configuration, required check receipts and reviews, current destination identity and access scope, supported recovery readiness, and any exact intentional removals. Use [SOP-04](../author/review-risks.md) for capability, privacy, rights and applicable scanner decisions. Reuse earlier review only with a recorded dependency/impact assessment; a new digest does not renew an old judgement.
3. **Preserve the evidence's real scope.** Prefer captured immutable inputs for checks that claim an exact candidate. If a maintained test route uses a mutable tree, identify the inputs actually read and assess changes before reusing its result. Record final instruction review and implementation regression evidence separately when their inputs differ. Later aggregation must not imply a frozen whole-candidate run that did not occur.
4. **Make the consuming path refuse incomplete decisions.** Missing, failed, stale, contradictory or unsupported required evidence stops this write and produces a useful diagnostic. On success, derive the exact provider request from the checked inputs, including a supported concurrency guard. Recheck material changes before invocation. Do not manually replace a checked argument with an unchecked archive, destination or removal list.
5. **Retain the observed operation and outcome.** Record which entrypoint consumed which decision before the provider call, the exact request identity, returned release/state and subsequent readback. A prepared request is not an observed write. Resolve uncertain outcomes through supported destination reconciliation before retrying.

The selected route must demonstrate refusal and successful propagation using the [checker controls](validation-details.md#check-the-checker-for-the-decision-it-supports). A local preparer that emits provider arguments can enforce its own boundary; the host orchestration must await and consume that result before calling the connector. Do not claim that it intercepts other direct connector calls. A stronger global guarantee requires an owning host permission or release adapter that actually controls those calls.

A parsed `pass`, digest or reviewer name does not authenticate an observation, establish a person's authority or grant export permission. Keep trusted operator decisions and verified provider evidence separate from candidate-authored assertions. Retain the existing [authority requirements](status-evidence.md) and [recovery procedure](../evaluate/manage-lifecycle.md). No live restoration experiment is required merely to document a supported plan.

Keep this procedure in the maintainer/release route and link it conditionally from the authoring workflow. Do not copy it into every runtime SKILL.md or expand unrelated tasks. An SOP amendment alone does not install this consuming route in existing projects; record actual adoption and any unsupported context.

## Check the final assembled artefact and describe readback coverage <a href="#check-the-final-assembled-artefact-and-describe-readback-coverage" id="check-the-final-assembled-artefact-and-describe-readback-coverage"></a>

After the last material edit, reconcile the release record, guidance, examples, summaries, tables and dependent assets against the same final candidate. Recheck only affected claims with a justified impact assessment; keep earlier failed runs and targeted repairs distinct under SOP-06. A format check does not establish factual support, visual accuracy or release readiness.

Include the final integration of delegated changes in that assessment. Worker-level checks do not establish the assembled result; bind affected integration checks to the final subject and retain justified reuse of unaffected evidence. Describe generated outputs as standalone, workspace-dependent or network-dependent according to their actual resources; retain the applicable verification or untested limitation for SOP-08.

Apply SOP-04 to the actual recipient-facing evidence view. Retained originals, redacted exports and service-transformed packages have distinct identities and access decisions. Update citations to the distributed version; do not include private originals merely to close an evidence link.

Use the [release-record fields](templates.md) to name the actual readback scope and denominator, content-comparison method, missing paths, binary exclusions and service transformations. Bind every batch to the same saved release. An inventory or retained size is not a content hash; a text-only check is not an all-file check. Use exact-byte comparison where applicable, and a documented parsed/canonical comparison where a supported transformation changes serialization. Do not relax a governing contract that requires fuller verification; partial readback leaves that dependent gate unresolved.

**Dated examples from retained reports:** Technical Writer 0.3.0 reports all 98 saved text files matching its prepared package. Isometric Atlas 0.15.0 reports the 174-file inventory plus seven selected file contents, not an all-file hash readback. Hemmingway 0.2.0 reports a service-normalised compatibility manifest matching as parsed JSON rather than identical bytes. These are different verification claims, not interchangeable “readback passes”. They are supplied historical evidence; see the [source register](changelog.md).

Destination readback still does not prove consumer installation, loaded guidance, automatic selection, rendered icons or useful behaviour. Hand off the actual evidence and exclusions to SOP-08.

For a cross-session handoff, retain accessible artefact and evidence references with their identities, provenance, unfinished work, blockers and next authorised action. Check that required linked files survive the handoff; a temporary path alone is insufficient. Preserve observed facts versus assumptions and the original authority scope. Do not copy secrets or widen access to complete the handoff.

### Read back developer details and category <a href="#read-back-developer-details-and-category" id="read-back-developer-details-and-category"></a>

For an authorised distribution, verify the developer and author fields against the documented roles. Use [Jamie’s developer metadata profile](templates.md#jamies-developer-metadata-profile) for the fields that identify Jamie and compare any preserved upstream author details and notices against the upstream source. Record the result for the exact version. When the destination exposes a listing, also confirm the displayed developer, website and approved category, and compare the saved author email where the service exposes that field. If the host derives the developer name from a verified identity, check the selected identity before treating the listing as correct.

## Read back a CircleCI publisher draft <a href="#read-back-a-circleci-publisher-draft" id="read-back-a-circleci-publisher-draft"></a>

For an authorised SDK draft PR submission, use the repository’s CircleCI publisher runbook. Keep the CircleCI workflow URL and compare the draft PR URL and exact head SHA in `publisher-result.json` with GitHub. A draft readback supports the PR creation result. Release publication and consumer installation have their own checks.

If the webhook response is ambiguous, check the original workflow and its deterministic GitHub branch before retrying. Read any draft already associated with that branch. An interrupted job can leave a signed branch without a draft. Preserve it for inspection and follow the repository runbook before resubmitting.

[CircleCI publisher runbook and interrupted publication](https://github.com/jscraik/skills-sdk/blob/2dab1bdeea582ba809e04386845470f6df9a54be/docs/circleci-publisher.md#check-an-interrupted-publication)

## Tessl Registry: final approved distribution handoff <a href="#tessl-registry-final-approved-distribution-handoff" id="tessl-registry-final-approved-distribution-handoff"></a>

Tessl Registry is the intended final distribution destination for the approved version in this workflow, not a second competing registry or a replacement for the owning authoring source. This destination choice does not establish an implemented adapter, grant publication authority or resolve the still-open owner/contract decisions.

* **Purpose:** Preserve the identity chain from approved complete-plugin artefact to available registry version to the actual consumer installation.
* **Required behaviour:** Before an authorised upload, bind the approved source revision, complete artefact digest or content manifest, exact package/version, destination/visibility and applicable approvals. Record the current supported Tessl route and its limitations. Treat upload acceptance, review/processing, registry availability, exact-version content readback and consumer installation as separate states. Verify the final available version and its required content against the approved artefact before claiming successful distribution; if packaging transforms content, compare the supported canonical manifest/files and record the transformation rather than pretending byte-identical archives.
* **Consumer handoff:** Verify the package/version and relevant content actually installed on the named host against that registry readback. Installation identity does not prove discovery, activation, permissions or useful behaviour; SOP-08 retains those separate checks and their authority requirements. A successful upload is not proof of availability or installation.
* **Permitted exceptions and stop points:** If the supported registry route cannot carry the approved complete package or preserve the required identity evidence, block the dependent handoff and retain the staged artefact. Do not silently publish a bare-skill substitute, invent commands or assume universal version immutability. Record the exact behaviour verified for the current registry route and target.
* **Public distribution and revocation:** Treat public disclosure as non-retractable for planning purposes. Archiving, hiding or deleting a listing does not recall cached/downloaded/installed copies. Verify actual archive/revocation capabilities and their consumer effects before promising containment. If documentation about reversal conflicts, preserve uncertainty and do not rely on a claimed undo path to justify publication. Private requirements must be verified at the actual destination before distribution.
* **Evidence check — planned, not performed:** Follow one separately authorised complete-package journey: approved artefact → accepted upload → available exact version → content readback → consumer-installed identity. Include unavailable/version-mismatch/content-mismatch outcomes and preserve blocked states. No Tessl upload, publication, installation or behavioural run was performed or authorised by this SOP edit.

This applies principles 3 and 4 and R5/R20/R21/R23/R24/R45/R48/R49/R50. Retain actual evidence and unknowns in the release/lifecycle record; do not mark the route proven from this documentation review.

The following host-verification sections support SOP-08.

## Verify the loaded identity, not only the saved label <a href="#verify-the-loaded-identity-not-only-the-saved-label" id="verify-the-loaded-identity-not-only-the-saved-label"></a>

Where the host exposes the evidence, compare the intended saved release, consumer-installed identity, actually served entry point and required references. Record the session/context condition, identity fields or content manifest available, comparison coverage and omissions. A catalogue label, manually supplied local instruction file or helper read receipt is not proof of implicit host selection or all required host delivery. Do not infer comprehension or hidden execution from text emission.

If stored and loaded versions differ, preserve both observations. The save may have succeeded while the target session remains stale. Inspect the supported refresh/activation route within authority; do not repeat a successful update, reinstall, edit caches or weaken controls merely to force a match. Fresh-session discovery, explicit invocation, automatic selection and useful behaviour remain separate checks. An inaccessible loaded identity limits that claim; it does not prove that the save failed.

For a composite skill, distinguish dependency availability from actual instruction delivery on the relevant branch. Record which required child skills or references reached the consumer, using the host evidence available; naming a dependency in prose is insufficient. An unavailable required dependency blocks its affected capability, while a declared optional fallback may remain usable. Record missing observations without claiming that an unobserved load failed.

Where a claim depends on a translated role or fallback, assess the effective model, privileges and required dependencies against that claim. Record the supporting evidence. A permitted fallback may continue with a claim supported by its effective capability, reduced where necessary; an unmet mandatory condition blocks only its dependent operation.

For a claimed host gate, follow [SOP-03](../author/check-package.md) through the selected event/configuration, invoked entrypoint and result consumer. Distinguish configured intent from observed invocation and enforcement on this host; record unsupported contexts and block the dependent claim when mandatory evidence is unavailable.

For scheduled or automated consumers, separate the saved package, configured schedule, selected source and the specific run that actually loaded it. When available, bind the run identifier/time and loaded content/version to its receipt and result. A planned run, an archive uploaded before its scheduled time, or an instruction to use a child skill does not establish that the run used that candidate. Report unavailable observations precisely; do not infer a failed installation or repeat a successful update merely because runtime evidence is absent.

### Check declared output properties <a href="#check-declared-output-properties" id="check-declared-output-properties"></a>

Define the positive postcondition for an authorised behavioural claim. Readiness, absence of an error signal or helper completion alone does not establish a broader outcome. For example, a redirect away from a login page does not verify the intended signed-in account. Record the observation that supports the actual claim.

For example, “checks clear” does not establish “merge permitted”. Bind a consequential readiness claim to the relevant subject, approvals and other decision inputs, and refresh affected conditions at the consuming decision. A timestamp or unchanged commit alone does not establish continuing validity.

When the authorised task produces an artefact, verify the properties actually promised: a standalone file's resource closure, a workspace output's required assets, or a network-dependent page's stated dependencies. An offline claim needs an offline observation; rendering, escaping and interaction require their own applicable checks. Source inspection can identify a contradiction without proving a runtime failure. Exercise only relevant supported paths within the existing execution and evaluation grant; record unavailable properties as blocked or not run. Authored examples and prepared fixtures do not establish these results.

### Dated example: Harvard Referencing 0.1.2 <a href="#dated-example-harvard-referencing-012" id="dated-example-harvard-referencing-012"></a>

The retained 27 October refinement report records nine saved text files matching version 0.1.2 while the same chat's skill-resource read still returned 0.1.1. The successful update was not repeated. The report therefore supports saved-source verification but leaves fresh-chat discovery, invocation and behaviour unverified. This is supplied historical evidence, not a current claim about this host or a rerun. See [source identity and limits](changelog.md).

A future authorised mismatch case should establish that the record preserves “stored correctly” and “loaded version differs” without borrowing the stored identity for a runtime-pass claim.

### Verify a database integration <a href="#verify-a-database-integration" id="verify-a-database-integration"></a>

The DBHub adaptation report records a saved Codex package, server startup in the test workspace, discovery of `execute_sql` and `search_objects`, and a successful `SELECT 1 AS installation_check;` against temporary SQLite. It leaves Codex installation and connection to the intended SQL Server pending.

When verifying an authorised installation, record the plugin version loaded by the target host, the tools it exposes, and the result against the intended service using an authorised test target. Keep the harmless query and its database engine with the result. If the required account or target is unavailable, retain the workspace result and mark the dependent check blocked. Keep connection secrets in the host’s supported credential mechanism.

## Trace a runtime decision <a href="#trace-a-runtime-decision" id="trace-a-runtime-decision"></a>

Use only the checks that affect the claim. Record the host and model, exact candidate, decision point, expected result, observation and evidence limits in the existing check record. Use authorised observations or isolated fixtures. A missing observation limits the corresponding claim.

* **Instructions and tools.** Trace the relevant source through assembly and delivery to the action. Compare the advertised inputs, permissions, outputs and failure states with the actual tool contract. Separate selection cues from behaviour. Record duplicate reminders, missing guidance or hidden layers only to the extent observable.
* **Completion.** Follow a normal result, a valid empty result if supported, and an incomplete or failed result through the wrapper and final consumer. Check the promised output itself. Verify that truncation, partial responses, cancellation and cleanup cannot turn a missing required result into success.
* **Limits.** Compare configured, communicated and enforced deadlines, turn limits and budgets. Capture the actual stop reason where exposed. Distinguish a real limit from a warning or estimate. Do not raise limits or change billing to complete a check.
* **Continuation.** When a session resumes or context is summarised, check that current corrections, authority boundaries and unresolved actions survive. Verify that earlier evidence invalidated by a change is no longer accepted. Use a harmless fixture to check that resumption cannot repeat a completed side effect. Resolve uncertain writes through supported readback before any retry.
* **Unattended runs.** Where a supported diagnostic route exists, record a bounded problem category, impact, attempt identity and evidence reference. Distinguish a missing dependency from a failed candidate. Avoid raw transcripts and private values. Do not assume a person will respond, or add telemetry, notifications or permissions through this procedure.

For example, a wrapper can exit successfully after a tool returns a truncated report. Check whether the consumer requires the missing section. If so, preserve the incomplete outcome even when cleanup succeeds. A permitted empty report is a separate control.

## Prepare and verify lifecycle recovery <a href="#prepare-and-verify-lifecycle-recovery" id="prepare-and-verify-lifecycle-recovery"></a>

For checks using stateful resources, apply [SOP-06's ownership and lifetime guidance](../evaluate/run-evaluation.md) before reuse. At completion, failure or cancellation, record the actual cleanup or authorised handoff of owned resources and preserve resources belonging to other work. Keep the primary outcome and material cleanup failures distinct; do not report restoration solely because cleanup succeeded.

Use [SOP-10](../evaluate/manage-lifecycle.md) to identify the previous authorised artefact/configuration and the target's supported recovery operation before mutation. Record its source/version, prerequisites, reversibility limits and actual verification status. Missing or untested recovery capability must not be reported as tested. An installation request does not automatically authorise rollback experiments or other behavioural evaluation.

## Registry-to-host identity handoff <a href="#registry-to-host-identity-handoff" id="registry-to-host-identity-handoff"></a>

For the intended Tessl final distribution route, retain the approved artefact identity and exact registry-version content readback from [SOP-07](../evaluate/stage-release.md). Compare the actual consumer-installed package/version and relevant content with that record. Registry upload acceptance or availability alone does not establish this match, discovery, activation, permissions or useful behaviour. Retain mismatches as failed/blocked dependent claims; do not silently substitute another version. All installation and behavioural checks remain separately authorised.
