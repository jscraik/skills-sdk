# S1 candidate intake state map

This map follows one local intake attempt for a supplied candidate. Use
`intake` for a standalone skill with owner and source context, or
`validate-plugin` for a complete plugin with a root `plugin.json`.
The SDK reports what it captured, any blockers, and the intake decision
where applicable. Foundry can hold the source while the SDK checks it.

Arrows name an event and its guard. **Planned** marks the target
complete-plugin intake transitions. The state labels describe evidence about
the attempt. Check the receipt fields below for the actual SDK outcome.

```mermaid
stateDiagram-v2
    direction TB
    state "Source and context supplied" as Supplied
    state "Request rejected" as Rejected
    state "Validation blocked" as Blocked
    state "Skill normalized" as Skill
    state "Plugin identity bound" as Plugin
    state "Managed intake held" as Held
    state "Managed intake cleared" as Cleared
    [*] --> Supplied: Submit local input [implemented]
    Supplied --> Rejected: Reject intake context [implemented, invalid]
    Supplied --> Blocked: Return findings [implemented, validation blocks]
    Supplied --> Skill: Return receipt [implemented, skill passes]
    Supplied --> Plugin: Return result [implemented, plugin passes]
    Plugin --> Held: Hold intake [planned, evidence missing or disputed]
    Plugin --> Cleared: Clear intake [planned, required evidence agrees]
    Rejected --> [*]
    Blocked --> [*]
    Skill --> [*]
    Plugin --> [*]: End structural inspection [implemented]
    Held --> [*]
    Cleared --> [*]
```

| Outcome | Evidence and next action |
| --- | --- |
| Request rejected | Invalid skill intake context stops the request before source capture. Correct the context or invocation and submit again. At the CLI, exit `2` can also mean a typed result was emitted. Check the output shape before reading a blocker. |
| Validation blocked | Read the typed `blocker` and validation findings for skill intake, or the findings for plugin inspection. The candidate can be null when identity could not be established. A blocked result can retain an identity if capture reached that point. |
| Skill normalized | Read `status` and `decision.decision` separately. With a normalized receipt, failed identity, provenance or rights checks give `block`. When those checks pass and `owner_unchanged` is false, the decision is `needs_owner_decision`. All four checks must pass for `admit`. These decisions use caller-supplied checks. |
| Plugin identity bound | The structural result is `pass` for the complete captured plugin and includes its mode manifest digest and contained-skill results. This outcome establishes structural evidence for the captured source. |
| Managed intake held or cleared | The planned joined route records create, update or external-check intent with provenance, rights and owner evidence. An update also needs a baseline. Keep unresolved cases on hold and clear this gate only when the evidence matches the complete-plugin candidate. Subsequent quality, security and release gates still apply. |

The binding identity is `package_id`, `source_revision` and
`content_sha256`. The caller supplies the revision and establishes its
provenance. The SDK checks the revision format and computes the content
digest from captured paths and file bytes. After source correction, capture
again and rebind any affected downstream evidence to the new identity. After a
context-only correction, rerun intake with the corrected evidence.

## Shared intake for local quality

The [Stage 1 Python API](api.md#shared-stage-1-intake) joins capture and
verified admission for the bounded routes in the
[accepted algorithm](projects/sdk-workflow/stage-1-intake/ALGORITHM.md).
A failure returns `blocked`, unresolved ownership returns
`needs_owner_decision`, and verified current evidence returns `ready` for the
named [S2 local check](s2-package-quality-state-map.md). The API requires an
operator-provided verifier and confirms its evidence version before returning
the handoff. The managed intake transitions above describe the broader target,
including complete-plugin updates.

Start with the [CLI commands](cli.md#existing-local-routes),
[repository-backed intake API](api.md#repository-backed-intake), or
[plugin inspection](cli.md#portable-plugin-inspection). A standalone skill can
also go through [explicit plugin preparation](cli.md#explicit-standalone-skill-plugin-preparation)
to create a separate plugin candidate. The
[intake service](../src/skills_sdk/intake/normalization.py),
[decision model](../src/skills_sdk/models/intake.py), and
[plugin validator](../src/skills_sdk/validation/plugin_package.py) define the
local outcomes. See [the workflow and correction loops](workflow.md#ordered-gates-and-correction-loops)
for the target sequence and return to the
[S1 checklist](projects/sdk-workflow/tasks.md#ordered-checklist).
