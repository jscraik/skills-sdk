# SOP-01: Define and draft a skill

**Edition:** 0.1 · **Status:** Editorial/source-reviewed draft · **Prepared:** 22 October 2026 · **Revised:** 20 December 2026

**Form:** How-to

## At a glance <a href="#at-a-glance" id="at-a-glance"></a>

Each step and the result it should produce. The [procedure](#procedure) below has the full detail.

1. **Define the job.** A brief that names the outcome, inputs, exclusions, selection boundary and target models, with each open question marked as blocking or not.
2. **Choose the body shape.** An outline whose sections each map to a decision or step the job needs.
3. **Write selection metadata.** A `name` matching the folder and a `description` that opens with what the user gets, then names its triggers, and names a near miss it excludes where one could be confused with it.
4. **Write decisions and exceptions together.** Every instruction traces to a supplied source or an agreed decision, and every exception sits beside the rule it modifies.
5. **Add useful resources.** Every resource the body loads exists or is listed as an unresolved pointer, with a role and a loading condition, and every reference has a reading note.
6. **Review the actual draft.** Every finding names a location, and every check is recorded as pass, fail, blocked or not run.
7. **Return the draft and gaps.** The draft and a list of the checks still to run, handed back together.

## It's working if <a href="#its-working-if" id="its-working-if"></a>

Signs you can check without reading the procedure:

* If the description excludes a near miss, the handoff records a probe for later authorised evaluation to check that the skill stays quiet for that request.
* Someone else can read the brief and say which requests the skill should take.
* The returned draft comes with a list of checks still to run, not a claim that it is finished.

## Purpose and scope <a href="#purpose-and-scope" id="purpose-and-scope"></a>

Produce a reviewable skill draft for one recognisable job. This route ends before installation, publication, external execution or behavioural evaluation.

## Before you start <a href="#before-you-start" id="before-you-start"></a>

Have the requested outcome, supplied sources and authorised writing scope. Identify the target host if known. Unknown host details leave conformance unverified but need not stop general drafting. For an existing plugin, use SOP-02.

## Apply the principles to the draft <a href="#apply-the-principles-to-the-draft" id="apply-the-principles-to-the-draft"></a>

Use the [principles](../reference/active-rules.md) to state the outcome, applicable constraints, permitted exceptions and how to recognise success. These are drafting aids, not required headings. Cite the authority for mandatory requirements. Specify a method or sequence where a contract, architectural boundary, safety control or demonstrated failure requires it. Otherwise leave the approach open.

Give the agent room to question assumptions, investigate a failure and try another authorised approach. A different method still has to meet the original acceptance criteria. For example, require the original caller to receive a useful error and identify who records it. Leave the placement of guards and handlers to the implementer unless the project specifies it.

When writing instructions, separate selection cues from what happens after selection. State the reader, relevant facts, constraints and observable result. Prescribe an order where changing it would break the task or its safeguards. Leave other implementation choices open.

## Procedure <a href="#procedure" id="procedure"></a>

1. **Define the job.** Identify the reader or user, inputs, useful output and excluded work. Record the models that will run the skill; for a Jamie-owned plugin, use the [default target profile](../reference/target-models.md#default-target-profile) unless the brief names others. For an illustrative release-notes skill: draft from supplied changes, preserve deadlines and migration warnings, mark missing facts and leave source files unchanged. If the brief could mean different jobs, the [problem-framing example](../reference/authoring-details.md#distinguish-the-problem-before-naming-the-skill) may help. **Result:** a brief that names the outcome, inputs, exclusions, selection boundary and target models, with each open question marked as blocking or not.
2. **Choose the body shape.** Use ordered decisions for a process, scoped facts for a reference, or another form suited to the task. Where ambiguous, state whether the skill supplies reference guidance, performs a procedure, composes existing capabilities or routes a request. A router must distinguish recommending a next step from dispatching authorised work; a reference need not invent a process. Use the [contrasting instruction bodies](../reference/authoring-details.md#choose-a-body-shape-from-the-job) when a concrete example would help. **Result:** an outline whose sections each map to a decision or step the job needs.
3. **Write selection metadata.** Name the skill and describe when it applies, opening with the outcome the user gets, then the triggers, and distinguishing genuine near misses. Choose the intended invocation route for each target host. Keep working instructions in the body. Authorship metadata is optional unless the selected contract requires it; when using portable Agent Skills `metadata`, use string values. For the example, `prepare-release-notes` identifies the task. **Result:** a `name` matching the folder and a `description` that opens with what the user gets, then names its triggers, and names a near miss it excludes where one could be confused with it.
4. **Write decisions and exceptions together.** Write for the target models using [the rules for both target models](../reference/target-models.md#where-both-vendors-agree): keep context and reasons, cut a restated default only after a same-task comparison shows it is redundant (rules 8 and 9 name instructions removed without one), state the outcome and how to check it, and say what to do when part of the task is blocked. When a release date is missing, mark it missing. Attribute a supplied test result to its log; do not imply a rerun. Preserve deadlines, warnings, negations and limits. When decisions become a summary, specification or ticket, retain material constraints, their source and unresolved assumptions; distinguish an input document from an executable work order. **Result:** every instruction traces to a supplied source or an agreed decision, and every exception sits beside the rule it modifies.
5. **Add useful resources.** Give each supporting file a role and loading condition. For each file under `references/`, add a line in `SKILL.md` that says when to read it, roughly how large it is and how to read it, so the model does not load it blind. For example: "Read when the request names a migration; about 1,500 words; search by heading, do not read whole." Restate the size when the reference changes. Load a migration-format reference when a breaking change is present. Separate required bundled resources from external prerequisites such as a host tool or sibling skill, and distinguish optional material. Required shared guidance must remain reachable on every applicable path. Name any supported fallback; an unavailable prerequisite blocks the capability that needs it, not independent drafting. **Result:** every resource the body loads exists or is listed as an unresolved pointer, with a role and a loading condition, and every reference has a reading note.
6. **Review the actual draft.** Compare coverage, exact identifiers, conditions and scope against the brief. Apply the structure checks in SOP-03 only when relevant and authorised. Allow a justified no-change result; do not require invented refactors, glossary edits or ADRs to make an output look complete. **Result:** every finding names a location, and every check is recorded as pass, fail, blocked or not run.
7. **Return the draft and gaps.** State what was produced and checked. If accurate, an illustrative closeout is: “Draft prepared from supplied changes; release date remains unresolved. No publication performed.” **Result:** the draft and a list of the checks still to run, handed back together.

## Choose how each skill is invoked

For each skill intended for Codex, record the intended route and why it suits the task in the existing design brief or change record. Skills in one plugin can use different routes.

* **Allow implicit invocation** when an ordinary request should lead Codex to consider the skill without the user naming it. This is the default. A plugin’s main entry point is a good candidate.
* **Require explicit invocation** when the user should deliberately select a specialist workflow or reference. For example, a collection of conference talks can remain available on request without advertising every talk in each chat.

Record the route once, in the skill's own `SKILL.md`, as the portable `metadata.invocation` field. Its values are `implicit` (the default when the field is absent) and `explicit`. Metadata values are strings, so quote the value.

```yaml
metadata:
  invocation: "explicit"
```

Each host reads its own setting: Claude reads `disable-model-invocation: true` in `SKILL.md` frontmatter, and Codex reads `policy.allow_implicit_invocation: false` in the skill's `agents/openai.yaml`. From an SDK checkout, run `skills-sdk prepare-invocation SKILL_ROOT` to preview the files it would change, then add `--apply` to write them. It preserves other policy fields in `agents/openai.yaml` and the rest of `SKILL.md`, though not YAML comments in `agents/openai.yaml`. It is the only SDK route that writes these settings; `validate` and `build` never do. Rerun it after changing the field. If malformed host settings block preparation, repair only the malformed settings by hand, then run `skills-sdk prepare-invocation SKILL_ROOT --apply` and repeat row 10 of the [managed plugin checklist](check-package.md#managed-plugin-checklist).

[OpenAI’s skill documentation](https://developers.openai.com/codex/skills/) confirms that explicit `$skill` invocation remains supported. For an SDK-managed plugin, row 10 of the [managed plugin checklist](check-package.md#managed-plugin-checklist) compares each host setting with the field and reports a disagreement or a malformed value as a finding. Passing row 10 shows the files agree; it does not show that either host honours the setting. Record the host release and observations using SOP-08 before relying on it.

When adapting an existing skill, [compare the upstream examples](../reference/authoring-details.md#invocation-examples) before copying host settings.

Making a skill explicit-only can free space in the automatic catalogue while the skill remains enabled in the host inventory. Other entries can fill that space. To verify the effect, compare the catalogue before and after the change and check the skill’s enabled flag separately. Record the candidate, host version, model, catalogue budget and observations using [SOP-08](../evaluate/verify-runtime.md). Treat the effect as unverified for any host you have not tested.

## Preserve meaning through final assembly <a href="#preserve-meaning-through-final-assembly" id="preserve-meaning-through-final-assembly"></a>

Compare the final candidate with the brief and source after style or presentation changes. Preserve material facts, conditions, uncertainty, attribution and exact technical strings. Keep required references reachable on applicable paths. Keep maintenance fixtures, hidden criteria and prior outputs outside ordinary runtime loading. Reuse unchanged guidance only when already read completely and still available in context. Unchanged can be valid; do not shorten to a quota.

For affected assets, technical-source captures, adapted guidance or attribution decisions, use the [assembly and attribution details](../reference/authoring-details.md#preserve-meaning-through-final-assembly). Recheck dependent assets when their depicted claims change.

### Give examples a clear job

When examples help the task, distinguish their roles:

| Role                  | Useful purpose                                                                                                                                                                                |
| --------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Starting exemplar     | A complete reference outcome or implementation to adapt to the actual brief. Identify what was retained and changed; copying its identity or content alone does not satisfy a different task. |
| Teaching pair         | A located failure and correction that explain a meaningful distinction. Keep unrelated variables comparable where that supports the lesson.                                                   |
| Catalogue or specimen | A way to find available parts or options; it need not demonstrate a complete successful composition.                                                                                          |
| Evaluation case       | A task with declared criteria and a recorded role in an authorised assessment. A prepared case has no observed outcome until run.                                                             |

One resource may serve more than one purpose, but record that reuse honestly. Exposed exemplars and teaching pairs are not held-out cases. These are optional authoring choices, adapted from the [StageShow source review](../reference/changelog.md#2-november-stageshow-review-and-amendment); they add no required folder layout or example count.

## Scripts and dependencies where the job needs them <a href="#scripts-and-dependencies-where-the-job-needs-them" id="scripts-and-dependencies-where-the-job-needs-them"></a>

For a script, state its purpose, runtime/input contract, outputs, exit expectations, dependencies and useful failure diagnostics. For consequential effects, distinguish completed, partial and failed outcomes; preserve unrelated data and the primary result through cleanup. Follow the [script, dependency and recovery details](../reference/authoring-details.md#scripts-and-dependencies-where-the-job-needs-them) when designing or checking those paths. Planned checks remain unexecuted until run within valid authority; installation and execution each need applicable authorisation.

## Add developer metadata to Jamie-authored skills <a href="#add-developer-metadata-to-jamie-authored-skills" id="add-developer-metadata-to-jamie-authored-skills"></a>

For Jamie’s distributions, identify the creator and current maintainer in a supported location, using Jamie Scott Craik only for the role he holds; brAInwav may identify the publisher or brand. Preserve original attribution for adaptations. Apply [Jamie’s developer metadata profile](../reference/templates.md#jamies-developer-metadata-profile) to skills Jamie originates. Put the expected author, business email, website and the skill’s approved category in the string-valued `metadata` mapping. Preserve original credits for adapted material. For a completed Jamie-authored skill package, run the [developer metadata check](check-package.md#check-developer-metadata-for-jamie-owned-packages) before the package handoff, including for a skill bundled inside a plugin. A discussion-only draft may be returned with incomplete metadata and package checks explicitly unresolved. Record an applicable unavailable check as blocked, and an unattempted check as not run with its reason. That draft handoff does not clear the metadata requirement or establish a validated package.

When the draft is ready for structural validation, follow [Check your skill or plugin](../start/check-skill-or-plugin.md#check-the-package-structure).

### Prepare disclosure evidence before handoff <a href="#prepare-disclosure-evidence-before-handoff" id="prepare-disclosure-evidence-before-handoff"></a>

For a Jamie-authored skill, apply the design portion of the [per-skill disclosure check](../reference/validation-details.md#check-progressive-disclosure-for-each-skill) to the final draft: identify the entrypoint contract, resource loading conditions, task routes and preserved constraints. Perform permitted read-only review and prepare the applicable mechanical checks and representative task-probe plan for the next authorised stage. Do not execute behavioural probes within this drafting SOP. Record them as **not run — outside authoring scope**, with the later acceptance route identified. The draft can be ready for handoff while full adoption or release acceptance remains incomplete. Keep maintenance check records outside ordinary runtime loading rather than copying the SOP into the skill.

## Completion evidence <a href="#completion-evidence" id="completion-evidence"></a>

Retain the draft identity, invocation choice and rationale, source comparison, required-resource checks, applicable per-skill disclosure outcome and unresolved facts. This teaching example has not been executed as a skill.

## Recovery and stop points <a href="#recovery-and-stop-points" id="recovery-and-stop-points"></a>

If a source fact is missing, retain the uncertainty and continue unaffected work. If the host contract is unknown, withhold conformance claims. If a draft already serves the brief, unchanged is a valid outcome.

## Related guidance <a href="#related-guidance" id="related-guidance"></a>

[Principles and requirements](../reference/active-rules.md): R1/R2/R4/R7/R8/R9/R12/R10/R13/R14/R15/R17/R20/R22/R23/R28/R30/R36/R42/R46. [SOP-02](update-plugin.md) covers existing packages; [SOP-03](check-package.md) covers checks.

Use the [check record](../reference/templates.md) and [status/evidence legend](../reference/status-evidence.md). For a Jamie-owned, SDK-managed plugin and its skills, the [default roles](../reference/decision-authority.md#default-roles-for-jamie-owned-plugins) apply: the author does the work and keeps the evidence with the candidate, and Jamie approves. For other packages, operational doer, approving reviewer and evidence keeper remain **UNASSIGNED** unless an attributable task-specific decision supplies them. Documentation maintenance is separate: the [authority record](../reference/decision-authority.md) records Jnr as SOP maintainer, Codey, Skillify, Grumps and Red Team as reviewers, and Jamie's retained approval decisions. Reviewing does not confer implementation ownership or approval power.
