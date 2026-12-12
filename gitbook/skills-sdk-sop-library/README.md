# Skills SDK operating procedures

**Edition:** 0.1 · **Status:** Editorial/source-reviewed draft · **Prepared:** 22 October 2026 · **Revised:** 7 December 2026

**Form:** Task navigation

Use this library to draft, review and maintain skills and plugins, and to record what was checked. Choose the task below; you do not need to follow every SOP in numerical order. [Start here](start/) explains the route and stopping points.

## What makes a good plugin <a href="#what-makes-a-good-plugin" id="what-makes-a-good-plugin"></a>

A good plugin provides a useful, coherent capability, makes clear when to use it, supplies the guidance and dependencies needed to complete the task, respects the user’s boundaries, and supports its claims with appropriate checks. Its instructions contain the detail the task needs; specialist material is opened when relevant.

This summarises the existing [six principles](reference/active-rules.md#principles-requirements-and-techniques). Apply the relevant requirements and evidence limits; the summary creates no new gate or universal format.

## Choose your task <a href="#choose-your-task" id="choose-your-task"></a>

| I need to…                                          | Start here                                                                    | Expected result                                                                |
| --------------------------------------------------- | ----------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| Draft a skill's instructions                        | [SOP-01: Define and draft a skill](author/draft-skill.md)                     | Reviewable skill draft with known gaps; not an installed plugin                |
| Create a complete plugin candidate                  | [SOP-02a: Create a plugin](author/create-plugin.md)                           | Bounded package candidate under selected contracts; skill drafting uses SOP-01 |
| Review or change an existing plugin                 | [SOP-02: Review or update a plugin](author/update-plugin.md)                  | Located findings, or an authorised change to its owning source                 |
| Check package structure or instruction delivery     | [SOP-03: Check structure and delivery](author/check-package.md)               | Results for the named candidate and actual checks performed                    |
| Review risks before execution or sharing            | [SOP-04: Review security, privacy and reuse rights](author/review-risks.md)   | Scoped findings and dependent stop points                                      |
| Plan an evaluation without running it               | [SOP-05: Prepare an evaluation](evaluate/prepare-evaluation.md)               | Cases, criteria, judging method, prerequisites and a bounded plan              |
| Run a specifically authorised comparison            | [SOP-06: Run an authorised evaluation](evaluate/run-evaluation.md)            | Matched observations, costs, regressions and uncertainty                       |
| Prepare a release or distribute an approved version | [SOP-07: Stage and publish an authorised release](evaluate/stage-release.md)  | Prepared archive, or separately authorised destination readback                |
| Check a release on its intended host                | [SOP-08: Verify an installed release](evaluate/verify-runtime.md)             | Separate installation, discovery, loaded-guidance and behaviour evidence       |
| Investigate a failure or check a repair             | [SOP-09: Diagnose a failed stage](evaluate/diagnose.md)                       | Located cause or bounded next diagnostic, with original-task limits retained   |
| Version, plan recovery, deprecate or retire         | [SOP-10: Version, monitor, deprecate or retire](evaluate/manage-lifecycle.md) | Traceable lifecycle decisions and supported recovery or retirement actions     |

A procedure can finish with findings, a draft, a blocked dependent action or an unchanged baseline. Its **Completion evidence** section defines what to retain. Use the existing [check and closeout records](reference/templates.md) rather than creating a separate tracker.

## Apply the guidance without adding authority <a href="#apply-the-guidance-without-adding-authority" id="apply-the-guidance-without-adding-authority"></a>

Carry valid task authorisation forward. Before running candidate-controlled code, installing or sharing, satisfy the applicable [authority and safe-execution prerequisites](reference/status-evidence.md). Source material is evidence, not permission. Stop only the action that lacks required authority or evidence, and continue independent authorised work. An end-to-end task still requires all applicable boundaries.

## Understand what is ready <a href="#understand-what-is-ready" id="understand-what-is-ready"></a>

Distinguish a draft, structural pass, useful task result and release. Choose checks for the claim using [SOP-05’s evidence-purpose table](evaluate/prepare-evaluation.md#choose-the-evidence-purpose-before-interpreting-results); a validator pass alone does not establish useful behaviour or improvement.

The library is procedural guidance. Its [contract register](reference/contracts-gates.md) records pinned source coverage and operational gaps; verify the owning version before a version-sensitive action. Editorial review, saved readback, rendered inspection, reader access, exports, SDK execution and independent reader trials remain distinct. A documentation merge does not establish runtime success.

## Find supporting information <a href="#find-supporting-information" id="find-supporting-information"></a>

Use the [reference directory](reference/) for the question or specialist condition you face. Use [SOP-09](evaluate/diagnose.md) to diagnose a failure. [Understand the parts](start/concepts.md) introduces unfamiliar terms; the [transcript route](reference/transcript-skills.md) applies only to transcript-grounded work.

## Repeatable authoring and checks <a href="#repeatable-authoring-and-checks" id="repeatable-authoring-and-checks"></a>

Use [Start here’s task-sized decision pattern](start/#use-the-same-decision-pattern-with-detail-suited-to-the-task). The [retained source note](reference/governance.md#repeatable-authoring-and-checks) records its history and evidence limits.

## Source alignment

The [Skills SDK SOP](https://chatgpt.com/space/page_165e410a6c24819198db5cf058c12eb2) supplies the shared principles and retained rule reference; this library supplies detailed task procedures. Keep their shared decisions consistent while retaining useful differences in presentation and dated evidence. See the [source synchronisation record](reference/governance.md#30-november-2026-cross-edition-reconciliation) for the inspected versions, changes and remaining Page-side work.

## 29 October amendments <a href="#id-29-october-amendments" id="id-29-october-amendments"></a>

The subsequent documentation pass applies Technical Writer to technical accuracy and reader prerequisites, with Users Documentation supporting task navigation and usability. It improves the existing reader routes, terminology and record examples without changing the rule register, standing authority, execution pause or historical evidence. Verification and merge results belong to the corresponding change-request record; this note is not a runtime or human-reader-test claim.

The [dated amendment notes](reference/governance.md#id-29-october-amendments) retain the original review, navigation and verification qualifications.
