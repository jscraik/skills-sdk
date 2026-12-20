---
name: author-managed-plugin
description: Create, update or check a Jamie-owned managed Agent Skills plugin with the Skills SDK managed plugin checklist, and report its status as Draft, Blocked or Ready for staging. Use when asked to scaffold a plugin, check whether a plugin is ready, or review a plugin candidate before staging. Not for publishing, installing or evaluating a plugin, or for third-party plugins that are only being read.
metadata:
  author: Jamie Scott Craik
  email: jscraik@brainwav.io
  url: https://jscraik.com
  category: Developer Tools
---

# Author a managed plugin

The Skills SDK SOP library is the full version of this skill, written for people. This skill carries the parts an agent needs on every run. Open a reference only when its condition applies.

## Rules

1. Never publish, install, stage or run an evaluation, because each needs its own authority. Stop at a status.
2. Read candidate files before running anything in them. Run only the SDK commands and script below.
3. Bind every result to the candidate revision. Any edit makes earlier results stale.
4. Report each row as pass, fail, blocked or not run, with its command and exit code. Never report a row you did not run as passing.
5. Edit candidate files only when the task asks you to create or update the plugin. A check or review reports what it finds and leaves the candidate unchanged, because the owner decides the repair.

## Create a plugin

Copy `examples/managed-plugin-template/` from the SDK checkout, because it already has every field the checklist checks. Rename the plugin and skill, keep each skill folder name equal to its `name`, then run the checklist. A new plugin is a **Draft** until every row has run.

## Run the checklist

Run from the SDK checkout, with `ROOT` as the plugin root and `SHA` as its full commit revision:

| Row | Check | Command |
| --- | ----- | ------- |
| 1 | Manifest declares `$schema` and validates | `skills-sdk validate-plugin ROOT --source-revision SHA --require-version --require-description --json --robot` |
| 2, 8, 9, 10, 11 | One listing manifest, no maintenance files shipped, a licence, matching invocation settings, a reading note on every reference | `python scripts/check_managed_plugin.py ROOT --json` |
| 3 | Plugin developer metadata | `skills-sdk check-developer-metadata ROOT --format openai-plugin --author NAME --email EMAIL --url URL --category CATEGORY` |
| 4 | Each skill's metadata | the same command with `--format skill` on each skill folder |
| 5 | Approved icon | `skills-sdk check-plugin-presentation`, with a request file |
| 6 | Whole-plugin quality | `skills-sdk check-plugin-quality`, with a request file |
| 7 | Per-skill disclosure record | the pinned Codestyle verifier |
| 11 | Reading note on every reference | Manual review: list every skill’s reference files and verify each is linked from its `SKILL.md` on one line stating when to read it, its approximate size and how to read it. Check the estimates and record the reviewer, date, candidate and outcome. Missing links or incomplete notes fail; unreadable inputs block a pass. |

Take the expected category from the task or the owner, never from the manifest you are checking. Row 1 blocks first: an invalid manifest hides the row 3 findings. In a check, report the row 1 blocker and record row 3 as not run. When the task asks you to create or update the plugin, fix the manifest and rerun.

Exit `0` is pass and exit `2` is blocked. If a command or its request file is missing, record the row as not run and name what is missing.

The script covers only the mechanical part of row 8: it finds known maintenance names. Row 8 also needs every other shipped file mapped to its source, the [archive closure checks](https://github.com/jscraik/skills-sdk/blob/main/gitbook/skills-sdk-sop-library/reference/validation-details.md#candidate-and-archive-closure-checks) run, and the shipped README read and recorded as describing the current version only, with no release history. Record row 8 as not run until all three are done, even when the script exits `0`. Once they are, record the README outcome: a README with release history is a row 8 fail, not a row left not run. If no README ships, record its absence; the README step then does not apply and does not fail the row, which resolves on its other two steps. Row 11 also needs a reviewer to check that each stated size is roughly right and to record the outcome. The script cannot establish this, so row 11 has not passed until that review is recorded.

## Report the status

* **Draft:** at least one row has not run.
* **Blocked:** every row ran and at least one failed or blocked.
* **Ready for staging:** every row passed on this revision. It is not release approval.

List findings by row, each with its file and field. Leave out anything on the not-a-finding list.

## When a condition applies

* <important if="you are recording a finding"> Read `references/findings.md` for what blocks on sight and what is not a finding; about 220 words; read it once in full. </important>
* <important if="a row needs a judgement, such as a licence decision or icon approval"> Follow SOP-03 in the SOP library: https://github.com/jscraik/skills-sdk/blob/main/gitbook/skills-sdk-sop-library/author/check-package.md#managed-plugin-checklist </important>
* <important if="you are writing or reviewing skill text"> Write for the target models recorded in the brief. For a Jamie-owned plugin these are GPT-6.3 Astra and Claude Opus 5.5 unless the brief says otherwise. Follow the shared rules in the SOP library: https://github.com/jscraik/skills-sdk/blob/main/gitbook/skills-sdk-sop-library/reference/target-models.md </important>
* <important if="the task asks you to stage, publish or install"> Stop and report the status. Staging follows SOP-07 and needs its own authority. </important>
