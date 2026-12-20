# Source, change and private-distribution governance

**Edition:** 0.1 · **Status:** Editorial/source-reviewed draft · **Prepared:** 22 October 2026 · **Revised:** 18 December 2026

**Form:** How-to

This reader edition explains the operating procedures. Use the SDK contracts for executable behaviour and the relevant host documentation for installation and display.

## Source ownership <a href="#source-ownership" id="source-ownership"></a>

* Skills SDK SOP owns the inspected authoring guidance and links to the active rule reference.
* Skills Research and Evidence retains historical records and detailed qualifications. Access requires separate permission.
* Check the version-specific SDK and host contracts before following a command. The quickstart uses the bundled synthetic skill.

## Make an authorised change <a href="#make-an-authorised-change" id="make-an-authorised-change"></a>

1. Identify the affected reader task and owning source. Determine whether the request permits review or editing. Expected result: a bounded change, with unrelated material preserved.
2. Inspect the current source and relevant contract before drafting. Record conflicting or missing evidence. Expected result: changed claims have current support or an explicit limitation.
3. Edit the owning content through its established workflow. Preserve R identifiers, evidence labels, scope, exact strings and historical status. Expected result: no duplicated competing rule register or invented implementation guarantee.
4. Review technical accuracy and reader route, then make one proportionate British English clarity/fidelity pass. Expected result: prerequisites, actions, results and recovery remain intact.
5. Recheck affected links, saved content, rendering and access after the authorised save. Expected result: source editing, synchronisation, preview and publication are separately reported.

Changing these files does not alter the GitBook site, its access settings or any sync integration. Treat site publication and changes to the source of truth as separate decisions.

### Admit a change only for an observed failure <a href="#admit-a-change-only-for-an-observed-failure" id="admit-a-change-only-for-an-observed-failure"></a>

Add or strengthen SOP guidance through maintainer adoption as described below, or in response to an observed failure: a real candidate, session or check where following the current SOPs produced a wrong or missing result. Record what ran, what the SOPs led to and what should have happened. A comparison with other skill collections, or "it would be better if", suggests where to look; it does not by itself justify new text, because every added line must be read and kept current. Corrections, removals and clarity edits that keep meaning need no observed failure.

The maintainer may also adopt a rule without an observed failure, when the aim is the best version of the plugins and skills rather than a repair. Record it in the changelog as adopted by the maintainer and untested, name the source that suggested it, and list it as unenforced where nothing checks it. A later observed failure can then confirm, tighten or remove it.

The maintainer may also adopt a rule without an observed failure, when the aim is the best version of the plugins and skills rather than a repair. Record it in the changelog as adopted by the maintainer and untested, name the source that suggested it, and list it as unenforced where nothing checks it. A later observed failure can then confirm, tighten or remove it.

Before adding the change, check the [out-of-scope record](out-of-scope.md). An idea already rejected there needs new evidence, not a new argument.

### Fix the failure at the strongest level <a href="#fix-the-failure-at-the-strongest-level" id="fix-the-failure-at-the-strongest-level"></a>

This applies R33 ("fix it in structure"). Choose the first level that works, because a rule nobody enforces is skipped without any failure:

1. Make the mistake impossible, for example with a template that already carries the required fields.
2. Block it with an SDK command, schema or CI check whose message names the fix.
3. Catch it with a test, such as a known-bad fixture the check must reject.
4. Write it as SOP guidance. Use this only for judgement no check can make, and say in the change record why no check works.

### Write SOP text <a href="#write-sop-text" id="write-sop-text"></a>

Write each procedure step as a command the reader can carry out, because a qualifier such as "where applicable" gives an agent nothing to act on. Give each requirement that is not self-evident one reason, so the reader can handle a case the text does not cover. State the limits of a result once, in [What a check proves](../start/concepts.md#what-a-check-proves), and link to it instead of repeating them at each step. End every step with a **Result** someone can check: a recorded value, a file, an exit code or a named status, not a quality such as "bounded evidence". Put dated examples on reference or changelog pages, not in how-to pages.

The SDK test `tests/test_sop_structure.py` enforces the mechanical part: every procedure step ends in a **Result**, each at-a-glance list matches its procedure, no section headed "Dated example" on a how-to page runs long (dated examples in ordinary prose or under other headings are left to the reviewer), and every R rule has a name. Positive wording, reasons and plain style stay with the reviewer.

When a change adds guidance at level 4, list it as unenforced in the change record. The [managed plugin checklist](../author/check-package.md#managed-plugin-checklist) shows which of its rows are enforced by a command or script and which remain judgement.

### Final text, assets and historical meaning <a href="#final-text-assets-and-historical-meaning" id="final-text-assets-and-historical-meaning"></a>

Identify the canonical reader route before adding guidance; revise or link existing material where it already owns the answer. Keep current guidance, normative contracts, accepted historical records and proposed decisions distinct. A newer implementation does not silently supersede a recorded decision. Preserve dates and source qualifications; record material unresolved contract/implementation differences.

After a material edit, check affected summaries, tables, examples, citations, images, captions and alt text against the same final version. Keep unaffected assets and stable identifiers. Mark a depicted claim's changed asset stale until checked or corrected within authority; a caption-only edit cannot repair an inaccurate drawing. Review requested platform/role/version routes and affected shared media or language variants when they exist, not as a mandatory whole-site audit. Rendered layout, search/findability and real reader success require their own observations. A text transcription of an image is not visual inspection, and a conceptual diagram is not observed runtime behaviour.

Keep substantial sourced claims traceable to the particular work/version and locator actually inspected. A later publication needs its own attribution; a missing link is a traceability gap, not automatic proof that content was unread. Keep opening and closing conclusions within the inspected scope. File existence, formatting and citation syntax do not establish claim support.

## Authorship and attribution <a href="#authorship-and-attribution" id="authorship-and-attribution"></a>

For skills and plugins Jamie distributes, identify the original creator and current maintainer in supported metadata or accompanying documentation. Use **Jamie Scott Craik** consistently for work he originates and roles he actually performs; **brAInwav** may identify the publishing brand separately. One person can hold both creator and maintainer roles. For adapted work, preserve the original authorship and describe Jamie's adaptation or maintenance contribution rather than replacing the original credit. Apply the same principle to included references, scripts and assets.

| Role                           | What the credit establishes                                                                                   |
| ------------------------------ | ------------------------------------------------------------------------------------------------------------- |
| Author or creator              | Who originated the identified work; distinguish original work from an adaptation.                             |
| Maintainer                     | Who maintains the current version; this can differ from the original author.                                  |
| Credited contributor or source | Whose specific material or method was used, with the extent of the contribution.                              |
| Reviewer                       | Who actually reviewed the identified revision and scope; do not imply review of later changes or endorsement. |

For copied or adapted material, record **who, the source and inspected revision or dated version, what was used, and what changed**. Give a stable source locator where available and describe unresolved provenance accurately. A source citation alone does not make its author a co-author. Keep credits factual: a person's name does not grant execution authority, appoint an operational approver, cause a dependency to load or establish quality. Do not use attribution to impersonate a source author or imply their endorsement.

Keep short identity information in fields permitted by the selected contract and fuller credits in an existing README, a concise skill section or a meaningful `CREDITS.md`. Do not create empty credit files. Under the [Agent Skills specification](https://agentskills.io/specification#metadata-field), `metadata` is optional and its values must be strings; custom `author` or `credits` keys are conventions, not required standard fields or a promise of host display. Under [Agent Plugins 1.0.0](https://agent-plugins.org/specification), the optional `author` object permits only `name`, `email` and `url` string fields. Put extra role or credit detail in accompanying documentation or another explicitly supported field. Other manifest formats follow their own selected contracts. The identity convention here is local guidance for Jamie's distributions, not an additional external schema requirement; do not invent contact details to fill optional fields.

Carry relevant credits and required licence/notice material in each unit actually distributed. A skill delivered separately through an authorised route must retain the attribution for material it includes, even when its parent repository has fuller credits. Check the delivered contents and credit-file links under [SOP-03](../author/check-package.md); permission to distribute and applicable reuse terms remain separate decisions under [SOP-04](../author/review-risks.md) and [SOP-07](../evaluate/stage-release.md). Attribution is not a new grant of reuse rights or a runtime dependency.

Describe AI assistance truthfully when useful to readers; it is not a compulsory declaration. For example, when accurate: “Developed with AI assistance; direction, review and release decisions maintained by Jamie Scott Craik.” This does not appoint the unassigned standing roles in the [authority record](decision-authority.md). Use the small [authorship and attribution record](templates.md#authorship-and-attribution-record) where needed.

### Approved public author details

Use **Jamie Scott Craik** for the author or developer role he actually holds and [https://jscraik.com](https://jscraik.com) as the approved public homepage in supported author URL and website fields. Preserve existing third-party attribution and licences. Omit personal email and other private contact details unless Jamie explicitly approves their inclusion. Do not invent contact details or infer reuse rights from the homepage. Read back saved metadata and check the displayed website link separately; a manifest URL does not prove that the listing resolves it. This carries the existing public-author convention from the source SOP, not a new distribution grant.

## Privacy and reuse <a href="#privacy-and-reuse" id="privacy-and-reuse"></a>

Private access must be verified at the actual destination, including applicable site/space/member/link settings. Unpublished status alone is insufficient. Test the intended reader route without widening permissions. An editor's successful access does not establish another reader's access.

Before saving or exporting, inspect all included files and resolved content. Exclude secrets, signed access URLs, raw private transcripts, unnecessary personal details and private recording identifiers. Preserve necessary attribution and licences; check reuse permission separately. A digest establishes identity, not safety or distribution rights.

Inspect saved content and final exports for service-added author metadata, duplicated references and hidden content. Essential warnings and steps must remain visible without opening folds or switching tabs. For unsupported interactive content, provide complete text alternatives.

If unintended exposure is suspected, stop further distribution, establish actual effective access and apply only authorised containment. Restricting or deleting a page cannot guarantee recall of cached or downloaded copies. Report what is known without claiming a breach or credential compromise merely from a locator.

## Review triggers and readiness <a href="#review-triggers-and-readiness" id="review-triggers-and-readiness"></a>

A new model, or a new prompting guide, from the vendor of a [target model](target-models.md#default-target-profile) triggers a review of that page and the skills written against it, under R51 (*Recheck after model changes*).

Review affected guidance after a material SDK, host, model, dependency, policy or source change. A wording edit is not renewed runtime verification. Preserve useful older records with their original dates and status; do not promote historical results into current proof.

Before calling the site reader-ready, check navigation, internal links, required reference access, representative reader roles and the rendered result. Inspect an actual export before claiming static delivery works. If a required source is inaccessible, bring the authorised necessary guidance into the reader's route or retain a documented blocker; do not broaden access silently.

## Maintaining the principles framing <a href="#maintaining-the-principles-framing" id="maintaining-the-principles-framing"></a>

Keep current navigation organised around applicable principles, enforceable requirements and task-dependent techniques. Preserve the stable R identifiers, complete operative register, evidence labels, sources and historical names. Change a requirement only through its owning authority; a clarity edit or principle summary cannot relax privacy, security, permissions, format contracts or a documented task-specific execution hold. Do not rewrite historical research labels to imply later proof.

## Source synchronisation and drift ledger <a href="#source-synchronisation-and-drift-ledger" id="source-synchronisation-and-drift-ledger"></a>

Use this section for documentation distribution. Follow [SOP-07](../evaluate/stage-release.md) for plugin release decisions.

For each authorised documentation update, identify the owning source/revision or retained digest, destination base and resulting revision, date, exact changed scope, reviewer and unresolved differences. Compare affected claims before saving and read back the saved destination. Use the [authority matrix](decision-authority.md) to distinguish the recorded SOP maintainer and reviewers from any unresolved technical synchronisation or consequential approval role. The current bounded reconciliation request does not create a standing automation or new operational appointment. Recheck after material source changes, without inventing a fixed schedule or background job.

Keep internal change records and provider identifiers in the authorised record system. In public guidance, describe what changed, the source and what readers can verify.

## How to use historical evidence <a href="#entry-page-notes-retained-on-7-december-2026" id="entry-page-notes-retained-on-7-december-2026"></a>

Check the date and scope of each result. For the decision you are making now, follow the [authority guidance](status-evidence.md#evaluation-authority).

## Repeatable authoring and checks <a href="#repeatable-authoring-and-checks" id="repeatable-authoring-and-checks"></a>

Use the [decision pattern in Start here](../start/#use-the-same-decision-pattern-with-detail-suited-to-the-task) to connect inputs, authority, action, expected results and recovery. The procedures apply it to different component roles; the [check records](templates.md) retain evidence, and the [contract register](contracts-gates.md) identifies which part of the pipeline owns each kind of check. Use only the detail the task and its applicable requirements need.

The [source register](changelog.md), under **1 November repeatable authoring and enforcement amendment**, records the adaptations and evidence limits. No comparison has established that the guidance improves results.

## Change history <a href="#change-history" id="change-history"></a>

Dated amendments, evidence registers and review records are in the [SOP library changelog](changelog.md). Add new entries there, newest last, and keep this page to current policy.

### Moved sections <a href="#moved-sections" id="moved-sections"></a>

These sections moved to the changelog on 18 December 2026. Each old link to this page still lands here; follow it to the section's new place.

* <a id="2-november-stageshow-review-and-amendment"></a>[2-november-stageshow-review-and-amendment](changelog.md#2-november-stageshow-review-and-amendment)
* <a id="30-november-2026-cross-edition-reconciliation"></a>[30-november-2026-cross-edition-reconciliation](changelog.md#30-november-2026-cross-edition-reconciliation)
* <a id="acceptance-examples-for-future-authorised-checks"></a>[acceptance-examples-for-future-authorised-checks](changelog.md#acceptance-examples-for-future-authorised-checks)
* <a id="adoption-scope-and-retained-limits"></a>[adoption-scope-and-retained-limits](changelog.md#adoption-scope-and-retained-limits)
* <a id="baseline-navigation-observation"></a>[baseline-navigation-observation](changelog.md#baseline-navigation-observation)
* <a id="edition-record"></a>[edition-record](changelog.md#edition-record)
* <a id="humanlayer-fixture-backlog"></a>[humanlayer-fixture-backlog](changelog.md#humanlayer-fixture-backlog)
* <a id="id-1-november-authorship-and-attribution-clarification"></a>[id-1-november-authorship-and-attribution-clarification](changelog.md#id-1-november-authorship-and-attribution-clarification)
* <a id="id-1-november-hemingway-review-examples"></a>[id-1-november-hemingway-review-examples](changelog.md#id-1-november-hemingway-review-examples)
* <a id="id-1-november-humanlayer-operational-contract-refinements"></a>[id-1-november-humanlayer-operational-contract-refinements](changelog.md#id-1-november-humanlayer-operational-contract-refinements)
* <a id="id-1-november-pr-writing-adaptation"></a>[id-1-november-pr-writing-adaptation](changelog.md#id-1-november-pr-writing-adaptation)
* <a id="id-1-november-pstack-boundary-and-evidence-refinements"></a>[id-1-november-pstack-boundary-and-evidence-refinements](changelog.md#id-1-november-pstack-boundary-and-evidence-refinements)
* <a id="id-1-november-repeatable-authoring-and-enforcement-amendment"></a>[id-1-november-repeatable-authoring-and-enforcement-amendment](changelog.md#id-1-november-repeatable-authoring-and-enforcement-amendment)
* <a id="id-1-november-voice-merge-review-and-amendment"></a>[id-1-november-voice-merge-review-and-amendment](changelog.md#id-1-november-voice-merge-review-and-amendment)
* <a id="id-22-november-2026-evaluation-authority-correction"></a>[id-22-november-2026-evaluation-authority-correction](changelog.md#id-22-november-2026-evaluation-authority-correction)
* <a id="id-22-november-2026-operation-effects-and-assertion-evidence"></a>[id-22-november-2026-operation-effects-and-assertion-evidence](changelog.md#id-22-november-2026-operation-effects-and-assertion-evidence)
* <a id="id-29-october-amendments"></a>[id-29-october-amendments](changelog.md#id-29-october-amendments)
* <a id="id-29-october-evidence-register"></a>[id-29-october-evidence-register](changelog.md#id-29-october-evidence-register)
* <a id="id-31-october-architecture-plugin-evidence"></a>[id-31-october-architecture-plugin-evidence](changelog.md#id-31-october-architecture-plugin-evidence)
* <a id="pstack-worked-cases"></a>[pstack-worked-cases](changelog.md#pstack-worked-cases)
* <a id="remaining-evidence-and-governance-work"></a>[remaining-evidence-and-governance-work](changelog.md#remaining-evidence-and-governance-work)
* <a id="skill-authoring-comparison-2026-12-11"></a>[skill-authoring-comparison-2026-12-11](changelog.md#skill-authoring-comparison-2026-12-11)
* <a id="sources-and-adaptations"></a>[sources-and-adaptations](changelog.md#sources-and-adaptations)
* <a id="supplied-peer-reviews-and-bounded-follow-up-checks"></a>[supplied-peer-reviews-and-bounded-follow-up-checks](changelog.md#supplied-peer-reviews-and-bounded-follow-up-checks)
