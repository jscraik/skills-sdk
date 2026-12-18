# SOP-02a: Create a plugin

**Edition:** 0.1 · **Status:** Editorial draft; operational checks not performed · **Prepared:** 23 October 2026 · **Revised:** 18 December 2026

**Form:** How-to

## At a glance <a href="#at-a-glance" id="at-a-glance"></a>

Each step and the result it should produce. The [procedure](#procedure) below has the full detail.

1. **Define the capability and ownership boundary.** A bounded creation brief and unresolved decisions.
2. **Select the actual package and host contracts.** A supported scaffold plan or a blocked step.
3. **Scaffold only the agreed candidate.** Source files matching the chosen contract.
4. **Draft skills and resources.** Coherent guidance and a traceable resource list for each skill.
5. **Declare capabilities and dependencies.** Declarations that can be checked against the body and scripts.
6. **Prepare version and change evidence.** Traceable candidate and lifecycle decisions.
7. **Hand off to relevant checks.** A Draft candidate for the [managed plugin checklist](check-package.md#managed-plugin-checklist).

## Purpose and scope

Create a reviewable plugin candidate from an authorised capability brief. This fills the route between skill drafting and complete-plugin checks. It does not authorise installation, evaluation, private distribution or public release.

## Before you start

Have the requested outcome, supplied sources, writing scope and proposed hosts. Choose the [principles](../reference/active-rules.md) relevant to that capability. Consult the [authority record](../reference/decision-authority.md) for unresolved decision ownership, the [contract/gate register](../reference/contracts-gates.md) for the selected operation, and [portable/host distinctions](../reference/portability-hosts.md) for its packaging or host route. Carry valid task authorisation forward. Unknown contracts block dependent conformance claims, not safe general drafting.

For a Jamie-owned, SDK-managed plugin, work towards the [managed plugin checklist](check-package.md#managed-plugin-checklist) from the start. Scaffold the author details, recorded category, icon references and per-skill metadata that it checks. A handoff from this SOP is a **Draft** until every checklist row has run.

## Procedure

1. **Define the capability and ownership boundary.** Identify users, outputs, exclusions, intended hosts and existing canonical skills. Compare overlap before choosing grouping, a shared source, router or separate skills. Distinguish reference guidance, procedures and composites; a thin wrapper is valid when its purpose and required capabilities are clear. Record proposed ownership without assigning a person by inference. **Result:** a bounded creation brief and explicit unresolved decisions.
2. **Select the actual package and host contracts.** Record source URL/repository path, exact version/revision or dated snapshot, applicability and verification status. Distinguish portable packaging from local discovery and host overlays. **Result:** a supported scaffold plan or a blocked contract-dependent step; no invented universal layout.
3. **Scaffold only the agreed candidate.** Under the selected Agent Plugins v1 contract, use root `plugin.json` and, when bundling skills, the fixed `skills/<skill-name>/SKILL.md` layout; under the Agent Skills contract, each skill has `SKILL.md` with required metadata and name/folder consistency. Use the selected schema rather than copying a provider's sample indiscriminately. Keep OpenAI plugin-specific settings in `extensions.com.openai` and skill-specific metadata/dependencies in `agents/openai.yaml` where applicable. To package an existing standalone skill as a separate managed-plugin candidate, use `normalize-plugin` with an admitted intake context, as described in the [CLI reference](https://github.com/jscraik/skills-sdk/blob/main/docs/cli.md#explicit-standalone-skill-plugin-preparation). It copies the skill under `skills/<skill-name>/`, writes root `plugin.json` and validates the result without editing the source skill. Its receipt is never release-ready. **Result:** saved source files matching the chosen contract, not a portability or runtime claim.
4. **Draft skills and resources.** Apply [SOP-01](draft-skill.md). Record the [invocation decision](draft-skill.md#choose-how-each-skill-is-invoked) for each bundled skill. Give scripts, references and assets roles, loading conditions and permitted paths; separate raw private sources from distribution. For composed work, identify the producer's output and the consumer's required input; preserve material constraints and unresolved assumptions through that handoff. State whether a router recommends or dispatches within existing authority. Apply the [authorship and attribution convention](../reference/governance.md#authorship-and-attribution), preserving original authorship and using only fields supported by the selected contract. Keep additional credits in accompanying documentation and retain applicable credits/notices in each unit delivered through an authorised route. Design a distinctive symbol for the plugin’s main task. Compare it with related plugins before packaging. Include the artwork and supported manifest references in the resource list and run the [plugin icon acceptance check](check-package.md#plugin-icon-acceptance). **Result:** each advertised skill has coherent guidance and a traceable required-resource list.
5. **Declare capabilities and dependencies.** Record required runtimes, tools, connectors, dependency ownership, applicable pin/provision policy and expected failure diagnostics. Distinguish required bundled resources, required external prerequisites and optional material; a host-provided tool need not be copied into the package. Identify availability checks and supported fallbacks for the selected host. Add a preflight only where the contract requires it or a justified task-specific design calls for it. For scripts with consequential effects, define completed, partial and failed outcomes and relevant preservation/retry behaviour under SOP-01. Keep installation a separately authorised action. Static inspection does not execute scripts or install dependencies. **Result:** declarations and prerequisites that can be checked against the body/scripts and target contract.
6. **Prepare version and change evidence.** Choose the applicable version policy or record it unresolved; capture initial candidate identity, change summary and any release prerequisites using [SOP-10](../evaluate/manage-lifecycle.md). Record the intended distribution set and map advertised capabilities to the selected manifest and candidate contents. Keep experimental or excluded material distinct where that contract requires it. A draft need not pretend a versioned release exists. **Result:** traceable candidate and lifecycle decisions without inventing a semver policy.
7. **Hand off to relevant checks.** Use SOP-03 for structure and archive closure, SOP-04 for risks, and SOP-05 only for authorised planning when evaluation is relevant. Stage through SOP-07 only after applicable gate decisions; never infer a mandatory execution sequence from these links. **Result:** complete-plugin candidate, actual check results and remaining dependent blockers.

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
