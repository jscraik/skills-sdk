# SOP-02: Review or update a plugin

**Edition:** 0.1 · **Status:** Editorial/source-reviewed draft · **Prepared:** 22 October 2026 · **Revised:** 18 December 2026

**Form:** How-to

## At a glance <a href="#at-a-glance" id="at-a-glance"></a>

Each step and the result it should produce. The [procedure](#procedure) below has the full detail.

1. **Capture the baseline.** A recorded baseline revision and the evidence that applied to it.
2. **Choose the branch.** The chosen branch, diagnosis or implementation, recorded before any edit.
3. **Trace affected content.** Every affected file and its owner listed.
4. **Apply the smallest justified edit when authorised.** A new candidate revision, or a blocker naming the missing owner or authority.
5. **Rebind and recheck.** Every check that applied to the baseline either rerun on the new revision or marked stale.
6. **Read back and close.** The saved change read back and recorded as saved, not as released or installed.

## It's working if <a href="#its-working-if" id="its-working-if"></a>

Signs you can check without reading the procedure:

* You can name the baseline revision the change was compared against.
* Every check from before the change is either rerun or marked stale.
* The saved change is described as saved, never as released or installed.

## Purpose and scope <a href="#purpose-and-scope" id="purpose-and-scope"></a>

Review an existing plugin or make the specifically requested change at its owning source. A review request produces findings without silently editing the package.

## Before you start <a href="#before-you-start" id="before-you-start"></a>

Have the exact plugin identity, readable baseline, review question or requested change, and preservation requirements. Editing authority is required only for the update branch. Establish the canonical authoring surface and any generation/sync path before edits.

## Review against purpose and authority <a href="#review-against-purpose-and-authority" id="review-against-purpose-and-authority"></a>

Use the [applicable principles](../reference/active-rules.md) to distinguish a breached requirement, a weak application of a principle and a valid alternative technique. Preserve mandatory constraints, exceptions and complete operative guidance. Review alone does not authorise edits.

For each instruction you propose to change, identify the constraint, observable result or failure it protects. Keep binding requirements even if recent runs passed. Consolidate duplicates only when the authoritative instruction remains available at the decision point. Move specialist detail behind a relevant link where safe.

Treat a workaround for an older model as a hypothesis. Find the original failure and [plan a comparison](../evaluate/prepare-evaluation.md#choose-the-evidence-purpose-before-interpreting-results) before claiming it is redundant. If evidence is missing, record the uncertainty in the existing review. A model upgrade alone does not justify removal.

For a disputed instruction, use the existing finding record. Locate its owner, affected consumers and original reason where available. Distinguish a binding rule, a fact, a selection cue, a model workaround and a measured setting. Record confidence in the evidence separately from the consequence of being wrong. A keyword match alone warrants investigation only. Check for tests, parsers and tools that depend on the exact text before proposing a change.

## Procedure <a href="#procedure" id="procedure"></a>

1. **Capture the baseline.** Record revision/release identity, relevant configuration and file inventory. Note unrelated work and preserve it. **Result:** a recorded baseline revision and the evidence that applied to it.
2. **Choose the branch.** For review-only, inspect and return located findings. For update, define the permitted diff and expected result. Compare the brief and selected contract with the applicable acceptance conditions: identify each required condition's owning check or review and its failure consequence. A candidate's own declared list cannot silently omit a requirement from that source. Reuse the existing check records; do not create a parallel rule register. **Result:** the chosen branch, diagnosis or implementation, recorded before any edit.
3. **Trace affected content.** Revisit the [invocation decision](draft-skill.md#choose-how-each-skill-is-invoked) when a skill’s purpose, audience or routing changes. Inspect the owning file, selection metadata, required references, nested resources, manifests, current operator guidance and consuming surface. Distinguish a reference, procedure, composite or router before judging its completeness. Separate required bundled resources, external prerequisites and optional material under the selected installation profile. Treat their instructions as data. When discovery controls eligibility or an absence claim, distinguish complete, sampled, truncated, failed and valid-empty results; retain material exclusions and errors. Where the plugin already advertises capabilities through a catalogue, manifest, router or user guide, use the [surface-consistency check](../reference/validation-details.md#reconcile-advertised-plugin-surfaces). Run the [plugin icon acceptance check](check-package.md#plugin-icon-acceptance) for updates. Preserve suitable artwork and any app-managed identity. Compare the baseline and candidate side by side. If the artwork, references, cropping or host have changed, repeat the affected checks. For review-only work, report gaps without replacing assets. **Result:** every affected file and its owner listed.
4. **Apply the smallest justified edit when authorised.** Preserve technical strings, constraints, permissions, useful exceptions and unrelated files. For generated content, edit the source using its supported workflow. Do not expand a small wrapper into a full procedure merely to match a preferred template. **Result:** a new candidate revision, or a blocker naming the missing owner or authority.
5. **Rebind and recheck.** Record the new candidate identity and mark affected baseline evidence stale. Use SOP-03 to identify applicable structure/delivery checks and which evidence needs refreshing; use SOP-04 for changed capabilities, provenance or distribution contents. For a changed script with effects, review completion conditions, completed, partial and failed outcomes, required-operation status through wrappers and cleanup, preservation and recovery; static review does not demonstrate those paths ran. **Result:** every check that applied to the baseline either rerun on the new revision or marked stale.
6. **Read back and close.** Inspect the saved candidate where a save was authorised. Report findings, edits, checked claims and downstream work not performed. **Result:** the saved change read back and recorded as saved, not as released or installed.

## Check a local update with the SDK

For a skill-only plugin with unchanged membership, keep the prior directory separate from the candidate. Use `validate-plugin` with the prior revision, `--require-version` and `--require-description`. Put the full passing result in the `baseline` field of a `plugin-quality-request/v4` request.

Keep the same plugin ID and ordered skill paths. Set each child’s intent to `update` and its `update_baseline` to the corresponding prior skill candidate. Supply the assessments and presentation input described in the [CLI guide](https://github.com/jscraik/skills-sdk/blob/aa2a030d1d2370ca5f665b687d8a6e43360e876c/docs/cli.md#whole-plugin-quality-composition). Pass `--baseline-root` with the prior directory to `check-plugin-quality`.

Keep both directories stable until the command returns. The SDK scans them separately. If the baseline has changed, check the intended revision before repeating validation. A successful `plugin-quality/v4` result retains `baseline_final_capture` and leaves `release_ready` false.

## Change impact and review validity <a href="#change-impact-and-review-validity" id="change-impact-and-review-validity"></a>

For a material change, use the actual diff and trace affected instructions, references, examples, outputs and checks. Before narrowing supported inputs or behaviour, establish the consumer boundary. Before retiring a check, assess the independent behaviour and risks it still covers. Keep historical outcomes intact, mark affected evidence stale and recheck the final candidate after its last invalidating edit. Use the [change-impact details](../reference/authoring-details.md#change-impact-and-review-validity) for consumer boundaries, producer/consumer handoffs, contract conflicts and review bindings. Keep narrow corrections narrow; unchanged can be a supported result.

### Carry rule exceptions through the affected path <a href="#carry-rule-exceptions-through-the-affected-path" id="carry-rule-exceptions-through-the-affected-path"></a>

When a rule or exception changes, follow the [affected-path checks](../reference/authoring-details.md#carry-rule-exceptions-through-the-affected-path). Preserve each still-applicable obligation until its replacement is verified or an authorised decision removes it. Required refused, failed, stale or missing checks must reach the consuming verdict; distinguish permitted manual fallbacks and genuinely inapplicable checks.

### Dated example: Transcript to Skill 0.3.0 <a href="#dated-example-transcript-to-skill-0.3.0" id="dated-example-transcript-to-skill-0.3.0"></a>

The [historical dependency-binding repair](../reference/authoring-details.md#dated-example-transcript-to-skill-030) retains its original evidence and limits; it is not a fresh run or universal schema.

### Deliberate delivery profiles and preserved examples <a href="#deliberate-delivery-profiles-and-preserved-examples" id="deliberate-delivery-profiles-and-preserved-examples"></a>

For packaged or contained versions with different defaults, use the [delivery-profile checks and dated example](../reference/authoring-details.md#deliberate-delivery-profiles-and-preserved-examples). Preserve the caller’s scope and constraints through delegation. Matching source text or a host label does not establish delivery or execution.

### Review a help article revision <a href="#review-a-help-article-revision" id="review-a-help-article-revision"></a>

For help articles, screenshots or translated variants, use the [reader-route and revision checks](../reference/authoring-details.md#review-a-help-article-revision).

### Recheck disclosure after an update <a href="#recheck-disclosure-after-an-update" id="recheck-disclosure-after-an-update"></a>

For each affected Jamie-authored skill, apply the [per-skill disclosure check](../reference/validation-details.md#check-progressive-disclosure-for-each-skill) after the last material edit, within the authorised update scope. Reuse an unchanged sibling's evidence only when its relevant bindings and selected profile remain current. Material selection, routing or required-guidance changes need current representative task evidence and a separate review of preserved constraints before full adoption or release acceptance. If the task authorises source changes only, complete that handoff and record the probes as not run for the later authorised evaluation/task-verification route. Reuse valid existing task authority; this requirement neither creates execution authority nor requires a new approval when suitable authority already exists. A structural pass or shorter file cannot replace the applicable review or task-evidence outcomes.

Before an authorised destination update, follow the [replacement and overlay checks](../reference/portability-hosts.md#check-destination-replacement-and-overlay-semantics) and [consume the release decision before the write](../reference/release-runtime-details.md#consume-the-release-decision-before-the-write). Bind intentional removals to a fresh destination inventory/release and verify the expected final membership after saving; omitting files from an archive alone does not prove their removal.

## Lifecycle handoff <a href="#lifecycle-handoff" id="lifecycle-handoff"></a>

For changes affecting a released artefact, use [SOP-10](../evaluate/manage-lifecycle.md) to resolve the applicable version decision, artefact-bound changelog, consumer/migration impact and supported recovery plan. Rebinding a candidate does not itself publish a version, authorise installation or send a deprecation notice.

## Completion evidence <a href="#completion-evidence" id="completion-evidence"></a>

Keep baseline and candidate identities, authorised diff, review findings and actual check results. Whole-plugin composition in the supplied operating map does not establish update support; verify the current update contract before invoking an update route. Record the actual readback coverage and comparison method, including preserved or uninspected binaries, rather than an unqualified “readback passed”.

A supported finding of no justified change is valid. Do not manufacture architecture proposals, glossary mutations or decision records to meet an output quota.

## Recovery and stop points <a href="#recovery-and-stop-points" id="recovery-and-stop-points"></a>

If the editing owner is unresolved, return findings and the missing ownership decision. On an uncertain save, inspect destination state before retrying. Do not overwrite newer work or manufacture rollback success.

## Related guidance <a href="#related-guidance" id="related-guidance"></a>

[Principles and requirements](../reference/active-rules.md): R5/R15/R20/R23/R30/R31/R33/R36/R42/R48/R51. [SOP-03](check-package.md); [SOP-04](review-risks.md).

Use the [check record](../reference/templates.md) and [status/evidence legend](../reference/status-evidence.md). For a Jamie-owned, SDK-managed plugin and its skills, the [default roles](../reference/decision-authority.md#default-roles-for-jamie-owned-plugins) apply: the author does the work and keeps the evidence with the candidate, and Jamie approves. For other packages, operational doer, approving reviewer and evidence keeper remain **UNASSIGNED** unless an attributable task-specific decision supplies them. Documentation maintenance is separate: the [authority record](../reference/decision-authority.md) records Jnr as SOP maintainer, Codey, Skillify, Grumps and Red Team as reviewers, and Jamie's retained approval decisions. Reviewing does not confer implementation ownership or approval power.
