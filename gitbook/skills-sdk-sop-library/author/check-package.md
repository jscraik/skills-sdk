# SOP-03: Check structure and delivery

**Edition:** 0.1 · **Status:** Editorial/source-reviewed draft · **Prepared:** 22 October 2026 · **Revised:** 20 December 2026

**Form:** How-to

## At a glance <a href="#at-a-glance" id="at-a-glance"></a>

Each step and the result it should produce. The [procedure](#procedure) below has the full detail.

1. **Run the managed plugin checklist.** Draft, Blocked or Ready for staging, for a Jamie-owned plugin.
2. **Identify the requirements that apply.** Every requirement marked mandatory or advisory.
3. **Inspect the files without running them.** Every finding located by file and field; no candidate code run.
4. **Check the checker.** The checker recorded as safe to run, or the run recorded as blocked.
5. **Run the permitted checks.** A command, exit code and candidate revision for every check.
6. **Check delivery when the task authorises it.** Delivery recorded for each stage, or not run with the reason.
7. **Review meaning separately.** Semantic findings recorded apart from structural results.

## It's working if <a href="#its-working-if" id="its-working-if"></a>

Signs you can check without reading the procedure:

* Every recorded result has a command, an exit code and the candidate revision beside it.
* Known defects, such as a missing `$schema` or an absent icon, block before anyone calls the plugin ready.
* No finding on the not-a-finding list appears in the report.

## Purpose and scope <a href="#purpose-and-scope" id="purpose-and-scope"></a>

Establish exactly which package, reference, disclosure and delivery checks are supported and completed. Keep structure, disclosure design, whole-plugin acceptance and observed host delivery separate.

## Before you start <a href="#before-you-start" id="before-you-start"></a>

Have the candidate identity, selected package/host contract and required-resource list. Before running any validator, script or hook, satisfy the [safe-execution boundary](../reference/status-evidence.md) and reuse valid task authority within its scope. No portable validator command is assumed here.

For your candidate, follow [Check your skill or plugin](../start/check-skill-or-plugin.md) and its setup prerequisites. [Run your first SDK validation](../start/first-validation.md) provides a worked introduction for readers new to SDK validation.

## Managed plugin checklist <a href="#managed-plugin-checklist" id="managed-plugin-checklist"></a>

Use this checklist for every Jamie-owned, SDK-managed plugin, including a plugin with one skill. It collects existing requirements and the commands that check them, with two additions. Row 8 requires the shipped README to describe the current version only and release history to stay in the source repository's changelog; a reviewer judges the README because no script reads its content. Row 11 requires each reference file to carry a reading note, adopted by the maintainer on 19 December 2026. It adds no other rules and does not replace the [managed release gates](https://github.com/jscraik/skills-sdk/blob/main/docs/product-acceptance.md#managed-release-gates). For third-party plugins, apply the rows the selected contract requires and preserve upstream authorship and artwork.

Bind every row to the same candidate: the plugin root and its 40-character source revision. Any edit to the candidate makes earlier results stale. Run the commands in the verified SDK environment, for example with `mise exec -- uv run --frozen skills-sdk …`. Confirm that your installed SDK lists each command in `skills-sdk --help`. Check request inputs, limits and exit codes against the [CLI reference](https://github.com/jscraik/skills-sdk/blob/main/docs/cli.md).

Run `skills-sdk check-managed-plugin ROOT --source-revision SHA --author NAME --email EMAIL --url URL --category CATEGORY --json --robot` with the independently approved profile. By default the category covers every skill. If categories differ, add `--skill-category SKILL_PATH CATEGORY` once per skill, using paths such as `skills/build`. Add `--delivered-root COPY` to compare a supplied directory. A matching copy alone cannot establish installation or activation.

Match the candidate and mode digest in the version 1 report on stdout. A pass requires `mechanical` to cover rows 1–4 and 8–11 with the same child paths in rows 1 and 4. A blocked report can retain extra row 4 paths to show which requested categories did not match a skill. Use the table for missing checks or an older SDK. Keep blockers visible. Always complete rows 5–7 separately and record the reviews for rows 8, 9 and 11.

For exit 2, retain the findings and record missing rows as unassessed. A usage error produces no report. Use `reference_words` to compare observed and stated sizes. The command reports its own result. Decide the candidate's checklist status below once you have combined the evidence.

| # | Requirement | Check | Passes when |
| - | ----------- | ----- | ----------- |
| 1 | Root `plugin.json` is the canonical manifest. It declares `"$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"`; without it the SDK rejects the manifest and later metadata checks report only `plugin.json: invalid`. Skills sit at `skills/<skill-name>/SKILL.md`. Name, version and description are present. | `validate-plugin ROOT --source-revision SHA --require-version --require-description --json --robot` | Exit `0` |
| 2 | OpenAI listing fields live once, in `extensions.com.openai.interface` of root `plugin.json`, because that extension replaces `.codex-plugin/plugin.json` and a second copy drifts unseen. | `mise exec -- uv run --frozen python scripts/check_managed_plugin.py ROOT --json` from the SDK checkout | No `duplicate_listing_manifest` finding |
| 3 | Root `plugin.json` has `author.name`, `author.email` and `author.url` from Jamie's profile. Its `extensions.com.openai.interface` has `developerName`, `websiteURL` and the category recorded in the task brief before the check. Do not take the expected category from the manifest being checked. | `check-developer-metadata ROOT --format openai-plugin` with the [developer metadata profile](../reference/templates.md#jamies-developer-metadata-profile) and recorded category | Exit `0` |
| 4 | Every bundled skill carries `metadata` author, email, URL and its own recorded category. | `check-developer-metadata SKILL_DIR --format skill --author AUTHOR --email EMAIL --url URL --category CATEGORY` with the [developer metadata profile](../reference/templates.md#jamies-developer-metadata-profile) and that skill's recorded category, once per skill | Exit `0` for every skill |
| 5 | Approved artwork exists. `logo` and `composerIcon` resolve to packaged files that decode. | `check-plugin-presentation ROOT --source-revision SHA --request REQUEST --json --robot`. Raster files need the SDK `images` extra. Record independent visual and rights approval using the [plugin icon acceptance](#plugin-icon-acceptance) steps. | Exit `0` and a recorded approval |
| 6 | Every child skill and the presentation pass together on unchanged source. | `check-plugin-quality ROOT --request REQUEST --assessments ASSESSMENTS --presentation-request PRESENTATION --json --robot` | Exit `0` |
| 7 | Every skill has a progressive-disclosure record and an independent design review. | The pinned Codestyle verifier for `jamie-skill-disclosure-v1`, as described in the [per-skill disclosure check](../reference/validation-details.md#check-progressive-disclosure-for-each-skill) | A current pass for every skill |
| 8 | The delivered payload holds runtime guidance, scripts, assets, selected host metadata and required notices. Maintenance files such as `tests/`, `AGENTS.md`, `CODESTYLE.md`, `CONTRIBUTING.md` and Codestyle policy files stay in the source repository, because users load what ships. The shipped README describes the current version only; release history stays in the source repository's changelog ([SOP-10](../evaluate/manage-lifecycle.md)) because a reader who loads the README should not have to skip past old versions. | `mise exec -- uv run --frozen python scripts/check_managed_plugin.py ROOT --json` from the SDK checkout finds known maintenance names at any depth, except `.git`, which a source checkout is expected to have. Then map every other shipped file to its source and run the [archive closure checks](../reference/validation-details.md#candidate-and-archive-closure-checks). Then read the shipped README and record whether it describes the current version only, or record that no README ships. | No `maintenance_file_in_payload` finding, or a recorded contract reason; every other file mapped; a recorded README review confirms it describes the current version only and contains no release history, or records that no README ships (the package contract does not require one, so absence alone does not fail the row) |
| 9 | A licence ships, and it permits the intended distribution route. | `mise exec -- uv run --frozen python scripts/check_managed_plugin.py ROOT --json` from the SDK checkout finds a missing or empty licence. Decide whether the licence permits the route under [SOP-04](review-risks.md). | No `licence_missing` finding and a recorded decision for the named route |
| 10 | Each skill's two host settings match its single `metadata.invocation` field (absent means `implicit`; `implicit` and `explicit` are the only valid declared values, and any other value is a finding), because a mismatch lets one host fire a skill the other keeps manual. Claude reads `disable-model-invocation: true` in `SKILL.md` frontmatter. Codex allows implicit invocation unless `agents/openai.yaml` sets `policy.allow_implicit_invocation: false`. [Recover by finding](../reference/authoring-details.md#invocation-recovery). | `mise exec -- uv run --frozen python scripts/check_managed_plugin.py ROOT --json` from the SDK checkout | No `invocation_claude_disagrees`, `invocation_codex_disagrees`, `invocation_field_invalid`, `invocation_claude_invalid`, `invocation_settings_invalid` or `skill_frontmatter_invalid` finding. This shows the files agree, not that a host honours them; the runtime check is [SOP-08](../evaluate/verify-runtime.md) |
| 11 | Every file under a skill's `references/` is linked from that skill's `SKILL.md` on one line that says when to read it, roughly how large it is and how to read it, because a model that loads a reference blind spends context the task may not need. State the size as an approximate figure, such as "about 1,500 words", and restate it when the reference changes. | `mise exec -- uv run --frozen python scripts/check_managed_plugin.py ROOT --json` from the SDK checkout finds a reference with no link, no condition, no approximate size or no reading mode on one line, a `references/` folder it cannot list, or a `SKILL.md` it cannot read. It recognises phrases such as “when migrating” and “search by heading”. Even “as needed” and “skim” can match. Check that the trigger identifies a task and that the stated size is roughly right. | No `reference_unlinked`, `reference_condition_missing`, `reference_size_missing`, `reference_read_mode_missing`, `reference_dir_unreadable` or `skill_unreadable` finding, and a recorded review of the stated sizes |

**Individual checks.** Rows 2, 8, 9, 10 and 11 use a repository script. When using the table instead of the installed inspection, run this script once from the SDK checkout. With `--json`, match findings on stdout to their rows and read the coverage line on stderr. A completed run exits `2` for findings. A usage error can also exit `2` without assessing the candidate. If coverage is missing, inspect `check_rows()` in that revision or rerun with a verified checkout before crediting any row.

For `manifest_unreadable`, record row 1, leave row 2 unassessed and retain all independent findings. Use the owning validator or review for uncovered rows. For the manual parts of rows 8, 9 and 11, record who decided what, when and against which candidate.

The SDK tests `tests/test_managed_plugin_checklist.py`, `tests/test_reference_notes.py` and `tests/test_managed_plugin_report.py` exercise rows 1 to 4 and 8 to 11 against the [managed plugin template](../reference/templates.md#managed-plugin-template) and a known-bad plugin. Run them whenever this checklist or the commands it names change. A passing test shows the checklist still catches those defects; it does not check your candidate.

**Status.** Give the candidate one of three statuses:

* **Draft:** at least one row is not run. A drafting or authoring handoff may finish here. List the rows not run.
* **Blocked:** every row has run and at least one failed, blocked or is stale. Name each blocking row and its diagnostic.
* **Ready for staging:** every row passed on the same candidate. Continue with [SOP-07](../evaluate/stage-release.md).

**Worked example.** Every row except row 9 passed. Nobody checked distribution rights. Record Draft and list row 9 as unfinished. If the reviewer then finds the licence excludes the intended route, record Blocked and name the restriction. A drafting handoff can finish with checks outstanding. Stage only after every row passes on one candidate.

A missing, failed, blocked or stale row prevents **Ready for staging**. Do not describe a draft or blocked candidate as releasable, even when its tests pass. **Ready for staging** is not release approval. The managed release gates, security review and Jamie's release decision still apply.

## Procedure <a href="#procedure" id="procedure"></a>

Each result below proves only what [What a check proves](../start/concepts.md#what-a-check-proves) says. Run a validator, script or hook only inside the [safe-execution boundary](../reference/status-evidence.md#safe-execution-boundary).

1. **Identify the requirements that apply.** Name the package type, the operation, the host and its version, and the conformance profile. Mark each requirement mandatory or advisory using the [contract register](../reference/contracts-gates.md), because only mandatory requirements block. **Result:** a list where every requirement is marked mandatory or advisory; an unknown contract appears as blocked for the claims that depend on it.
2. **Inspect the files without running them.** Check names, frontmatter, manifests, references, dependency declarations and nested paths against the contract. Sort resources into bundled, external prerequisite and optional. Check archive members and link targets for paths that leave the package root. For plugins, run the [plugin icon acceptance check](#plugin-icon-acceptance). Reading first keeps candidate code from running before you know it is safe. **Result:** every finding names a file and a field, and no candidate code has run.
3. **Check the checker.** Record its owner, version, inputs, what it covers, its side effects and whether the candidate controls it. A checker proves only what it inspects: an allowed-keys check says nothing about value types, and a reference parser says nothing about dependency closure. **Result:** the checker is recorded as safe to run, or the run is recorded as blocked with its reason.
4. **Run the permitted checks.** In the verified environment, record each command, its time, exit code, candidate revision, profile and inputs. Run the [developer metadata check](#check-developer-metadata-for-jamie-owned-packages) alongside structural validation. **Result:** every check has a recorded command, exit code and candidate revision. One skill's pass covers only that skill.
5. **Check delivery when the task authorises it.** Inspect what the target host actually delivered, recording catalogue visibility, explicit invocation and later context loading separately, because a skill can appear in one stage and be missing in the next. **Result:** delivery is recorded for each stage, or recorded as not run with the missing prerequisite named.
6. **Review meaning separately.** Compare the candidate with its sources and intended output. Descriptions, UI metadata, instructions, references and operator guidance must agree, and claimed authorship must match the source and evidence. A structural pass cannot catch a wrong instruction. **Result:** semantic findings recorded apart from structural results, each with its location.

When instructions come from several sources, compare the authorised, observable combination of entry point, selected references, project guidance, tool descriptions and injected reminders. Check for conflicting directions, misleading tool contracts and missing conditions. Record unavailable layers. A source inventory alone cannot establish what the host delivered. Use the [runtime checks](../reference/release-runtime-details.md#trace-a-runtime-decision) for claims about execution.

## Blocking findings <a href="#blocking-findings" id="blocking-findings"></a>

For a Jamie-owned, SDK-managed plugin, each of these blocks acceptance on sight. Record it with its location and stop the dependent claim:

1. `validate-plugin` does not exit `0` on the candidate.
2. Required developer metadata is missing or does not match the recorded profile and category.
3. The icon is missing, unapproved, or its manifest reference does not resolve to a packaged file.
4. A path in the package or archive leaves the package root.
5. A check is recorded as passed without its command, exit code and candidate revision.
6. Evidence from another revision is counted for this candidate.

Every checklist row must still pass before Ready for staging. Beyond the checklist rows and these conditions, a finding is weighed, not an automatic block.

## Not a finding <a href="#not-a-finding" id="not-a-finding"></a>

Check each finding against this list before you record it. A false finding teaches authors to ignore real ones.

* A third-party plugin without SDK-style artwork. Preserve its upstream branding instead.
* A skill whose headings or body shape differ from another skill's. The SDK has no universal body template.
* Length alone. Report a concrete disclosure problem instead, under the [per-skill disclosure check](../reference/validation-details.md#check-progressive-disclosure-for-each-skill).
* A portable-only manifest with no category. That format has no category field.
* A field the selected contract does not require.
* A host-provided tool that is not bundled.
* An advisory warning. Record it as advisory; it does not block.

## Plugin icon acceptance <a href="#plugin-icon-acceptance" id="plugin-icon-acceptance"></a>

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:7fdf0859abdce36323f42372d94ce55785881a3f0f5bba28d89cbfbd1f3fd967 -->

Require an approved icon under this project standard only for Jamie-owned, SDK-managed plugins. Standalone skills do not need a separate plugin icon.

For third-party plugins, preserve upstream artwork and its licence. An absent icon alone does not fail this project check. Apply any independent icon requirement of the selected destination separately.

If an app or host owns the artwork, preserve it, record the owner and supporting contract, and assess the visible result. Mark only the fields outside your control as not applicable.

<!-- /coderabbit-ai-generated:v1 -->

1. **Recognise the task.** Choose a symbol that conveys the plugin’s purpose without a label. Place it beside related plugins. Keep the family’s shapes, spacing and visual weight consistent while making each silhouette distinct. Colour alone must not distinguish two plugins.
2. **Check small sizes.** Preview the final asset at 20 and 32 pixels on light and dark backgrounds, plus the actual host size and mask where known. Check that the symbol remains recognisable, its edges stay clear of the crop and foreground details contrast with the background. Reject clipped, blurred or indistinguishable marks. These preview sizes are local review targets.
3. **Verify delivery.** Confirm reuse rights under SOP-04. For each supported manifest, resolve the logo and composer icon from the packaged root, respecting case. Check that each file exists, decodes and meets the host’s format and dimension limits. For OpenAI interfaces, check `logo` and `composerIcon` wherever supported. One asset may serve both roles. Compare the portable and host manifests where both ship.
4. **Record the decision.** Use the [icon check record](../reference/templates.md#plugin-icon-record) or equivalent evidence tied to the candidate. A missing required asset, invalid reference or failed visual check blocks acceptance. Keep unavailable checks unverified. After an authorised save, recheck the stored artwork and references. Verify installed appearance separately under [SOP-08](../evaluate/verify-runtime.md).

## Check the checker for the decision it supports <a href="#check-the-checker-for-the-decision-it-supports" id="check-the-checker-for-the-decision-it-supports"></a>

Before relying on a consequential checker result, follow the [checker controls](../reference/validation-details.md#check-the-checker-for-the-decision-it-supports), including invalid and legitimate inputs, result types, required/advisory outcomes and actual gate enforcement.

### Exceptions, counting and analysis boundaries <a href="#exceptions-counting-and-analysis-boundaries" id="exceptions-counting-and-analysis-boundaries"></a>

When exceptions, counts or combined results affect the verdict, apply the [analysis and aggregation rules](../reference/validation-details.md#exceptions-counting-and-analysis-boundaries) to the selected task and destination.

### Dated example: No AI Slop 0.1.3 <a href="#dated-example-no-ai-slop-0.1.3" id="dated-example-no-ai-slop-0.1.3"></a>

The [retained example](../reference/validation-details.md#dated-example-no-ai-slop-013) illustrates checker controls and their evidence limits.

### Dated example: Hemingway response-checker boundaries <a href="#dated-example-hemingway-response-checker-boundaries" id="dated-example-hemingway-response-checker-boundaries"></a>

Use the [retained example](../reference/validation-details.md#dated-example-hemingway-response-checker-boundaries) when reviewing numerical extraction or passage-boundary checks.

### Check disclosure for every applicable skill <a href="#check-disclosure-for-every-applicable-skill" id="check-disclosure-for-every-applicable-skill"></a>

For Jamie-authored skills and Jamie-owned plugins using this profile, apply the [per-skill disclosure check](../reference/validation-details.md#check-progressive-disclosure-for-each-skill) to the final candidate and complete included-skill inventory. Run only the mechanical checks and reviews authorised for this assessment. Route behavioural probes to the applicable authorised evaluation/task-verification stage; this structural/delivery SOP does not itself grant execution authority. Keep mechanical results, independent review and task evidence distinct from package-schema validation. Missing, failed or stale evidence required for full adoption or release prevents that acceptance, even if every file and link exists. A bounded structural-review handoff may complete with the downstream probes recorded as not run. The consuming full-acceptance wrapper or admission route must preserve unresolved required outcomes; its invocation needs evidence.

### Dated example: StageShow rehearsal result propagation <a href="#dated-example-stageshow-rehearsal-result-propagation" id="dated-example-stageshow-rehearsal-result-propagation"></a>

Use the [retained example](../reference/validation-details.md#dated-example-stageshow-rehearsal-result-propagation) when a checker can report one result in its message and another in its exit status.

## Candidate and archive closure checks <a href="#candidate-and-archive-closure-checks" id="candidate-and-archive-closure-checks"></a>

When an inventory governs eligibility, absence or removal, or a built artefact exists or staging is requested, apply the [candidate and archive checks](../reference/validation-details.md#candidate-and-archive-closure-checks) for the supported consumer and delivery route. Use them before claiming inventory completeness, package closure or archive readiness. For an advertised capability change, also use the [conditional catalogue, router and user-guidance check](../reference/validation-details.md#reconcile-advertised-plugin-surfaces) where those surfaces exist.

### Read standalone SDK validation and build results <a href="#read-standalone-sdk-validation-and-build-results" id="read-standalone-sdk-validation-and-build-results"></a>

When interpreting an SDK result, use the [CLI result guidance](../reference/validation-details.md#read-standalone-sdk-validation-and-build-results) to distinguish usage errors, typed blockers and build receipts.

### Check developer metadata for Jamie-owned packages <a href="#check-developer-metadata-for-jamie-owned-packages" id="check-developer-metadata-for-jamie-owned-packages"></a>

For applicable Jamie-owned packages, run the [developer metadata check](../reference/validation-details.md#check-developer-metadata-for-jamie-owned-packages) against the final candidate and independently agreed profile/category; preserve upstream authorship and record an unavailable check as blocked.

## Completion evidence <a href="#completion-evidence" id="completion-evidence"></a>

Record structure, composition, reference resolution, disclosure design, semantic review, observed host delivery and task behaviour as distinct checks, with their own current scope and evidence. Complete explicit-entrypoint delivery does not establish automatic selection, useful behaviour or comparative benefit. Count assertions separately from cases, contexts and file comparisons. Required-resource presence and complete text delivery do not prove comprehension.

## Recovery and stop points <a href="#recovery-and-stop-points" id="recovery-and-stop-points"></a>

If a validator fails, inspect the error, input and possible side effects before any retry. Correct only justified defects in scope. Missing dependencies or isolation block execution, not static inspection. Return to SOP-02 after an authorised candidate change.

## Related guidance <a href="#related-guidance" id="related-guidance"></a>

[Principles and requirements](../reference/active-rules.md): R19/R20/R21/R22/R23/R45/R46/R53. [SOP-04](review-risks.md) covers execution/distribution risks.
