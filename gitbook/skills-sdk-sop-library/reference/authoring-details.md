# Authoring details and examples

**Form:** Reference

**Status:** Retained guidance and examples; no new operational checks · **Revised:** 20 December 2026

Open the section relevant to the task routed from SOP-01, SOP-02 or SOP-02a. These sections retain their original operative wording and historical evidence limits; the dated Transcript to Skill heading has an explicit link anchor. Moving them here does not add a required stage or change execution, installation or release authority.

**Source and return route:** [SOP-01](../author/draft-skill.md).

## Choose a body shape from the job <a href="#choose-a-body-shape-from-the-job" id="choose-a-body-shape-from-the-job"></a>

These original specimens show complete instruction bodies within their stated scope. They omit package metadata and host configuration, and are not installable candidates or executed tests. Choose the form that makes the next consequential decision clear. The headings and filenames are illustrative.

### Reference: preserve release-note facts <a href="#reference-preserve-release-note-facts" id="reference-preserve-release-note-facts"></a>

**Job:** Help an author decide what supplied change evidence permits them to say. A reference fits because the author needs facts and limits while writing; the skill need not add a separate workflow. All its operative guidance is in this body, with no supporting file to load.

**Example body:**

> Use this reference when drafting or reviewing release notes from supplied changes. It governs factual support and preservation. Publication, code changes and test execution remain outside its scope.
>
> A supplied release date can be stated as supplied. An absent date remains unresolved. Keep migration deadlines, required actions and warnings with the changes they qualify. If two sources disagree, identify the conflict and continue with unaffected material.
>
> Attribute a supplied test result to its report and recorded environment. It supports that reported result; it does not establish a new run or success elsewhere. Keep proposed work visibly separate from completed changes.
>
> Apply the destination's required format. Within that format, prefer wording the intended reader can act on. Style changes must preserve identifiers, conditions, uncertainty and attribution.
>
> The result is an accurate draft or located review findings, with unresolved facts visible. Existing wording that meets these conditions can remain unchanged. A legitimate exception is an explicitly requested planning draft: it may describe intended changes, provided their proposed status survives the final wording.

**Decisive choice:** Establish factual support before polishing the release announcement. Making an unsupported claim sound clearer would still leave the main defect unresolved.

### Routed workflow: review or draft release notes <a href="#routed-workflow-review-or-draft-release-notes" id="routed-workflow-review-or-draft-release-notes"></a>

**Job:** Select the appropriate writing action from the user's request. This form fits when review and drafting share a subject but have different allowed effects. The specimen contains its entry body and both required route cards below; a real package must supply the files its pointers name.

**Example entry body:**

> Work on the named release notes and supplied changes. Carry forward the requested mode, source identity, protected wording and allowed output location.
>
> For findings-only review, read `review.md`. For a new draft or an authorised edit, read `draft.md`. These cards are required only on their respective routes. Reuse an already settled mode; ask only if an unresolved choice changes the action. If the user only asks which route applies, recommend the route and stop before dispatching work.
>
> Any supplied style guide is optional unless the brief or destination makes it required. Its absence does not block factual review. A missing required route card prevents dispatch on that route; report the missing resource and continue independent work within scope.
>
> Return the selected route's result and actual check limits. Routing creates no additional authority to edit, execute tests or publish.

**Required review card, `review.md`:**

> Compare the named candidate with the supplied changes. Locate unsupported claims, missing material warnings and altered conditions. Each finding identifies the passage, supporting evidence, reader impact and proposed correction. Leave files unchanged. Finish with findings, or a supported no-findings result, and the limits of the inspected evidence. A request for an alternative wording remains review output unless applying it is also authorised.

**Required drafting card, `draft.md`:**

> For a new draft, write from the supplied changes. For an edit, change only the authorised passages and preserve unrelated material. Retain the destination's required format, exact identifiers, warnings, conditions and unresolved facts. Compare the final text with those inputs after style changes. Return the draft or permitted edit, the checks actually completed and remaining gaps. If the existing text already serves the brief, unchanged is a valid result. Stop before publication.

**Decisive choice:** Select the mode before taking an action with effects. Review-only work reaches a complete result without silently becoming repair work.

### Use a wrapper or script only when it earns its place <a href="#use-a-wrapper-or-script-only-when-it-earns-its-place" id="use-a-wrapper-or-script-only-when-it-earns-its-place"></a>

A thin wrapper can route one bounded job to an existing maintained capability. It must carry the caller's inputs, constraints and return boundary, and establish that the dependency is available. Copying the whole downstream procedure would create another owner to maintain.

A script-backed procedure fits a task with a useful executable operation. Use the existing [script and dependency guidance](authoring-details.md#scripts-and-dependencies-where-the-job-needs-them) to define its actual runtime, inputs, effects, outputs and failure interpretation. The two specimens above require neither a wrapper nor a script. These are alternative forms, not a requirement to produce four versions.

### Replace a vague judgement with a decision <a href="#replace-a-vague-judgement-with-a-decision" id="replace-a-vague-judgement-with-a-decision"></a>

“Review the skill's references thoroughly” leaves the completion boundary unclear. A more useful instruction is:

> Identify the task routes that need supporting material. For each required resource, establish whether it is bundled or supplied by a named external prerequisite. Locate a missing resource against the route that needs it. Keep optional aids optional. State which contents were inspected and which loading or runtime claims remain unverified.

This applies R5/R8/R30. It defines inspectable work without claiming that presence proves loading or that this wording improves performance.

## Adapting an upstream skill <a href="#invocation-examples" id="invocation-examples"></a>

Use these examples when choosing what to carry into a managed plugin. The last column shows mistakes an adapter could make. The upstream projects follow their own contracts.

| Upstream example | Preserve in the managed skill | Avoid |
| --- | --- | --- |
| [Emil’s animation review](https://github.com/emilkowalski/skills/blob/82d613b20ae1ef6e8c1951232d8f8edabf784f95/skills/review-animations/SKILL.md#L1-L5) and [pstack’s verification generator](https://github.com/cursor/plugins/blob/37a77f767cd0a409a746e00bff005f6a9166d218/pstack/skills/create-verification-skill/SKILL.md#L1-L5) disable automatic selection in Claude. | If the brief calls for deliberate selection, set `metadata.invocation: "explicit"` and [prepare both host settings](../author/draft-skill.md#choose-how-each-skill-is-invoked). | Copy only the Claude flag. Even if both host settings agree, row 10 checks each against the declared route, which defaults to implicit. |
| [HumanLayer’s RPI](https://github.com/humanlayer/skills/blob/4d69d20f6e9b57b4fcf0d501ccfb1be961f0f329/plugins/rpi/skills/rpi/SKILL.md#L1-L20) asks for explicit selection in its description. Its separate show-me skill [sets the Claude flag](https://github.com/humanlayer/skills/blob/ca7c8088db69e315a8b2deea43820270457f8f3c/plugins/show-me/skills/show-me/SKILL.md#L1-L6) and [the Codex policy](https://github.com/humanlayer/skills/blob/ca7c8088db69e315a8b2deea43820270457f8f3c/plugins/show-me/skills/show-me/agents/openai.yaml#L1-L2). | Check the prepared files, then verify selection separately under [SOP-08](../evaluate/verify-runtime.md). | Treat the description or a passing file check as proof that a host honours the request. |
| [Matt Pocock’s writing guide](https://github.com/mattpocock/skills/blob/6634aff3416b6cd9cc6ac825ab68349096ff35eb/skills/productivity/writing-for-agents/SKILL.md#L6-L16) points skill authors to a specialist reference. | [Name the decision that needs the reference](#reference-trigger). | Load every reference for unrelated writing tasks or assume the entry point alone supplies the method. |
| [pstack’s old name](https://github.com/cursor/plugins/blob/36cecbf2b5089b275254d59cb4612d6f96f00fbd/pstack/skills/poteto-mode/SKILL.md#L1-L5) contained a space. [The authors report](https://github.com/cursor/plugins/commit/a968159326d1fc6b7d483491ec5c457986a20af2) that Claude Code parsed only part of the command while Cursor used the folder name. | [Match the folder and frontmatter name](https://github.com/cursor/plugins/blob/a968159326d1fc6b7d483491ec5c457986a20af2/scripts/generate-pstack-harness-trees.mjs#L92-L95) in the managed copy. Check callers after a rename. | Put a display label such as `Release Review` in `name` for the folder `release-review`. A host display field can keep the label. |

### When to load a reference <a href="#reference-trigger" id="reference-trigger"></a>

For a long reference, put a short contents list at the top so a partial read reveals the available sections. Link directly to the relevant heading when only one section matters. A second index should never be the only route to a required file.

These fictional notes both contain a condition, size and reading mode. Only the first tells the agent which decision needs the file.

* When a public API change breaks compatibility, use `references/migration.md` to identify consumer changes. About 900 words. Search by heading.
* As needed, skim `references/migration.md` (about 900 words).

Skip the guide for a private rename. If it is missing during a breaking change, flag the migration decision as unresolved and continue independent work. Keep optional aids optional.

### Recover from an invocation finding <a href="#invocation-recovery" id="invocation-recovery"></a>

Use the [row 10 finding](../author/check-package.md#managed-plugin-checklist) to choose the next action for a managed skill. After changing the field or repairing malformed settings, [prepare both hosts](../author/draft-skill.md#choose-how-each-skill-is-invoked) even if the files now agree. Repeat row 10 and refresh stale evidence.

| State | Action |
| --- | --- |
| Field absent | The default is implicit. If both hosts restrict selection, report **both** disagreements. If the brief requires manual selection, set `invocation: "explicit"` under `metadata` before preparing the files. Otherwise preserve implicit intent. |
| Invalid field or unreadable frontmatter | Resolve the intended route from the brief and correct the invalid input. Never infer a default from a parse error. |
| Malformed host setting | Repair only the malformed setting. Preserve unrelated policy and skill content. |
| Valid settings disagree with the field | Preview with `skills-sdk prepare-invocation SKILL_ROOT`. Once authorised, add `--apply` and repeat row 10. |
| Files agree | Record file agreement. Use [SOP-08](../evaluate/verify-runtime.md) for selection and loading evidence on each host and release. |

## Turn a correction into a scoped improvement <a href="#turn-a-correction-into-a-scoped-improvement" id="turn-a-correction-into-a-scoped-improvement"></a>

In this fictional example, a user shortens one menu transition and explicitly says it delays moving between menus. The observed change and stated reason support a correction to that interaction. They do not establish a preferred duration for every animation.

First inspect the existing guidance for this product's menu navigation. If it already preserves immediate access to the next item, determine whether the guidance reached the worker, whether its condition was understood and whether the implementation followed it. Adding stronger wording would not repair an unloaded reference.

If a reusable product preference is supported, put it with the menu-navigation guidance: preserve access to the next item while the transition plays. Keep the user's stated reason distinct from an inferred explanation. If a stable input-blocking condition can be detected, consider a check at the owning component; otherwise retain a clearly anchored interaction review. A proposed check needs later authorised execution and a result consumed by the relevant acceptance decision.

Use a legitimate neighbour to constrain the lesson: an animation that communicates an otherwise unclear state change may still be useful if it preserves interaction. Retain that case alongside the reported failure. Follow the [existing improvement method](evaluation-recovery-details.md#improve-from-observed-results) for adoption; a single correction alone does not prove recurrence or a universal rule.

## Distinguish the problem before naming the skill <a href="#distinguish-the-problem-before-naming-the-skill" id="distinguish-the-problem-before-naming-the-skill"></a>

Start with the user's examples and required conclusion. “Check this skill” may mean inspecting package structure, reviewing instruction meaning or observing an agent complete a task. A valid package, a coherent instruction set and a successful task run require different evidence.

Use the available context to select the job. If it remains consequentially ambiguous, ask which conclusion the user needs and what evidence is available. That answer determines the input, operation and completion claim. For example, a structural report alone supports a bounded packaging conclusion; it cannot establish successful task behaviour.

Keep terminology that changes this decision. A related-field analogy may help explain it, but state where the comparison stops: a document linter can illustrate structural checking, while its checks say nothing by themselves about the truth or usefulness of the content. No glossary, fixed term count or extra stage is required.

For the pinned sources and adaptation limits, see the [11 December comparison record](changelog.md#skill-authoring-comparison-2026-12-11).

## Preserve meaning through final assembly <a href="#preserve-meaning-through-final-assembly" id="preserve-meaning-through-final-assembly"></a>

For substantive drafting or editing, compare the final candidate with the brief and actual source, after applicable style and presentation work. Preserve actors, quantities, units, chronology, conditions, negation, uncertainty, attribution, commitments and exact technical strings. Carry material exceptions into summaries and examples: a rule to capture actionable failures must not become “capture every error”. Distinguish an adopted local convention from an external requirement and keep its source/version clear. A shorter answer is not automatically better, and unchanged is valid when the source already serves the task. Do not impose a reduction quota or universal correction-pass count.

Recheck affected titles, summaries, examples, tables, captions and images against the same final text. A changed depicted claim makes the dependent asset stale until checked or corrected within authority; changing its caption alone cannot repair a contradictory drawing. Keep untouched material and valid historical observations. Distinguish a conceptual illustration from an observed interface and an exact-graphics specification from its rendered verification.

Keep maintenance fixtures, hidden criteria and prior outputs outside ordinary runtime loading. Label teaching examples as examples rather than executed successes. Preserve syntax and meaningful line breaks when capturing technical sources: flattening `//` comments can change the code. Mark excerpts and illustrative fragments accurately without requiring every illustration to compile alone. References must be reachable on every applicable branch; unchanged guidance may be reused only when already read completely and still available in context. A list of researched sources or a smaller byte count does not establish independent corroboration, lower token cost or better behaviour. Record useful adaptations, overlap and rejected mechanisms proportionately rather than copying source conventions wholesale. See [source governance](governance.md).

For Jamie's distributions, identify the creator and current maintainer in a supported location under the [authorship and attribution convention](governance.md#authorship-and-attribution). Use **Jamie Scott Craik** for the role he actually holds as originator or maintainer; **brAInwav** may separately identify the publisher or brand. An adaptation retains original attribution and describes Jamie's changes. Credit specific sources, revisions and contributions actually used; distinguish original authors, contributors whose work was adapted and the reviewer of a stated revision. Use the [shared attribution record](templates.md#authorship-and-attribution-record) where useful. There is no universal `author`/`credits` field or `CREDITS.md` requirement. Credits do not establish endorsement, execution authority, loading or performance.

**Source and return route:** [SOP-01](../author/draft-skill.md).

## Scripts and dependencies where the job needs them <a href="#scripts-and-dependencies-where-the-job-needs-them" id="scripts-and-dependencies-where-the-job-needs-them"></a>

Give each script its runtime/input contract, purpose, output/exit expectations, required file modes where applicable and useful failure diagnostics. Declare dependencies in their owning manifest or supported host overlay; follow the selected contract's version/pinning/provisioning policy rather than requiring a universal duplicate version list. Static review checks consistency and relevant prerequisite handling; it does not install or run the script.

Keep the default script summary short. Show the outcome, scope, failures and where to find the complete evidence. Preserve structured output, exit status and diagnostics for the caller. If a result is truncated, name the missing coverage and retrieve the complete record before claiming a pass. Never discard findings to meet a size target.

For scripts with consequential effects, distinguish required from optional operations and completed, partial and failed outcomes. Describe input validation, preservation of unrelated data and retry or interruption recovery where they matter. Define completion through a positive postcondition appropriate to the claim: service readiness does not establish that the requested record was written. The exit status and final message must agree with the operations completed; an unsuccessful required write cannot be reported as completed. Preserve the primary result through wrappers, cleanup and summaries; successful cleanup cannot erase a failed required operation. Record material cleanup failures separately. Retain relevant results, scope, omissions and supporting evidence before reducing the display, within authorised access and retention limits. Identify proportionate error-path fixtures for authorised checking, using disposable files and controlled substitutes for external services where appropriate. A person's first run is not a substitute for those checks; retain untested paths explicitly rather than presenting planned tests as executed evidence.

**Worked example — uncertain acknowledgement:** A create request can succeed while its acknowledgement is lost. Preserve the unknown outcome until supported readback or reconciliation establishes it. Use a supported recovery path before choosing further effects: readback/reconciliation, or replay of the same operation under verified provider idempotency semantics. Verify any compensation. A missing response alone does not establish failure.

Choose preflight when required by the contract or justified by the actual failure risk. Record what it checks and cannot check. Treat the reported dependency-failure evidence as scoped field evidence, not proof that preflight universally improves behaviour. Installation and candidate execution each require their own authority. See [creation](../author/create-plugin.md) and [portable/host distinctions](portability-hosts.md).

**Source and return route:** [SOP-02](../author/update-plugin.md).

## Change impact and review validity <a href="#change-impact-and-review-validity" id="change-impact-and-review-validity"></a>

For material changes, use the actual supplied diff/revisions and trace each changed reader contract to its owning instructions, references, examples, output assets and checks. Before narrowing supported inputs or behaviour, establish the consumer boundary: local usage alone may omit supported external or dynamic consumers. A closed internal consumer set may justify narrowing when that boundary is established. A valid empty discovery result establishes only that the declared method found no matches within its inspected scope; it does not by itself establish semantic absence. Record a supported outcome: **update** where owning guidance needs correction; **no impact** where inspected evidence supports unchanged or already-covered behaviour; **unresolved** where the contract, baseline or necessary evidence is missing. An empty diff or internal-looking filename is not proof of no impact. Narrow corrections stay narrow.

For affected handoffs, compare what the producer emits with what the consumer expects, including material numbers, ordering, prohibitions and unresolved assumptions. A complete planning artefact is not automatically an executable task. Required-resource presence does not prove loading or use. If retiring a check, assess the independent behaviour and risks it still covers before calling it redundant. Replacing a constraint's comment, rule or check does not retire the requirement. Preserve each still-applicable obligation until its replacement is verified or an authorised decision removes it; declining a replacement does not itself authorise removal. Obsolete or genuinely redundant material may still be deleted.

Distinguish current descriptive guidance, normative contracts, accepted historical records and proposed decisions, including when they coexist on one page. Correct current guidance against its supported version; preserve what a historical record actually decided or observed under its amendment policy. New code does not establish a new approval date or superseding decision. Leave material contract/implementation conflicts explicit rather than choosing a convenient source.

A check remains applicable only while its consequential reviewed dependencies are unchanged or have a justified non-material change. Bind the relevant source/task fixtures, criteria, required references, checker and configuration through the [existing check record](templates.md). Keep historical outcomes intact and mark current applicability separately. Recheck affected claims after the last invalidating edit, including later style/asset changes; use SOP-06 for first-run and rerun lineage.

### Carry rule exceptions through the affected path <a href="#carry-rule-exceptions-through-the-affected-path" id="carry-rule-exceptions-through-the-affected-path"></a>

When a rule or permitted exception changes, trace it through the owning instructions, required references, examples, checker branches, completion criteria and destination copies actually affected. Reconcile operative guidance under an override; do not leave a superseded rule looking independently current. Preserve designated quotations and dated decisions accurately, with a clear historical/non-reuse note where a former example is no longer suitable for new output. A personal style preference is not an external format requirement.

Bind the consuming verdict to the final candidate after cuts, style passes or other material repairs. A refused, errored, stale or missing required check must reach that decision; it cannot become a clean pass merely because other checks pass. A permitted manual fallback records what was actually compared and remains distinct from an executable pass. A genuinely inapplicable check needs its mode/destination reason. Continue independent work while the dependent conclusion remains unresolved.

The [1 November voice-merge source review](changelog.md#id-1-november-voice-merge-review-and-amendment) illustrates these controls. It is source evidence, not an executed failure or a runtime certification.

### Dated example: Transcript to Skill 0.3.0 <a href="#dated-example-transcript-to-skill-030" id="dated-example-transcript-to-skill-030"></a>

The retained report describes two demonstrated omissions: changing an acceptance rubric could escape the previous review binding, and removing a linked verification record was not detected. The repair binds the acceptance cases, outline and declared supporting instructions alongside existing reviewed inputs, while checking required verification-record existence separately. Mutable result records stay outside the reviewed input hash set to avoid circular hashes. Legacy reviews retain their historical outcome while exposing unresolved/current review applicability; they are not silently renewed.

This example is supplied historical evidence of a specific checker repair, not a universal bundle schema or a fresh test. The [evidence register](changelog.md) identifies the source. A proportionate acceptance case is to change only one reviewed dependency or remove one required record and check that the dependent claim no longer receives clean clearance; execution still needs its own authority.

### Deliberate delivery profiles and preserved examples <a href="#deliberate-delivery-profiles-and-preserved-examples" id="deliberate-delivery-profiles-and-preserved-examples"></a>

A shared skill can have deliberate differences in default intensity, reporting or counting method across its packaged and contained versions. Record the selected profile and propagate shared preservation requirements without assuming every copy must be identical. Carry the caller's scope, protected wording, intended author, requested intensity and output through a delegated pass. A host label or matching source text does not establish that a host delivered or exercised the skill.

The 1 November Hemingway review illustrates this distinction: the Office document supplies a proportionate clarity default, while the inspected package supplies a stronger concision default. Both can preserve the same meaning. It also identifies a teaching example that removes a temporal opening without establishing redundancy; retain the time cue or state the supported assumption, and align its fixture explanation. Treat this as a source-review finding, not an observed editing failure. See the [dated source record](changelog.md#id-1-november-hemingway-review-examples).

### Review a help article revision <a href="#review-a-help-article-revision" id="review-a-help-article-revision"></a>

Find the reader’s existing route using their task wording or the exact error, where help search is available. Open the relevant results before deciding to revise, link to or add guidance. Check the affected role, platform and completion state. If the change alters a pictured control or result, compare the retained screenshot with the verified interface state and locate any replacement. If translated variants exist, record which need the change and distinguish a verified fallback from a completed translation.

### Help users choose the skill and recognise its result <a href="#help-users-choose-the-skill-and-recognise-its-result" id="help-users-choose-the-skill-and-recognise-its-result"></a>

Where a skill needs separate user guidance, explain the job it serves, when to choose it, the closest useful alternative and the inputs or access needed. Describe the result in the user's work and the next route if it is incomplete. Keep implementation detail only when it changes a user's decision.

For the release-note review specimen, useful guidance would say: “Choose review when you want findings on existing notes. Choose drafting when you want new wording or an authorised edit. Supply the notes and change evidence. A completed review gives located, supported findings and next actions, or a justified no-findings result, with the limits of the inspected evidence.” This is illustrative guidance, not a captured outcome.

Use actual support questions or observed confusion to decide whether an FAQ earns its place. Keep it short or omit it when that evidence is thin. Keep prerequisites and the main task in their owning instructions. Preserve required attribution and reuse notices in the delivered material. A small skill may need no separate guide; do not add one merely to match another collection's format.

## Integration adaptations <a href="#integration-adaptations" id="integration-adaptations"></a>

**Source and return route:** [SOP-02a](../author/create-plugin.md).

### Check the intended host when adapting an integration <a href="#check-the-intended-host-when-adapting-an-integration" id="check-the-intended-host-when-adapting-an-integration"></a>

When adapting an upstream integration for another host, identify which part runs unchanged and which part the new package supplies. Check the upstream reuse terms, target-host package and pinned dependency before making a compatibility claim. Record package save, workspace startup, target-host installation and intended service connectivity as separate observations. Use the [DBHub verification example](../evaluate/verify-runtime.md#verify-a-database-integration) to choose checks for each claim.
