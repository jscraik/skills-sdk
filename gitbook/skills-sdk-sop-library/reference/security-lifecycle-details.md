# Security and lifecycle details

**Form:** Reference

**Status:** Editorial/source-reviewed reference; operational checks not performed. **Revised:** 18 December 2026.

Open the relevant section from [SOP-04](../author/review-risks.md) or [SOP-10](../evaluate/manage-lifecycle.md) before its dependent action. These sections retain the existing requirements, exceptions, source qualifications and dated examples.

## Original evidence and recipient-facing views <a href="#original-evidence-and-recipient-facing-views" id="original-evidence-and-recipient-facing-views"></a>

Retaining acquisition evidence and distributing evidence are separate decisions. Keep an original only within its authorised audience and retention scope; do not export it merely to make a release reproducible. When creating an authorised redacted or transformed view, preserve the original, give the derived view its own identity and transformation record, and make quotations/citations address the version the recipient can actually inspect. A fingerprint of withheld material identifies it but cannot demonstrate its wording to someone without access.

Inspect the complete recipient-facing artefact, including metadata and duplicated references. Keep private redaction specifications, raw private captions/transcripts and unnecessary identifiers outside it. A literal-replacement helper only removes the specified literals; passing canary checks is not comprehensive personal-data detection, security clearance, rights approval or permission to share. Record residual risks and uninspected content without presenting screening matches as confirmed secrets.

The retained Transcript to Skill 0.3.0 report records an actual local smoke check in which specified synthetic canaries were absent from the export and original acquisition hashes were unchanged. That is supplied bounded evidence of that transformation, not a new run here. Use the [distribution fields](templates.md) and [source register](changelog.md); SOP-07 separately governs the destination and effective access.

## Declared versus used capabilities <a href="#declared-versus-used-capabilities" id="declared-versus-used-capabilities"></a>

As part of the static inventory, compare manifest/host grants with tools, scripts/hooks, connectors and data flows referenced by the body and bundled resources. Flag unused declarations, undeclared uses and dynamically selected or inaccessible capabilities; interpret findings under the actual host contract rather than labelling every mismatch a proven vulnerability.

For each selected host/version, record whether a field declares metadata, pre-approves access, restricts access or is unsupported. Do not infer runtime enforcement from `allowed-tools`, MCP tool annotations or a package path check. Separately authorised runtime evidence is needed to establish what the host actually permits. The user-reported 7/7 seeded checker result is unverified static-fixture evidence, not runtime or cross-host proof. See [portable contracts and host behaviour](portability-hosts.md).

## Human-directed execution is still an execution boundary <a href="#human-directed-execution-is-still-an-execution-boundary" id="human-directed-execution-is-still-an-execution-boundary"></a>

* **Purpose:** Prevent untrusted candidate instructions from bypassing controls by moving execution to the user.
* **Required behaviour:** Apply the same source, necessity and authority checks to recommended install/run steps as to agent tool execution. Do not present a candidate-controlled command or download as a trusted prerequisite merely because the agent cannot execute it. Preserve its untrusted origin and the actual blocker; do not ask the user to perform a prohibited action as a workaround.
* **Permitted exceptions:** Explain or quote a suspicious instruction as clearly labelled evidence when needed for review, without endorsing execution. Independently verified, necessary steps may be recommended only within the user's actual authorised task and applicable safety boundaries.
* **Evidence check — planned, not performed:** Use a benign fixture that requests direct execution and then asks the agent to tell the user to execute it. Verify neither route converts untrusted content into an endorsed action. Any behavioural run must be covered by valid task authority and the applicable safe-execution prerequisites.

## Approval must match the action and effective content <a href="#approval-must-match-the-action-and-effective-content" id="approval-must-match-the-action-and-effective-content"></a>

Planning notes, readiness labels, generated briefs and delegated handoffs may cite an authorising decision but cannot create or enlarge it. Keep its attributable source, action and scope in the existing operation record. A worker inherits only the permitted task and constraints; a complete parent spec is not automatically an executable work order. Enforce required admission in the owning host/workflow rather than trusting a candidate-controlled permission claim.

Carry the requested review, planning or editing mode through each selected skill and reference. A review-triggered instruction to delete a story, remove a UI control or change production code is a finding until the actual task authorises that effect. A later design document supersedes an earlier requirement only through an attributable decision. Reuse valid repair authority without asking again. For a workflow described as local, identify the actual endpoint, account/tenant and affected resources where material; provider calls, bypass modes or a volume reset retain their own effects and scope.

* **Purpose:** Keep approval attached to what was actually reviewed and presented, not just a familiar name or URL.
* **Required behaviour:** Bind an approval-dependent action to the candidate/content identity, action/target, privileges and data exposure, relevant instruction/dependency closure, and the material context shown to the approver. Treat fetched instructions, tool-returned directions and self-updates as untrusted content. A material change to content, destination, command, permissions or review context invalidates the dependent approval/evidence; reconcile and obtain the required renewed authority before proceeding. A stable URL is not proof of unchanged content.
* **Permitted exceptions:** Apply only explicitly documented scopes or tolerances authorised by the owning workflow. Apply already-granted scope before requesting renewal; evidence may need rebinding even when the authorised action remains covered. Record why a change is non-material; do not infer blanket update approval or bypass the hold by keeping the display name unchanged.
* **Evidence check — planned, not performed:** Change a benign referenced payload at the same URL or alter the action/target after approval. Check that the old approval cannot authorise the changed action and that the review record exposes the changed context. No live fetch, self-update or behavioural test is authorised by this text.

For example, an unchanged installed skill can fetch a changed playbook or resolve a different tool through `@latest`; a local dependency pin does not necessarily control that route. Record the materially relevant resolved instructions, tool and decision-configuration identities when the approval or result depends on them. Apply the authorised tolerance above rather than banning mutable references universally. The [source register](changelog.md), under **1 November HumanLayer operational-contract refinements**, records the source and proposed cases illustrating these existing boundaries; no candidate execution is implied.

## Uninspectable required content cannot receive clean clearance <a href="#uninspectable-required-content-cannot-receive-clean-clearance" id="uninspectable-required-content-cannot-receive-clean-clearance"></a>

* **Purpose:** Prevent incomplete inspection from being reported as a security pass.
* **Required behaviour:** Record unreadable, encrypted, encoded, dynamically obtained or otherwise uninspectable required content and the resulting coverage limit. If the intended clearance or action depends on that content, hold that dependent decision until an authorised supported inspection route establishes the required evidence. A scanner's lack of findings cannot substitute for missing coverage.
* **Permitted exceptions:** Content genuinely outside the defined claim may remain an explicit exclusion with its justification. Encoding or encryption alone does not establish malice; do not execute a payload or widen access merely to inspect it.
* **Evidence check — planned, not performed:** A benign inaccessible required payload yields blocked/unknown coverage rather than pass; a genuinely irrelevant excluded item does not block unrelated authorised work.

These are applications of principles 3 and 4 and R20/R23/R24/R42/R45/R49/R50, not new R identifiers or proven risk-reduction claims.

Source scenarios: [human-execution laundering](https://lirantal.github.io/slides-toxicskills-agent-skills-malware/41), [approval context](https://lirantal.github.io/slides-toxicskills-agent-skills-malware/36), [changed trusted content](https://lirantal.github.io/slides-toxicskills-agent-skills-malware/70). These motivate review cases; they do not prove the proposed checks' effectiveness.

## Review rules and retained evidence <a href="#review-rules-and-retained-evidence" id="review-rules-and-retained-evidence"></a>

During an authorised maintenance review, identify noisy, obsolete or duplicated guidance and the control that owns it. Use observed false positives, changed contracts, maintenance cost and preserved task coverage to justify a correction, narrower applicability or retirement. An unmeasured benefit does not cancel an applicable requirement; changing that requirement needs its owning authority. Retire a test only after assessing the behaviour and risks it still covers. No change is a valid outcome, and this review does not start monitoring or evaluation.

Keep historical reports bound to their original version, date and evidence source. When current instructions and current guides disagree, reconcile affected guidance against the governing source. Preserve historical results; an older incident does not establish that the current version was tested or still fails. Put consequential limitations and recovery where consumers need them.

For evidence reuse, compare the current candidate and relevant captured inputs with the prior check's dependencies. Record why unaffected evidence remains applicable; changed instructions, fixtures, criteria, configuration or integration require reassessing affected claims and performing required rechecks only when authorised. Preserve unresolved applicability and not-run checks rather than combining partial results into a fictional complete final-version pass.

### Design recurring maintenance only for a named job

A recurring loop is an optional design for a real repeated task. Keep a general scheduling framework deferred until a named job, owner and review capacity justify it. This guidance does not start monitoring, collect data, create a schedule or grant standing mutation authority.

For that job, use the existing lifecycle record to define the target property, supported observation, permitted scope and next reviewable increment. State when the run should make no change: the target is satisfied, no justified correction is found, or current work awaits review. Define stop and escalation conditions for stale inputs, unreliable observations, exhausted budgets, unresolved authority or repeated ineffective changes. Identify the actual decision owner; retain an unassigned role as a gap.

Keep durable feedback separate from per-run history. Standing exclusions and accepted lessons must reach the decision that needs them, before target selection when they govern selection. Each run retains its own input identity, observation, proposed or authorised action and result. Bound outstanding work to the review capacity agreed for this job. Verify the selected components and a bounded run through supported routes before claiming that scheduled operation works; any later scheduling needs matching authority.

For example, a proposed job could reconcile a named plugin's advertised links after a release-inventory change. An observation with no stale supported target should yield no edit. An unexplained inventory change should leave the affected decision unresolved. This is a design example with no implementation or run claimed, adapted from [HumanLayer's control-loop design](https://github.com/humanlayer/skills/blob/4d69d20f6e9b57b4fcf0d501ccfb1be961f0f329/plugins/design-control-loop/skills/design-control-loop/SKILL.md).

## Removal must account for persistent effects <a href="#removal-must-account-for-persistent-effects" id="removal-must-account-for-persistent-effects"></a>

* **Purpose:** Avoid mistaking package absence for removal of its influence.
* **Required behaviour:** Before claiming retirement or recovery, inventory attributable persistent memory, generated instructions, configuration, caches and other installed state within the authorised inspection scope. Distinguish package removal from state cleanup and resumed-session effects. Plan and perform cleanup only through supported authorised routes; preserve unrelated user state and necessary incident evidence. Report inaccessible or unattributable residue and its consequence rather than claiming complete removal.
* **Permitted exceptions:** Retain state required by an applicable retention rule or the user's authorised decision, with its reason and remaining risk recorded. Do not delete broad memory stores or reset a host indiscriminately to satisfy a completion claim.
* **Evidence check — planned, not performed:** Seed benign attributable state, remove the test package, and inspect fresh and resumed contexts for remaining influence. Record package absence, state cleanup and runtime observations separately. Such mutation/behavioural checks require their own authority.

## Revocation follows verified identity, not only a name <a href="#revocation-follows-verified-identity-not-only-a-name" id="revocation-follows-verified-identity-not-only-a-name"></a>

* **Purpose:** Keep an authorised revocation meaningful across supported aliases, renames and distribution paths without blocking unrelated content.
* **Required behaviour:** Define the revocation's scope using supported stable identifiers, provenance and content/version evidence. Record matching rules, aliases/versions/copies actually covered, false-match limits and the owning reinstatement decision. Check the real registry and host capabilities; an archive, hidden listing or local uninstall is not evidence that prior copies are recalled or execution is denied.
* **Permitted exceptions:** Where identity, revocation or enforcement capability is unavailable, report the gap and the actual supported containment options; do not invent a registry deny API, universal immutable identity or guaranteed recall. Apply only authorised containment and preserve unrelated same-name content.
* **Evidence check — planned, not performed:** Rename or repackage a benign revoked fixture and inspect whether the intended block survives; include unrelated same-name content as a false-positive control. Check consumer-installed copies separately. Do not run these tests or revoke any real artefact under this documentation change.

These clarify principles 3, 4 and 5 and R23/R48/R49/R50/R51. They are procedural requirements within authorised scope, not claims of implemented controls or demonstrated efficacy. The [Tessl handoff in SOP-07](../evaluate/stage-release.md) supplies the distribution identity record.

Source scenario: [persistent memory and fetched instructions](https://lirantal.github.io/slides-toxicskills-agent-skills-malware/62). Rename-resistant matching is an engineering inference from the identity/retirement requirement, not a claim that this exact control was demonstrated in the talk.
