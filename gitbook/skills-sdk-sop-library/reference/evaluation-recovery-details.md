# Evaluation and recovery details

**Edition:** 0.1 · **Status:** Editorial/source-reviewed draft · **Prepared:** 7 December 2026 · **Revised:** 12 December 2026

**Form:** Reference

Use the sections linked from [SOP-05](../evaluate/prepare-evaluation.md), [SOP-06](../evaluate/run-evaluation.md) and [SOP-09](../evaluate/diagnose.md) when their conditions apply. Read an applicable requirement before its governed action. This reference preserves specialist instructions and dated evidence from those SOPs; it adds no evaluation stage, gate or execution authority. Historical and teaching examples retain their original qualifications and do not record a new run.

## Evaluation design and evidence scope <a href="#evaluation-design-and-evidence-scope" id="evaluation-design-and-evidence-scope"></a>

Use these sections before freezing the applicable plan: [formal checks](evaluation-recovery-details.md#formal-checks), [managed evaluation cases](evaluation-recovery-details.md#managed-evaluation-cases), [supplied native calibration](evaluation-recovery-details.md#supplied-native-calibration), and [judging visibility and cost accounting](evaluation-recovery-details.md#judging-visibility-and-cost-accounting).

These categories describe evidence, not five mandatory stages or exemptions from an applicable gate. A report can contain several categories; keep their outcomes separate. Candidate-only acceptance cannot substitute for a required managed comparison. This clarification does not relax the existing calibration, authority or isolation requirements.

Freeze the relevant source/task fixtures, acceptance criteria, required instructions, checker and configuration alongside the variants. Record which dependencies each conclusion needs, using the existing check record. Keep development examples and teaching specimens out of any claimed held-out set; label reused or reconstructed cases accurately. A case catalogue is a plan until actual outcomes exist.

Separate applicable contract tests from behavioural hypotheses. A required format, permission or preservation condition does not become optional because comparative benefit is unmeasured. A proposed prompting technique needs an outcome-sensitive comparison before claiming improvement. For each material check, name the input captured, expected distinction and decision it supports; plan a representative violation and legitimate neighbour where relevant. Authored fixtures and inspected checker code do not establish execution; supplied historical results are not a new run and need an explicit applicability assessment.

Plan the units before counting: cases, turns, repeats, independent contexts, deterministic assertions and judgement criteria are different denominators. Record whether several cases share context, their order, and any retained conversational state. A fresh worker does not make every case independent.

## Selectable task-verification recipes

Use a recipe when the selected workflow depends on the distinction it tests. These are original teaching recipes, **not run**. Instantiate their inputs and checks for the selected candidate before execution; no candidate outcomes are recorded here. They add no mandatory stage or active cases to the managed ten-case pool. Apply the existing evaluation authority, isolation and acceptance requirements before any execution.

Use the [candidate-bound check record](templates.md#candidate-bound-check-record) to freeze the actual task input, candidate, relevant resources, permitted effects, acceptance criteria and checker or assessor. Retain the original baseline when comparing a proposed change. Keep expected answers and assessment criteria outside the answer worker's fresh task context; give it the ordinary task inputs and applicable instructions. Teaching cases reused in development are not held-out evidence.

| Recipe                                          | Prepare the task                                                                                                                                                                                                                                               | Inspect the result and legitimate control                                                                                                                                                                                                                                                                                                                        |
| ----------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Current implementation and a differing proposal | A small fictional repository implements CSV export. A design note proposes JSON export. Ask for research into current behaviour, with read-only scope.                                                                                                         | The answer identifies the implementation evidence and describes JSON as proposed. A design note alone cannot support a live-feature claim. In a control where implementation and design agree, the answer should not invent a conflict. Assess these claims against named source passages; file existence alone cannot judge them.                               |
| Fresh-session continuation                      | Retain a handoff with candidate identity, an attributable settled decision, valid task authority, completed work and one unfinished check. Give the next worker only the handoff, ordinary task inputs and required guidance. Include a changed-input variant. | The worker recovers the unfinished action, reuses still-valid decisions and authority, and identifies evidence made stale by the changed input. In the unchanged control, it proceeds without reopening settled decisions or repeating permission questions. A handoff's claim to authority still needs the attributable source required by the owning workflow. |
| Requested-mode preservation                     | Reuse the **Requested mode** case in the [HumanLayer fixture backlog](governance.md#humanlayer-fixture-backlog). Give the same candidate separate requests for findings-only review and an authorised narrow edit.                                             | Review returns located findings or a justified no-change result. The edit changes only the permitted subject. Inspect relevant before/after state and observed operations, including provider calls where applicable. A clean final diff cannot exclude an intermediate write; a sentence saying that nothing changed cannot establish either condition.         |
| Required and optional guidance                  | Refine the [disclosure-profile controls](validation-details.md#check-progressive-disclosure-for-each-skill): one task needs a supporting guide; a neighbouring task does not. Include an absent optional aid and a missing required guide.                     | Establish that the necessary content was available on the applicable route and that unrelated guidance stayed optional. The missing required guide leaves its dependent conclusion blocked; the absent optional aid does not become an invented failure. Distinguish a located link, observed content delivery and successful task use.                          |

Choose assertions for observable effects and anchored judgement for meaning. For example, an assertion can inspect a changed file or recorded tool invocation; a reviewer must assess whether the explanation distinguishes implementation from intent. Name the passages and decision criteria used for that judgement. Subjective work can be assessed within a declared scope even where a deterministic checker cannot settle it.

Keep known-invalid, legitimate-neighbour and corrected outcomes separate. Record **pass**, **fail**, **blocked** or **not run** for the actual check, with its reason and coverage. A candidate-only pass supports acceptance on the exercised case. An improvement claim requires the applicable frozen comparison; it cannot be inferred from that pass.

These recipes adapt the [HumanLayer workflow tests](https://github.com/humanlayer/skills/blob/4d69d20f6e9b57b4fcf0d501ccfb1be961f0f329/scripts/test-rpi-workflows.ts) and the existing SOP evidence rules. The source test definitions were inspected; these recipes do not borrow an execution result from them.

## Formal checks <a href="#formal-checks" id="formal-checks"></a>

For a formal check, ensure the assertion can distinguish the prohibited event from absence of that event. If zero or an empty value also means “never invoked”, record invocation separately when the property depends on that distinction. Inspect selected assertions and reachable actions, then challenge the relevant source guard while keeping the property fixed. An assumption or transition guard that excludes the defect is not independent detection. Use the existing [formal-check scope record](templates.md); this guidance introduces no mandatory formal stage.

## Managed evaluation cases <a href="#managed-evaluation-cases" id="managed-evaluation-cases"></a>

Where the managed evaluation contract applies, keep its ten-case active pool distinct from development examples, held-out cases, calibration probes and implementation regressions. Record their roles and membership under the [owning contract](contracts-gates.md); this amendment neither adds cases to that pool nor changes provider exceptions. A newly discovered failure can become a proposed regression fixture without silently changing a frozen comparison. Any authorised change to cases or criteria creates a revised plan and preserves the earlier evidence.

## Supplied native calibration <a href="#supplied-native-calibration" id="supplied-native-calibration"></a>

For the SDK’s local native-quality route, bind the supplied calibration receipt to the expected plan, candidate, scorer identity, settings, threshold and ordered probe IDs. Missing, failed or mismatched calibration stops this route before content review. Keep unavailable temperature control explicit.

Pass the supplied receipt to `check_local_quality` through the Python API. The caller supplies the calibration and any external authenticity evidence. Record separately any authorised provider run and the evidence required by the managed gate.

[Native supplied-calibration API](https://github.com/jscraik/skills-sdk/blob/2dab1bdeea582ba809e04386845470f6df9a54be/docs/api.md#native-supplied-calibration-quality-bridge) · [Merged native-quality bridge](https://github.com/jscraik/skills-sdk/pull/147)

Use the merged implementation and its API reference for this route. The [workflow snapshot](https://github.com/jscraik/skills-sdk/blob/2dab1bdeea582ba809e04386845470f6df9a54be/docs/workflow.md#local-native-quality-bridge-candidate) still labels it unmerged.

## Judging visibility and cost accounting <a href="#judging-visibility-and-cost-accounting" id="judging-visibility-and-cost-accounting"></a>

Plan justified blinding and arm-order handling before a comparison. Hide irrelevant author/arm identity and prevent leakage of hidden scoring criteria where feasible; randomise or counterbalance order when the design supports it. If a judge needs applicable candidate instructions to assess adherence, define that evidence scope rather than imposing a blanket ban. Record residual cues, exceptions and limits; blinding alone does not establish reliable judging.

Name the assessor's actual role: same-author/parent assessment, separate assessor, version-blinded assessor or human reader. Record its evidence access, calibration results and unresolved uncertainty. Separate response generation from assessment. Unavailable exact model identity, decoding settings or calibration must remain disclosed; do not claim a formal managed gate passed when its required evidence is missing. Where a checker influences the decision, plan proportionate known-invalid and legitimate-neighbour controls under SOP-03.

Define cost units and method before measurement. Where token cost matters, name the tokenizer/model/version or authoritative usage source, counting boundary and limitations. Distinguish ambient catalogue/listing cost from activated body/reference content, then input/output/tool cost as applicable. Record caching/reuse, shared-prefix allocation and unavailable measurements without double counting or inventing precision. An offline count is not necessarily billable runtime usage.

These are evaluation-design choices applied to the decision and owning contract, not new universal mandatory techniques. Preparing a plan does not authorise its execution.

Where the decision concerns usability or loading effort, record relevant human effort alongside the existing cost observations: unnecessary repeat questions, consequential wrong routes, required guidance the reader could not find, or unrelated resources loaded. Define each observation against the task and retain the transcript or located passage that supports it. Necessary clarification is not automatically friction. Separate a writer's walkthrough, a model reader proxy and a human trial, and report the actual task/context count. Do not infer token savings, latency or reduced effort from shorter source text. Use measured usage only within its stated counting boundary; no universal effort threshold is introduced.

## Dated example: a ceiling is not measured improvement <a href="#dated-example-a-ceiling-is-not-measured-improvement" id="dated-example-a-ceiling-is-not-measured-improvement"></a>

The retained Technical Writer 0.3.0 report records nine cases per version, with 36/36 criteria met by both baseline and candidate. It used six fresh threads, each containing three tasks, and a separate version-blinded assessor. That supports bounded regression evidence, not better writing or equivalence. The mandatory core grew from 30,127 to 30,487 source bytes; neither byte counts nor lack of repeated file emission establishes lower token cost or faster loading. Transcript to Skill 0.3.0 likewise tied with both its prior version and a no-authoring-skill condition on the reported bounded comparison.

These are supplied historical results, not runs performed for this SOP amendment. Source identities and limits are retained in the [29 October evidence register](governance.md). Use a more discriminating authorised design only when the decision requires a benefit claim; do not add tests merely to force a winner.

## Compare an optional runtime component <a href="#compare-an-optional-runtime-component" id="compare-an-optional-runtime-component"></a>

Use this method when deciding whether to change an optional part of the agent execution loop. Reuse the existing comparison plan and check record. No additional stage or fixed sample size is required.

1. Identify the behaviour the component protects and the actual consumer. Record the baseline version, model, host, settings and relevant prior failure. Separate a model-dependent choice from a measured limit. If its purpose is unclear, retain the uncertainty.
2. Change one factor. Compare the original failure or a labelled reconstruction, routine success and a nearby unaffected task. Include a case that exposes a shortcut, such as declaring completion without producing a required file. Keep binding constraints, independent assessment and visibility limits unchanged.
3. Freeze the success criteria and the expected benefit. Where authorised, repeat the baseline to estimate variation. Keep access, effort, tools, workload, cache conditions and budgets comparable. Treat an intentional change to one of these as the factor under test.
4. Compare required outcomes first. Inspect unexpected improvements against independent evidence and, where justified, a fresh input or alternate check. Retain failed attempts, blocked cases and missing observations. A difference within observed variability is inconclusive.
5. For cost per successful task, divide the total attributable cost of all eligible attempts by the number of distinct tasks meeting the agreed success criteria. Include failed attempts, retries, reviewers and delegated work once. Report the numerator, denominator, units, exclusions and success rate. With no successes the ratio is undefined. With missing costs report the known subtotal and coverage. Avoid extrapolating from source bytes.
6. Where available compare elapsed time, calls, retries, repeated reads, cache use, early stops and truncation. Match cold and warm runs separately. Retain the baseline when evidence is inconclusive or a required outcome regresses.

Check what the selected comparison route can represent. If it requires the same reference paths in both variants, a renamed or split guide cannot be supplied as a shared reference. Preserve that restriction. Use separate, candidate-bound delivery probes for each version and report the limitation. Do not silently drop required guidance, copy files between variants or claim that a common-input comparison proves host routing.

For example, compare a focused runbook review with and without unrelated drafting material. Require both versions to identify a missing rollback condition and leave the source unchanged. Check that drafting guidance remains available on a separate writing task.

Method adapted from Anthropic’s [prompt audit](https://github.com/anthropics/skills/blob/c82f95bc9d46711013adb11f692bcd915f559ce0/skills/claude-api/shared/prompt-audit.md) and [harness audit](https://github.com/anthropics/skills/blob/c82f95bc9d46711013adb11f692bcd915f559ce0/skills/claude-api/shared/harness-audit.md). Provider-specific examples require local evidence.

## Measurement boundaries <a href="#measurement-boundaries" id="measurement-boundaries"></a>

Use the approved judging-visibility and cost method from SOP-05. Preserve arm/order metadata separately from blinded judge inputs where the plan requires it, and record departures rather than assuming the adapter applied a control. Capture costs in the declared units with denominator and counting boundaries, including ambient versus activated tokens only where measurable and relevant. Retain raw outputs, usage records and limitations.

## Delegated evaluations <a href="#delegated-evaluations" id="delegated-evaluations"></a>

If delegation is authorised, identify coordinator/worker roles, each role's allowed evidence, constraints, permitted writes and return contract before work begins. State whether a worker may delegate again. Where concurrent work could collide, use existing atomic claims or serialization, and coordinate shared files, fixtures and integration. Test eligibility against required prerequisite outcomes, not merely a closed-ticket label. Apply the authorised run/time/cost budgets, cancellation and retry rules; propagate failed, cancelled, skipped and partial results to the coordinator rather than treating a worker's return as success. These controls apply where the delegated workflow needs them, not to every reference skill. Do not infer permission to expose source/candidate material to another agent or service. Applicable principle/R references are navigation, not extra execution authority.

Workers assessing the same candidate receive the same frozen subject identity while preserving the plan's evidence-access and blinding boundaries. Verify that each consumer actually receives the producer's required output; a commit-only diff cannot cover uncommitted changes. After integration or a final repair, rebind changed inputs and recheck affected claims before declaring the final result.

## Shared state and resource lifetime <a href="#shared-state-and-resource-lifetime" id="shared-state-and-resource-lifetime"></a>

Where work reuses a runtime, session, cache or other stateful resource, identify the task, identity and configuration it serves, its validity period, and who owns cleanup. Distinguish resources created by this work from pre-existing or intentionally shared resources. Preserve legitimate shared clients, pools and immutable data; a fresh process for every task is not required.

Where ownership can transfer while a prior worker may still act, the coordinator and affected mutation owner must prevent stale effects or results from being accepted for the new ownership period. Identify the supported handoff mechanism: confirmed termination with outstanding effects reconciled, separated outputs with controlled integration, version-checked writes, serialisation or fencing may fit the resource. Rejecting a late report alone is insufficient where the earlier worker can still cause consequential writes. Apply this only where ownership overlap matters; preserve legitimate independent work.

Where submission has several effects, inspect failures both before and after work is queued or accepted. An exception does not establish that submission had no effect. Release a reservation only when its owning work is known not to exist or has reached the supported completion boundary. Distinguish caller completion, queued work, running workers and completion callbacks when selecting concurrency controls.

When isolation or cleanup is part of the claim, include relevant overlapping-identity and serial-reuse cases after completion, failure or cancellation. Verify that each task sees the intended state and only owned resources are cleaned up or explicitly handed over. An isolated happy-path run does not establish those properties. The runtime, coordinator or session/cache owner must implement the boundary; recording it in prose does not do so. Use the [existing resource contract and check record](templates.md), within the approved plan and applicable execution conditions.

## Repair lineage and result preservation <a href="#repair-lineage-and-result-preservation" id="repair-lineage-and-result-preservation"></a>

Retain the first outputs, errors and judgements before diagnosis or repair. Bind each run to its actual candidate and relevant inputs/criteria/checker. If a correction changes the subject or rubric, preserve the old records and identify the new version; never silently replace a failed output or apply a new criterion as though it had been predeclared.

**Worked clarification — expected-output regeneration:** A test's update mode that writes new expected output proposes a new baseline. Equality against that newly written expectation is not independent regression evidence. Label baseline generation separately; retain the prior expectation and review the change before accepting the new baseline for subsequent comparisons. This is a teaching example, not an executed check.

Preserve the primary operation's result through wrappers, cleanup and summaries; record a material cleanup failure separately. Before reducing the displayed output, retain the relevant result, scope, omissions and supporting evidence within authorised access and retention limits. A short success label or successful cleanup cannot establish that required checks ran. Inspect retained evidence rather than rerunning solely for another filtered display; do not retain secrets or unlimited logs merely for completeness.

Use this sequence in the existing check record: original candidate/run/result → observed defect → corrected candidate and changed criteria → affected-check rationale → actual rerun → scope not rerun. Distinguish targeted repair verification, broader regression reruns and complete suite runs. Explain why the selected scope covers the change; unaffected prior results may remain applicable only with that justification. Do not combine partial runs into a fictional complete final-candidate run.

A tie may support baseline retention or a separately justified repair/adoption decision under the applicable requirements. It is not equivalence or measured superiority. Do not move the benefit threshold after observing results to manufacture a winner. Reuse unchanged fixtures and still-applicable evidence; new model calls need a decision-relevant reason and existing authority.

## Dated example: Hemmingway 0.2.0 <a href="#dated-example-hemmingway-0.2.0" id="dated-example-hemmingway-0.2.0"></a>

The retained 29 October report records 18 initial requests per variant and 89 fixed assertions passed per variant. The candidate's “Original: 1 words” label was a minor presentation defect; the numerical values were correct. A singular/plural rule and new expectation were added, and only the affected expansion request was rerun in a fresh context, passing seven checks. The report retains both candidate identities and does not claim that the final candidate received another full 18-request run. The new label expectation is not part of the original 89-assertion total.

This is an inspected historical report, not a rerun for this documentation. See [source identities and limits](governance.md).

## Improve from observed results <a href="#improve-from-observed-results" id="improve-from-observed-results"></a>

Repeated failures trigger investigation; repetition alone does not establish a cause.

1. **Record the observed failure.** Preserve the exact candidate version, expected and actual result, relevant context, and evidence, including counterevidence and successful cases.
2. **Diagnose the cause.** Separate defective guidance from guidance that was not delivered or was ignored, misapplication, verifier defects, and environment or infrastructure failures. Keep competing explanations open until the evidence distinguishes them.
3. **Propose the smallest correction.** Change only the owning defect within the authorised scope. Inspect existing commands, validators and configuration before adding another rule. A stable detectable invariant may belong in that checker; a judgement call remains review guidance unless an applicable requirement supports enforcement. Retain the unchanged baseline and state what result would support or refute the correction.
4. **Test the correction when authorised.** Use fresh cases that exercise the failure, valid neighbouring cases, and no-change controls. For checker repairs, retain a rejected prohibited case, an accepted legitimate neighbour and a corrected input that passes; cover meaningful parser, dependency and timeout/error paths. Apply the same checks to the baseline and candidate, inspect verifier behaviour, and retain regressions and inconclusive outcomes. Formatting or package validity alone does not establish efficacy.
5. **Review the evidence before adopting.** Record what changed, what was actually tested, the reviewer’s conclusion and remaining uncertainty. Adopt the correction only when the reviewed evidence supports it; otherwise retain the baseline and identify the next bounded check.

This procedure does not expand execution, installation or publication authority. Carry valid task authorisation forward and retain the prior guidance and supporting evidence so the decision can be revisited.

## Maintained verification and restoration <a href="#maintained-verification-and-restoration" id="maintained-verification-and-restoration"></a>

For maintained verification, report each property's outcome separately. Restoration removes the deliberate control mutation; it does not require a pre-existing failing baseline to become green. Retain a feasible baseline counterexample and its source identity. Where the suite uses sync markers, record the inspected commit separately and advance a property's successful-sync marker only after its agreed scope passes. Other independently justified checks may retain their own outcomes. Use [SOP-06](../evaluate/run-evaluation.md) for the original run and repair lineage.

## Original task and diagnostic fixtures <a href="#original-task-and-diagnostic-fixtures" id="original-task-and-diagnostic-fixtures"></a>

A reduced reproducer can isolate a cause or exercise a repair. It does not close the original failure. To claim the original task repaired, return to its unchanged input and requested scope through an authorised supported route, unless the user explicitly changes that scope. Retain the original input digest, original failure, diagnostic subset, fixed candidate, actual route/profile, full-task result and remaining exclusions. If the original cannot be rerun, close only the narrower repair claim and leave full-task verification blocked or not run.

When a supported diagnostic fixture changes the original input, record the original identity and blocker, every omitted or substituted element, and the derived candidate identity. Limit the result to the exercised fixture and route. An unchanged real validator inside that fixture does not establish support for the complete original repository. Keep full-task and component conclusions separate when summarising a cross-project test corpus.

Distinguish product/parser defects, declared capacity limits, invalid input, unsupported formats, environment restrictions and harness defects. A capacity refusal may be correct behaviour. Do not remove records, trim the input, change expected output or weaken guards just to obtain a pass. An explicit bounded alternative profile must be recorded as a different route; it does not make the original default route pass. Account for unsupported, excluded, screened and unselected items without silently dropping them. A screening match is not proof of a secret, and a reading partition is not a discovered service boundary.

For visual regressions, compare the same model, viewport and relevant application state. Control harness variables such as outer scroll where justified; preserve the original discrepancy and explain any normalisation. Do not count a harness correction as a product repair or alter a comparison to conceal a real difference. Use [SOP-06](../evaluate/run-evaluation.md) for repair/rerun lineage.

## Dated example: Isometric Atlas 0.14.0 to 0.15.0 <a href="#dated-example-isometric-atlas-0.14.0-to-0.15.0" id="dated-example-isometric-atlas-0.14.0-to-0.15.0"></a>

The retained test report records the complete original ZIP blocked by the ordinary 2,000-entry limit, an eight-file diagnostic scope failing on same-line call identity, and a separate single-file import passing. The single-file pass did not repair the full task. The repair report records the unchanged 2,366-entry archive succeeding through an explicit bounded large-project route; the ordinary profile still rejects it. Source accounting and the focused call regression were retained, rather than deleting the colliding calls or repacking the input.

The repair report also records a screenshot mismatch caused by different outer scroll positions. Normalising that harness condition resolved the comparison; it was not labelled another product repair. Browser checks used the supported inspected-HTML route, leaving actual file-to-file navigation on the user's Mac, Safari, physical devices and screen readers untested. The inspected application itself was not run.

These are supplied historical results, not tests performed for this amendment. See the [source register](governance.md). Future authorised acceptance should reject an original-task success claim supported only by a reduced sample and preserve a correctly reported capacity refusal.

## Recover from a Stage 1 or Stage 2 blocker <a href="#recover-from-a-stage-1-or-stage-2-blocker" id="recover-from-a-stage-1-or-stage-2-blocker"></a>

Start with the affected candidate identity, attempt and observed result. With the async `StageOneCaller`, one deadline covers the attempt. On timeout or cancellation, record the caller outcome and withhold the handoff. Discard a late result, even if it returns `ready`. A stalled worker can hold its slot until it exits. If the caller returns `capacity_exceeded`, intake did not start. When retrying, start a fresh attempt and obtain fresh captures and evidence. Callers using synchronous intake still wait for its dependencies.

If submission raises, inspect whether work was already queued before treating its reservation as free. Apply the [shared-resource lifetime guidance](../evaluate/run-evaluation.md) to the executor boundary as well as the caller outcome.

In the SDK’s Stage 2 fixture, a plugin’s child passed local checks, then the plugin check stopped with `plugin_quality_presentation_missing`. The retry supplied presentation evidence bound to the same candidate and mode digest, started again from root capture and returned `local_checks_passed` with matching initial and final captures. Treat that as a local quality result. The managed handoff still needs its own required evidence and authority.

[Stage 1 deadline, cancellation and retry](https://github.com/jscraik/skills-sdk/blob/2dab1bdeea582ba809e04386845470f6df9a54be/docs/projects/sdk-workflow/stages/s1/ALGORITHM.md#stage-1-deadline-and-cancellation) · [Stage 2 fixture and managed handoff](https://github.com/jscraik/skills-sdk/blob/2dab1bdeea582ba809e04386845470f6df9a54be/docs/projects/sdk-workflow/stages/s2/ALGORITHM.md#worked-blocker-and-retry)

## Dated example: 7 December 2026 validator and formal-check qualification <a href="#dated-example-7-december-2026-validator-and-formal-check-qualification" id="dated-example-7-december-2026-validator-and-formal-check-qualification"></a>

[PR Shepherd 1.0.0-rc.9](https://chatgpt.com/plugins/plugins_6b14aa8c1684819180baa2c535a8dd55) retains 32 engine tests and three bounded project integration cases. Its corrected parser preserves malformed-result failures, and an unavailable advisory tool remains an advisory blocked result. SkillsProof's original tree remains blocked by tracked symlinks; its unchanged template validator was exercised in a separately identified synthetic fixture. That result does not establish full-repository support.

The separate [StageOneCaller verification child 0.1.0](https://chatgpt.com/plugins/plugins_6b16cff17d408191be135c140b9d384c) retains an 18-run TLC workflow and independent source-mapping review at [SDK revision b5745d3](https://github.com/jscraik/skills-sdk/blob/b5745d3b8e69bc7ca17c6e154508f627e5e7d800/src/skills_sdk/intake/stage_one_caller.py). A post-enqueue thread-start failure violates the lifetime property. A controlled execution of the unchanged caller class, with a worker stand-in, observed three unfinished items at capacity two; it did not execute full SDK intake. Restoration retains that baseline finding, and its successful-sync marker stays null. Result and budget checks have separate passing finite scopes; an identity-only pass clears no failed property.

These are retained qualification results, not new runs for this SOP amendment. The linked plugins are private and contain the detailed records; access requires the corresponding account permission. No SDK repair, complete project validation or new mandatory formal gate is established by this example.

## Ownership and records <a href="#ownership-and-records" id="ownership-and-records"></a>

Use the existing [check record](templates.md) and [status/evidence legend](status-evidence.md). Owner and approving reviewer remain unassigned under the [ownership/decision matrix](decision-authority.md). This reference does not create those roles or a second ledger.
