# Understand the parts

**Edition:** 0.1 · **Status:** Editorial/source-reviewed draft · **Prepared:** 22 October 2026 · **Revised:** 20 December 2026

**Form:** Explanation

A skill gives an agent guidance for a recognisable job. Its name identifies the job. Its description refines selection where visible. Its body explains the work. A plugin packages skills and any applicable connections or resources. The host is the application delivering guidance and controlling available actions. A candidate is the exact version under review; an artefact is a saved output such as a draft, package or report.

Use this page to understand those relationships before choosing a procedure. It explains the library's terms; it does not supply installation commands or establish that a host implements every documented control.

## Terms used in the procedures

| Term              | Meaning here                                                                                                                         | Why it matters                                                                                                                               |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------- |
| Baseline          | The identified reference version or condition used in a comparison.                                                                  | Comparing against an unspecified or changed baseline can make a result uninterpretable. A baseline is not automatically the selected winner. |
| Candidate binding | The record connecting a check to the exact candidate and relevant inputs, criteria, checker and environment.                         | A result for an earlier candidate cannot silently approve a later one.                                                                       |
| Digest            | A computed fingerprint of specified bytes or a defined content manifest, using a named method.                                       | It identifies the material compared; it does not prove truth, safety, rights or approval. An unavailable digest must not be invented.        |
| Rubric            | The stated criteria used to assess an output, including anchored judgement criteria where needed.                                    | A rubric definition is not evidence that assessment ran or that the assessor is reliable.                                                    |
| Gate              | An applicable requirement that must be satisfied before a dependent action under its governing contract.                             | Its authority, applicability and required evidence must be known. Writing a gate in an SOP does not implement enforcement.                   |
| Archive closure   | Checking that the built package contains the required entry points and resources, with references resolving for the selected target. | A source-tree check alone does not establish what the distributed archive contains.                                                          |
| Readback          | Retrieving the saved destination content and comparing it with the intended content at a stated scope.                               | A successful write response, file inventory, all-text comparison and complete-package comparison establish different things.                 |

For result labels such as **pass**, **blocked**, **not run** and current evidence applicability, use [Status, authority and safe execution](../reference/status-evidence.md). For fields to record them, use [Templates and check records](../reference/templates.md). These definitions explain existing procedures; they add no package schema or universal metadata requirement.

## Guidance, enforcement and evidence

Human standard operating procedures (SOPs) explain how to make decisions and record results. A machine-readable authoring profile, if separately agreed and supported, can encode selected inputs and traceability. SDK and host controls enforce only their implemented contracts. A written rule does not create a sandbox, validator, permission or release gate.

Keep historical research separate. An observation from one host, model or package revision may inform a choice without establishing general usefulness. Requirements still apply within their scope even when their benefit has not been measured.

## Principles, requirements and techniques

Follow applicable principles to guide judgement; comply with requirements under their actual authority; choose techniques to fit the task. A principle gives a purpose and expected behaviour for a relevant decision. A requirement is mandatory within its actual authority and scope. A technique is one possible way to apply guidance; it is not automatically a required format or gate.

Read each applicable R entry at clause level: a single entry can combine policy, host requirements, conventions and proposed mechanisms. Identify genuinely permitted exceptions and checks without weakening the governing requirement. The [six principles and retained R register](../reference/active-rules.md) provide navigation; all evidence labels and historical limits still apply.

## The nine responsibility groups

The map supports navigation and dependency decisions. It is not a mandatory execution sequence. The group names and SOP numbers serve different purposes: a group identifies a responsibility, while an SOP describes a task. One SOP can cover more than one group; lifecycle procedures also cover work outside this map.

| Group       | Question                                                      | Relevant procedure                                                        |
| ----------- | ------------------------------------------------------------- | ------------------------------------------------------------------------- |
| Identity    | What exact subject, source and intent are we reviewing?       | [Draft](../author/draft-skill.md) or [update](../author/update-plugin.md) |
| Validation  | Which applicable requirements does this candidate meet?       | [Check structure and delivery](../author/check-package.md)                |
| Security    | Which risks must be resolved before the next action?          | [Review risks](../author/review-risks.md)                                 |
| Eval prep   | Are cases, criteria and judging ready?                        | [Prepare an evaluation](../evaluate/prepare-evaluation.md)                |
| Local eval  | What does an authorised matched local comparison show?        | [Run an evaluation](../evaluate/run-evaluation.md)                        |
| Cloud eval  | What does an authorised same-cloud-model comparison show?     | [Run an evaluation](../evaluate/run-evaluation.md)                        |
| Staging     | Is the exact artefact prepared with its required evidence?    | [Stage a release](../evaluate/stage-release.md)                           |
| Publication | Was the authorised version stored at the intended visibility? | [Stage and publish](../evaluate/stage-release.md)                         |
| Runtime     | Does that installed version work on the target host?          | [Verify runtime](../evaluate/verify-runtime.md)                           |

At each applicable boundary ask: Does it apply? Is it authorised? Is the capability available? What does the evidence establish? A draft can finish at a reviewed document. An evaluation can finish unchanged, rejected, inconclusive or not selected. Skipping a required gate does not pass it. When an authorised task requires a complete journey, retain every applicable boundary in that task rather than using this navigation map to omit work.

## Distribution and lifecycle decisions

The nine responsibility groups are a navigation map, not an exhaustive lifecycle sequence. [SOP-02a](../author/create-plugin.md) supplies a plugin-creation route, and [SOP-10](../evaluate/manage-lifecycle.md) handles versioning, recovery planning, review triggers, deprecation and retirement. Within publication, private distribution and public release/listing require distinct grants for their actual destinations; neither authorises installation.

## What a check proves

Each result answers one question. The SOPs link here instead of repeating these limits at every step, so when a step says "record the result", read it as "record the result, which proves only what this table says".

| Result | Proves | Needs its own evidence |
| ------ | ------ | ---------------------- |
| Structural pass (`validate`, `validate-plugin`) | The files match the selected format at that revision | Meaning, delivery, behaviour, benefit |
| Metadata or presentation pass | The checked fields and assets match the supplied profile or approval | Rights, visual quality, host display |
| Build receipt | That exact candidate was built read-only | Release approval, installation |
| Delivery observation | The named guidance reached the model in that host and version | That the model followed it |
| Adherence observation | The instructions were followed in that run | Improvement over a baseline |
| Matched comparison | A difference against the baseline under frozen conditions | Results in other conditions or hosts |
| Publication readback | The destination holds the artefact with the access you read back | Installation or runtime behaviour |
| Installed observation | That host loaded that candidate | Other hosts, later versions |

A result stays bound to the candidate revision it ran on. Any edit makes it stale until rerun.

Package validity concerns structure. Delivery concerns what actually reached the model. Adherence concerns applicable instructions followed in actions and output. Benefit concerns improvement against a suitable comparison, including costs and regressions. Installation, publication and effective reader access each require their own observations.

For example, release notes may preserve every supplied warning yet offer no detected improvement over a baseline. A successful format check cannot resolve that question. Unknown host details limit host-specific conformance claims; they do not prevent drafting useful general guidance.

## Pick the right document

Use SOPs as how-to guides for a practical task. Use the principles/requirements and status references for lookup. This concepts page explains relationships. The release-notes example in SOP-01 illustrates decisions; it is not a completed tutorial run or a measured improvement. Return to the [task menu](../) to choose the procedure for your work.
