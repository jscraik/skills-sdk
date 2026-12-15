# Start here

**Status:** Editorial/source-reviewed draft; operational checks not performed. **Revised:** 7 December 2026.

Start with the requested outcome, the material and the permitted action. Read the [plugin-quality summary](../#what-makes-a-good-plugin), then choose the applicable procedure. Reading and drafting do not require a running SDK.

## Guides for using the SDK

* [Run your first SDK validation](first-validation.md)
* [Check your skill or plugin](check-skill-or-plugin.md)
* [Fix a blocked SDK validation](fix-blocked-validation.md)

## Skills SDK project documentation

Use this library for procedures and check records. For SDK setup, command behaviour and implementation details, use the [Skills SDK documentation index](https://github.com/jscraik/skills-sdk/blob/c0433c5219df5953d8f42ee8e471c3fca632d341/docs/README.md). The links below use SDK revision `c0433c5`. If you run a different version, open its release tag or commit in the [Skills SDK repository](https://github.com/jscraik/skills-sdk), then use the command reference at that revision.

* [Run your first SDK check](https://github.com/jscraik/skills-sdk/blob/c0433c5219df5953d8f42ee8e471c3fca632d341/README.md#quick-start)
* [Look up a CLI command](https://github.com/jscraik/skills-sdk/blob/c0433c5219df5953d8f42ee8e471c3fca632d341/docs/cli.md) or [integrate with the Python API](https://github.com/jscraik/skills-sdk/blob/c0433c5219df5953d8f42ee8e471c3fca632d341/docs/api.md)
* [Understand the SDK architecture](https://github.com/jscraik/skills-sdk/blob/c0433c5219df5953d8f42ee8e471c3fca632d341/ARCHITECTURE.md) or [contribute to the project](https://github.com/jscraik/skills-sdk/blob/c0433c5219df5953d8f42ee8e471c3fca632d341/CONTRIBUTING.md)

## Find the procedure for your task

1. **Name the result and mode:** create, review, edit, plan or verify. Identify the source/version and consequential unknowns. Review returns findings; it does not silently become an edit.
2. **Choose one starting procedure** from the [task menu](../): SOP-02a for a new plugin, SOP-01 for skill instructions, SOP-02 for an existing plugin. Follow other procedures only where the task requires them.
3. **Read the starting conditions, actions and stop points.** Open a specialist link when its stated condition applies, before the action that depends on it. Use [Understand the parts](concepts.md) for terminology and the [principles reference](../reference/active-rules.md) for applicable guidance.
4. **Record what happened** using Completion evidence and the relevant [check record](../reference/templates.md). Keep a plan, saved package and successful runtime task distinct.

Before execution, installation or sharing, satisfy the [authority and safe-execution prerequisites](../reference/status-evidence.md). Reuse valid existing authorisation; resolve only a material change or missing prerequisite.

## Use the same decision pattern, with detail suited to the task

For each applicable step, establish **when it applies → inputs and authority → action → expected result and check → completion or recovery**. This is a decision pattern, not a mandatory layout for every skill or reference.

| Task                                              | Detail needed                                                                                                                                            |
| ------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Read, draft or make a small reversible correction | Identify the outcome and scope, preserve required meaning, check proportionately and report the result. A short note can suffice.                        |
| Create or change a package, resource or script    | Also identify component roles and dependencies; check applicable structure, meaning, delivery and consequential failure paths. Record unverified claims. |
| Execute, delegate, install or release             | Also satisfy the applicable authority, environment, coordination and destination requirements before their dependent actions.                            |

Reuse the [task brief and check record](../reference/templates.md). For a consequential requirement, identify its source, applicability, checking component, evidence and failure outcome through the [contract register](../reference/contracts-gates.md). A nearby successful check cannot replace missing evidence.

## When a prerequisite is missing

Stop only the dependent action; record the missing input, capability, contract or authority and the evidence needed. Continue independent authorised work. For a failed operation or uncertain save, use [SOP-09](../evaluate/diagnose.md) before retrying: an error does not prove nothing changed.

Use the [authority record](../reference/decision-authority.md) for decision ownership and the [contract register](../reference/contracts-gates.md) for requirements. Preserve unresolved owners and commands. This route is navigation guidance, not evidence of an independently observed reader trial.
