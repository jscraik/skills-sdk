# SOP-02a: Create a plugin

**Edition:** 0.1 · **Status:** Editorial draft; operational checks not performed · **Prepared:** 23 October 2026 · **Revised:** 20 December 2026

**Form:** How-to

## At a glance <a href="#at-a-glance" id="at-a-glance"></a>

Each step and the result it should produce. The [procedure](#procedure) below has the full detail.

1. **Define the capability and who owns it.** A brief listing outputs, exclusions, hosts and open decisions.
2. **Pin the package and host contracts.** A recorded version for every contract, or a blocked step.
3. **Scaffold from the template.** `validate-plugin` exits `0` on the scaffold.
4. **Draft the skills and resources.** A `SKILL.md` per skill and a role for every resource it loads.
5. **Declare capabilities and dependencies.** Every dependency declared with its failure message.
6. **Record the version and changes.** A candidate revision, change summary and capability-to-file map.
7. **Hand off to the checks.** A checklist status, with rows not yet run listed.

## It's working if <a href="#its-working-if" id="its-working-if"></a>

Signs you can check without reading the procedure:

* `validate-plugin` passes on the first scaffold, because it came from the template.
* Every advertised skill maps to a file you can open.
* The hand-off carries a checklist status, usually Draft, with the rows still to run listed.

## Purpose and scope

Create a reviewable plugin candidate from an authorised capability brief. This fills the route between skill drafting and complete-plugin checks. It does not authorise installation, evaluation, private distribution or public release.

## Before you start

Have the requested outcome, supplied sources, writing scope and proposed hosts. Choose the [principles](../reference/active-rules.md) relevant to that capability. Consult the [authority record](../reference/decision-authority.md) for unresolved decision ownership, the [contract/gate register](../reference/contracts-gates.md) for the selected operation, and [portable/host distinctions](../reference/portability-hosts.md) for its packaging or host route. Carry valid task authorisation forward. Unknown contracts block dependent conformance claims, not safe general drafting.

For a Jamie-owned, SDK-managed plugin, work towards the [managed plugin checklist](check-package.md#managed-plugin-checklist) from the start. Scaffold the author details, recorded category, icon references and per-skill metadata that it checks. A handoff from this SOP is a **Draft** until every checklist row has run.

## Procedure

Each result below proves only what [What a check proves](../start/concepts.md#what-a-check-proves) says. Creating source files authorises no installation, evaluation, distribution or release.

1. **Define the capability and who owns it.** Name the users, outputs, exclusions, intended hosts and any existing skill that already does part of the job. Choose grouping, a shared source, a router or separate skills only after comparing that overlap, because a duplicate skill splits every later fix in two. A thin wrapper is fine when its purpose and required capabilities are clear. Record proposed ownership; name a person only when they have agreed. **Result:** a written brief that lists outputs, exclusions and hosts, plus every open decision.
2. **Pin the package and host contracts.** For each contract, record its source, exact version or dated snapshot, and whether you verified it. Keep portable packaging, local discovery and host overlays apart, because each has its own rules. **Result:** every contract the scaffold relies on has a recorded version, or the step that depends on it is marked blocked.
3. **Scaffold from the template.** Copy the [managed plugin template](../reference/templates.md#managed-plugin-template), because it already carries the fields the checklist checks. Keep root `plugin.json` and `skills/<skill-name>/SKILL.md`, with each folder name matching its skill's `name`. Put OpenAI listing settings in `extensions.com.openai` and skill-specific OpenAI settings in `agents/openai.yaml`. To package an existing standalone skill instead, run `normalize-plugin` with an admitted intake context, as the [CLI reference](https://github.com/jscraik/skills-sdk/blob/main/docs/cli.md#explicit-standalone-skill-plugin-preparation) describes; it copies the skill, writes root `plugin.json` and validates the result without editing the source, and its receipt is never release-ready. **Result:** `validate-plugin` exits `0` on the scaffold.
4. **Draft the skills and resources.** Write each skill with [SOP-01](draft-skill.md).
   * **Invocation.** Record the [intended route](draft-skill.md#choose-how-each-skill-is-invoked). For explicit-only use, set `metadata.invocation: "explicit"` once. Preview with `skills-sdk prepare-invocation SKILL_ROOT`, then add `--apply` to write both host settings. Compare each with the declared route in [checklist row 10](check-package.md#managed-plugin-checklist).
   * **Resources.** Give every script, reference and asset a role, a loading condition and a permitted path. Keep raw private sources out of the package.
   * **Handoffs.** State what each producer supplies and what the consumer needs, including constraints and open assumptions. Say whether a router recommends or dispatches.
   * **Credits and artwork.** Follow the [authorship convention](../reference/governance.md#authorship-and-attribution) and keep required credits and notices with each delivered unit. Design one distinctive symbol for the plugin's main task, compare it with related plugins and run the [plugin icon acceptance check](check-package.md#plugin-icon-acceptance).

   **Result:** every advertised skill has a `SKILL.md`, and every resource it loads appears in the resource list with a role.
5. **Declare capabilities and dependencies.** Record required runtimes, tools and connectors, who owns each dependency, its pin or provisioning policy and the message a user sees when it is missing. Mark each resource as bundled, external prerequisite or optional; a host-provided tool stays outside the package. Add a preflight only when the contract or the task design needs one. For scripts with real effects, define what completed, partial and failed mean and what is kept or retried, following SOP-01. Inspect scripts without running them, and leave installation to a separately authorised task. **Result:** every dependency the body or scripts use appears in a declaration, with its failure message.
6. **Record the version and changes.** Choose the version policy, or record it as unresolved, and record the candidate identity, a change summary and any release prerequisites with [SOP-10](../evaluate/manage-lifecycle.md). Map each advertised capability to the manifest and the files that deliver it, and keep experimental or excluded material separate where the contract requires it. A draft need not claim a release version. **Result:** a candidate revision, a change summary and a capability-to-file map.
7. **Hand off to the checks.** Run the [managed plugin checklist](check-package.md#managed-plugin-checklist) through SOP-03, review risks with SOP-04, and plan evaluation with SOP-05 only when the task authorises it. Stage through SOP-07 only after the checklist reports **Ready for staging**. **Result:** the candidate has a checklist status, with every row not yet run listed.

### Check every skill and the delivered projection

For a Jamie-owned plugin using this profile, prepare the [per-skill disclosure evidence](../reference/validation-details.md#check-progressive-disclosure-for-each-skill) for every included skill during creation: the design, resource inventory, task routes and later verification plan. Perform only permitted static checks here. Creation can hand off a reviewable candidate with task probes not run; full adoption or release acceptance still requires their current results under the later authorised evaluation/task-verification route. Preserve upstream authorship; one child's pass does not cover siblings. Keep source-maintenance instructions and evidence in the source repository, and select the runtime payload from the actual package/host and release contract. Per-folder `AGENTS.md`, project root documents and maintenance tests are not universal portable-skill payload requirements. Keep required runtime guidance and distribution licences/notices, then verify the source-to-archive map.

### Set the developer and category when creating a plugin

At scaffold time, set Jamie’s author details in the manifest that supplies package identity when Jamie authored the plugin. If Jamie only publishes an upstream plugin, preserve its original manifest author, credits and required notices. Use [Jamie’s developer metadata profile](../reference/templates.md#jamies-developer-metadata-profile) in supported listing fields when the destination identifies Jamie as the developer or publisher. Set the approved category in the effective interface where supported. Record the category choice in the task brief so the [validation check](check-package.md#check-developer-metadata-for-jamie-owned-packages) has an independent expected value. Apply the skill profile separately to each applicable bundled skill.

### Check the intended host when adapting an integration

Before claiming compatibility for an adapted integration, follow the [upstream, package and intended-host checks](../reference/authoring-details.md#check-the-intended-host-when-adapting-an-integration).

For a candidate with a portable manifest, follow [Check your skill or plugin](../start/check-skill-or-plugin.md) to check its structure and the required developer metadata.

## Completion evidence

Retain the brief, owning source, candidate identity, selected contracts, advertised skills, resource/dependency inventory, checks performed and unresolved decisions. Source scaffolding does not establish package acceptance, host selection or useful behaviour.

## Recovery and stop points

Preserve unrelated work. If a schema, owner or capability is unknown, stop only the dependent operation and continue independent authorised work. Do not invent authority or install tools outside the permitted scope to finish the route. Continue applicable verification covered by the task under the [evaluation authority guidance](../reference/status-evidence.md).

## Related guidance

[Principles and requirements](../reference/active-rules.md): R4/R7/R8/R9/R12/R20/R21/R23/R24/R46/R50. [SOP-03](check-package.md); [SOP-04](review-risks.md); [SOP-07](../evaluate/stage-release.md).

For a Jamie-owned, SDK-managed plugin and its skills, the [default roles](../reference/decision-authority.md#default-roles-for-jamie-owned-plugins) apply: the author does the work and keeps the evidence with the candidate, and Jamie approves. For other packages, operational doer, approving reviewer and evidence keeper remain **UNASSIGNED** unless an attributable task-specific decision supplies them. Documentation maintenance is separate: the [authority record](../reference/decision-authority.md) records Jnr as SOP maintainer, Codey, Skillify, Grumps and Red Team as reviewers, and Jamie's retained approval decisions. Reviewing does not confer implementation ownership or approval power.
