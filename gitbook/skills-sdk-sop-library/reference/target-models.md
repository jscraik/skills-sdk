# Write for the target models

**Edition:** 0.1 · **Status:** Maintained reference · **Prepared:** 18 December 2026

**Form:** Reference

A skill is a prompt. The model that runs it decides what each line means, so write for the models that will actually load it. This page records which models those are and how their vendors say they read instructions. It applies R37 (*Pick the right model*) when you write a skill and R51 (*Recheck after model changes*) when a target model changes.

## Default target profile for Jamie-owned plugins <a href="#default-target-profile" id="default-target-profile"></a>

Unless the plugin's brief names others, a Jamie-owned plugin targets both of these:

| Model | Vendor guidance read | Default reasoning setting to test at |
| ----- | -------------------- | ------------------------------------ |
| GPT-6.3 Astra (`gpt-6.3-astra`) | OpenAI, *Using GPT-6.3*, prompting best practices | The effort the host runs it at |
| Claude Opus 5.5 (`claude-opus-5-5`) | Anthropic, Opus 5.5 migration guide and prompting guide; Anthropic's prompt-audit guidance | The effort the host runs it at; the API default is `medium` |

Record the target models in the brief ([SOP-01](../author/draft-skill.md) step 1). When a host runs a skill on another model, that model joins the profile for the claims you make about it.

Guidance was read on 18 December 2026. **Recheck by:** 18 March 2027, or sooner when either vendor releases a new model or guide, because a rule written for one model can fail on the next. That release is a [review trigger](governance.md#review-triggers-and-readiness).

Sources inspected, by the label each rule below cites:

* **OpenAI guide:** *Using GPT-6.3*, `developers.openai.com/api/docs/guides/latest-model`, checked live on 18 December 2026 when it described `gpt-6.3-astra`. Sections: Independent judgment, Task completion, Progress updates, Writing for others, Code-driven animation.
* **Anthropic migration guide:** *Claude Opus 5.5 migration guide*, `platform.claude.com/docs/en/models/opus-5-5/migration-guide`, checked live on 18 December 2026. Sections: "What every request to Claude Opus 5.5 must satisfy" and "Breaking changes", for always-on thinking and the `medium` effort default.
* **Anthropic prompting guide:** *Prompting Claude Opus 5.5*, `platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5-5`, checked live on 18 December 2026. Sections: Calibrate effort, Prompts written for thinking disabled, Frontend design defaults.
* **Anthropic prompt audit:** the `prompt-audit` guide in Anthropic's `claude-api` skill as bundled with Claude Code 2.1.347 (`shared/prompt-audit.md`), read on 18 December 2026. Sections: Step 3 (the deletion rule) and Group 1, parts 1a to 1d. It is guidance for auditing prompts, not a model page; the live prompting guide does not repeat its rules on emphasis, scripted steps or verification rituals.

## Rules for both target models <a href="#where-both-vendors-agree" id="where-both-vendors-agree"></a>

These are SDK authoring defaults for the target profile. Each rule names its source. A recommendation from one vendor does not establish behaviour on the other model.

1. **Keep what only you know; cut what the model already does.** (OpenAI guide, opening advice; Anthropic prompt audit, Step 3) Context is the audience, environment facts, the quality bar, tool contracts and the reason for each constraint, and it stays. Keep broad instructions when the task relies on them. Before removing a redundant instruction, compare the versions with and without it on the same representative tasks. Keep it if a required outcome regresses or the comparison is inconclusive. Rules 8 and 9 cover only prompts with no task-specific requirement. If removing a line could change an obligation, preserve it and compare the alternatives. See [SOP-05](../evaluate/prepare-evaluation.md#choose-the-evidence-purpose-before-interpreting-results) for the comparison design. The OpenAI guide starts from removing broad instructions one at a time; the Anthropic prompt audit asks of each line whether the model could already know it.
2. **Say it once, at normal volume.** (Anthropic prompt audit, 1a) Write `Use this script when...`, not `CRITICAL: you MUST...`. Anthropic's audit finds that current models follow instructions closely, so emphasis makes them over-apply a rule, and hedges such as "try to" or "if possible" are read as permission to skip a requirement. Keep emphasis for one instruction that tests show the model underweights.
3. **State the outcome, the limits and how to check the result.** (OpenAI guide, Task completion; Anthropic prompt audit, 1c) Give numbered steps only where order matters, such as a command sequence that must run in order. For judgement work, describe what done looks like and how to verify it, and let the model plan. Anthropic's audit finds that a hand-written script for a judgement task lowers quality.
4. **Say what to do when part of the task is blocked.** (OpenAI guide, Task completion) The model should finish what it can, then report what it could not complete and why. Say which results must not be substituted without asking.
5. **Give reasons in prose.** (SDK default; no vendor source) A rule with its reason lets the model handle a case you did not foresee. Use tables and lists for reference data such as commands, fields and statuses; use sentences for behaviour.
6. **Name the reader for anything written for others.** (OpenAI guide, Writing for others) State who reads the output and what they need. Internal notes and working detail stay out of a message unless the reader needs them.
7. **Let the model weigh challenges.** (OpenAI guide, Independent judgment) When a user disputes a result, the skill should ask for the evidence to be weighed, not for the model to give in or to hold its position by default.
8. **Leave private reasoning and routine progress to the host.** (Anthropic prompting guide, [Prompts written for thinking disabled](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5-5#prompts-written-for-thinking-disabled), Anthropic prompt audit 1b, OpenAI guide, Progress updates) Omit generic thinking prompts and scratchpad requests. Opus 5.5 may decline requests for internal reasoning. Keep required explanations, calculations, decision evidence and approval checkpoints. Let the host set the update cadence.
9. **Keep the verification that decides the outcome.** (Anthropic prompt audit, 1d) Drop an empty reminder such as “double-check” when it adds no obligation. Preserve named checks, independent review, failure handling and required proof. For example, keep the instruction to run `validate-plugin` and inspect its result.

## Where they differ <a href="#where-they-differ" id="where-they-differ"></a>

| Topic | GPT-6.3 Astra | Claude Opus 5.5 |
| ----- | ------------- | --------------- |
| Visual design and animation | For code-driven animation, describe how the motion should look, name tools such as WebGL or Blender as examples rather than requirements, and have the model check motion between rendered frames | Name the specific patterns to avoid. A general "avoid a generic look" swaps one default style for another. |
| Progress notes | Responds to an explicit cadence from the host | Notes between tool calls arrive as thinking-block summaries, which a host shows only if it asks for them |
| Reasoning setting | Host-chosen effort; a persistent reasoning mode can work on one task for up to 24 hours; Pro and Ultrafast modes are not supported | Thinking is always on; effort is the only control and defaults to `medium` in the API |

None of these differences calls for separate skill text. Where a skill gives design or motion direction, describe the result and name specific patterns to avoid, which suits both models.

## Prove it on both models <a href="#prove-it-on-both-models" id="prove-it-on-both-models"></a>

Text review cannot show how a model reads a skill. Before claiming a skill works for the profile, run at least one representative case on each target model at the effort the host uses, as part of [SOP-05](../evaluate/prepare-evaluation.md) and [SOP-06](../evaluate/run-evaluation.md). A result on one model says nothing about the other.

When you change a skill to suit one model, rerun the case on the other. When a target model is replaced, rerun the cases and review the rules above against the new vendor guide.

## Not a finding <a href="#not-a-finding" id="not-a-finding"></a>

* A skill that names no model. Skills should not name models; the target profile lives in the brief.
* Exact commands and fixed sequences for fragile operations. Low-freedom text is right where only one sequence is safe.
* Calibrated urgency in a description where the host shows it and the task warrants it.
* A prohibition with its reason, or one tests show the target model still needs.
