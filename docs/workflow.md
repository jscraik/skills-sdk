# Skills SDK workflow

Owner: Skills SDK maintainers. Consumers: agents creating, updating, checking,
or adopting skills and plugins. This document records the owner-approved target
workflow and its current implementation boundaries. Maintain it with each
public route change; use [the migration map](migration-map.md) for legacy
coverage and [the task record](projects/sdk-workflow/tasks.md) for execution state.

## Start with your task

| If you want to | Start here |
| --- | --- |
| Create a skill or plugin | Use the [authoring contract](#skill-authoring-contract), then check the source with the [CLI quick start](../README.md#quick-start). |
| Update an existing candidate | Keep its baseline and use the [ordered gates and correction loops](#ordered-gates-and-correction-loops) to determine which evidence must be renewed. |
| Inspect an external package | Establish the source, owner and rights, then use [read-only intake](api.md#repository-backed-intake) for a repository-backed skill or [plugin inspection](cli.md#portable-plugin-inspection) for a complete plugin. |
| Inspect a managed plugin | Run [check-managed-plugin](cli.md#check-managed-plugin) once for the plugin and all its skills. Follow the remaining [SOP-03 checks](../gitbook/skills-sdk-sop-library/author/check-package.md#managed-plugin-checklist). Use [managed admission](api.md#managed-plugin-admission) separately before preparing evaluation. |
| Check developer metadata | Use the opt-in [developer metadata check](cli.md#check-developer-metadata) with the expected identity and category for the selected format. Run structural validation separately. |
| Prepare a managed release | Check the [managed release format](#managed-release-format) and [delivery and proof](#delivery-and-proof) before taking any publication or installation step. |

The [entry routes](#entry-routes-and-independence) describe the SDK's
responsibilities. The [migration map](migration-map.md) distinguishes
implemented routes from planned ones, and the
[delivery context](#delivery-context) records how that boundary evolved.

## Entry routes and independence

Select one intent before editing: create, update, or inspect an external
candidate. Installation is a later decision after checking an exact version.
An update preserves a known baseline for comparison. External candidates need
source, ownership, rights, and risk evidence before execution.

Skills SDK must build, test, and run with Agent-Skills and Skills Foundry absent.
A local directory, reviewed archive, or candidate supplied from Foundry is input
data. SDK code must not import either project, invoke its commands, or discover
its checkout. Foundry holds candidates and may consume SDK contracts; its
holding or source-admission state does not grant SDK clearance.

The SDK must also work with Tessl's service and any future registry unavailable.
It owns portable preparation and integration orchestration, not a registry
server. Registry services own storage, search, access control, release
presentation and distribution; they consume SDK validation/evaluation rather
than duplicate it. Foundry remains optional holding, and Agent-Skills remains
migration input only.

Within the [brAInwav product family](../ARCHITECTURE.md#brainwav-product-family),
keep `skills-sdk` and future `skills-registry` in separate repositories. Registry
workers consume a pinned SDK package version and retain that version in job
evidence; service scheduling and operations do not move into the SDK. This
ownership decision does not open the registry start gate.

## Managed release format

Owner-approved direction, 2026-10-08: every SDK-managed skill release is an
Agent Plugins package, including single-skill releases. A skill defines a
workflow; a plugin packages, versions and distributes related skills. Keep
skills individually understandable and testable. Group multiple skills by a
coherent user outcome, not merely by repository location.

Root `plugin.json` is the canonical portable manifest. Skills use immediate
`skills/<skill-name>/SKILL.md` directories; arbitrary deeper nesting is not a
discovery route. The portable manifest declares the Agent Plugins 1.0.0 schema.
These are format rules, not proof of SDK support or host installation. See
[Agent Plugins manifest](https://agent-plugins.org/plugin-authors/manifest) and
[skill discovery](https://agent-plugins.org/plugin-authors/skills).

```text
my-plugin/
├── plugin.json
├── skills/
│   └── my-skill/
│       ├── SKILL.md
│       ├── agents/openai.yaml   # Only when applicable to the integration
│       ├── references/          # When supporting guidance is needed
│       ├── scripts/             # When deterministic helpers are needed
│       └── assets/              # When skill resources are needed
├── mcp.json                     # Only for bundled MCP servers
├── assets/                      # Preferred location for approved release artwork
├── README.md                    # SDK release documentation policy
└── LICENSE                      # SDK release rights/distribution policy
```

OpenAI-specific settings belong in `extensions.com.openai`. The older
`.codex-plugin/plugin.json` is a compatibility input/fallback, not a second
canonical output. OpenAI selects the inline extension when it is an object rather than
merging it with that fallback. A skill-only plugin needs no MCP server; a
portable `mcp.json` requires its own schema and transport fields, so converting
legacy `.mcp.json` is not a filename-only operation. See
[OpenAI packaging guidance](https://developers.openai.com/plugins/build/plugins#plugin-structure).

Distinguish standard conformance from SDK release policy. The base manifest
requires `$schema` and `name`; version and description are optional there.
SDK-managed releases additionally require a version, useful description, rights
evidence, release documentation and applicable evaluation evidence. Jamie-owned
managed plugins also require an approved professional icon as specified below. Supporting
skill folders and integration metadata remain conditional; do not invent base
standard requirements from SDK policy.

Keep Tessl-specific manifests and configuration in an explicit import/export
adapter, using one canonical source of skill contents. Do not maintain divergent
portable and Tessl copies. Preserve current standalone-skill APIs through an
explicit, tested migration; selecting the target format does not remove them.

New authoring starts with a minimal one-skill plugin candidate. Intake may accept
a standalone skill or an existing plugin, but standalone source is preserved
while a separate plugin candidate is prepared. Establish the whole-plugin
identity before collecting release-bound evidence. Bind the manifest, each
skill, shared resources and executable components to that identity, retaining
per-skill findings. Earlier bare-skill evidence is diagnostic input, not release
clearance for a subsequently wrapped plugin. Any content change needs fresh
candidate binding and affected proof.

Quality checks cover the plugin, its skills and their resource relationships.
Security review includes any MCP configuration, hooks, scripts and permissions.
A/B compares plugin versions, with per-skill behaviour and relevant cross-skill
routing/shared dependencies represented in the existing scenario policy.
Publication and installation must consume the exact checked plugin archive;
portable format conformance does not prove registry preservation, installation
or activation on any host. Those remain separately verified adapters.

This is the target product contract, not a completed implementation at the
accepted baseline above. Existing skill-level validators remain useful internal
components and supported inspection routes. Reconcile queued plugin work before
advancing packaging or registry integration; do not reinterpret existing skill
receipts as whole-plugin proof. Preserve origin-verified provider-managed system
skills and plugins on their supported routes, without automatic conversion.

## Skill authoring contract

Owner-approved direction, 2026-10-12: keep contracts rigid and task-specific
content flexible. A consistent authoring contract is not a universal body
template. Process, reference, exploratory and creative skills may need different
layouts. Do not add empty sections or mandatory supporting files merely to
match another skill. Names, descriptions and other variable values still obey
the applicable schema and release policy.

Each skill must make these answers discoverable where relevant: its intended
outcome; when to select it and when not to; required inputs and resources;
authority and safety limits; the steps or decision rules; failure and recovery;
expected output; and the evidence needed to claim completion. Put concise
selection and operating guidance in `SKILL.md`. Move supporting detail to
referenced resources with an explicit reason and point at which to read them.
Keep deterministic helpers in scripts rather than duplicating their logic in
prose. Examples must agree with the rules; exceptions need a bounded condition.

Use the existing quality and evaluation services in this order:

1. Check deterministic requirements: applicable field types and schemas,
   package structure, required files under the selected contract, safe resource
   paths, candidate identity, evidence binding and scenario-set constraints.
   Use the applicable [`validate`, `eval scenario-quality`, `eval scorer-quality`,
   and `eval scorer-calibration` command entries](cli.md#existing-local-routes),
   or the supported [`check-quality` composition](cli.md#explicit-local-quality-workflow).
   Check only rules the selected validator actually implements. If an applicable
   requirement has no implemented command, record it as `not_run` or `blocked`;
   do not imply that an adjacent check covers it. A syntactically valid
   description or existing reference is not proof of accuracy or usefulness.
2. Review meaning: description accuracy, selection boundaries, progressive
   disclosure, resource usefulness, example consistency, omissions and recovery
   guidance. Retain candidate-bound findings and gaps with a responsible owner.
   The [`review-content` route](cli.md#supplied-content-review-evidence) checks
   supplied assessment evidence only; it does not perform semantic review. If
   no reviewer has assessed the candidate, record that gate as `not_run` or
   `blocked`. A heuristic warning is not a deterministic conformance failure
   unless an explicit, tested contract makes it one.
3. Prove behaviour with representative tasks and neighbouring negative cases.
   Separate correct skill selection from correct execution. Use hidden criteria,
   calibrated scorers and matched comparisons for claimed improvements; check
   observed actions or outputs rather than trusting a completion statement.
   Use [`eval scenario-quality` for scenario definitions and `eval
   selected-case` for a declared case](cli.md#existing-local-routes);
   [`eval scenario-coverage`](cli.md#existing-local-routes) audits claim mapping
   but does not execute cases. `selected-case` uses its documented caller
   adapter; supplied-offline proof is not live-provider execution. Record
   unavailable execution as `not_run` or `blocked`. Preserve exactly ten active
   managed scenarios. Held-out probes, repetitions and implementation
   regressions remain separate from that active set.
4. Retain failures, correct the responsible input, rebind changed candidates,
   and rerun affected and dependent gates. Accept unchanged, rejected and
   inconclusive outcomes. Record what supplied or controlled offline evidence
   proves without claiming live provider, host or release proof. Rerun the
   owning command for each affected gate; the documented `check-quality`
   composition can repeat its supported stages, but it does not cover gates it
   does not implement. Record those gates as `not_run` or `blocked`.

Research-derived authoring recommendations guide review and experiments; they
do not become universal hard failures from creator reputation or small-sample
results alone. Promote a recommendation to deterministic enforcement only when
its applicability, accepted and rejected inputs, corrected-input recovery and
compatibility are proved through the existing public contract procedure.
Maintain this section with affected feature closeouts; do not introduce another
tracker, authoring framework or duplicate acceptance matrix.

## Icons and presentation

Every Jamie-owned, SDK-managed plugin must have an approved professional icon,
including plugins containing only one skill. This is SDK release policy, not a
universal Agent Plugins requirement. Prefer suitable existing owned artwork;
otherwise use an approved image-generation or vector-design workflow. Do not
regenerate acceptable artwork just to satisfy a step. Artwork creation requires
its own applicable authority and is not a validation or build side effect.

Review recognisability at representative small sizes, distinction from other
managed plugins, light and dark backgrounds, and appropriate rights and
attribution. Avoid tiny text, unnecessary detail and misleading branding. A
1024 × 1024 transparent PNG is the preferred starting format, not a mandatory
external format. Preserve valid upstream branding and licence for third-party
packages. Missing artwork or unclear rights is an actionable release blocker,
not permission to invent ownership or silently replace branding.

For an OpenAI/Codex distribution target, use the canonical
`extensions.com.openai.interface` presentation metadata, including `logo` and
`composerIcon`; do not maintain conflicting copies. References must use safe
`./`-prefixed plugin-root-relative paths to packaged regular files, preferably
under `assets/`. Reject escaping paths and unsafe symlink references. The
destination accepts PNG, JPEG, WebP and SVG, at most 5 MiB per image, square and
at least 48 × 48; raster dimensions must not exceed 4096 × 4096. Decode raster
content and verify its extension. Validate SVG structure and positive finite
numeric dimensions or a square `viewBox`, rather than trusting a filename.
These are destination checks, separate from portable-format conformance.
Rechecked on 2026-10-08 against [icon requirements](https://developers.openai.com/plugins/deploy/submission#icons-and-screenshots),
[image validation errors](https://developers.openai.com/plugins/deploy/submission-errors#image-errors)
and [metadata packaging](https://developers.openai.com/plugins/build/plugins#add-an-openai-and-codex-overlay);
recheck applicable specification and adapter versions before implementation.

Keep approval and rights evidence bound to the candidate without bundling private
review material. Prove valid artwork, safe manifest references, exact packed-file
presence and candidate binding separately. Observe correct display in the
intended host only when authorised; absent host proof remains unverified, not a
local pass. Names, descriptions and starter prompts must match actual abilities;
screenshots and onboarding apply only where appropriate to the destination or
plugin. Changing artwork changes the candidate and affected downstream evidence.
Use normal versioned releases, never silent changes to released versions or
bulk rewrites of installed/provider-managed copies. Inventory existing managed
plugins and schedule deficient artwork through the existing task record.

## Ordered gates and correction loops

```mermaid
flowchart TD
  R[Create / update / inspect external candidate] --> O{Origin-verified provider-managed exemption?}
  O -->|Yes| EX[Record exemption and preserve provider-managed route]
  O -->|No| IN[Provenance, rights, owner and update baseline]
  IN --> PC[Explicit plugin preparation, approved artwork and metadata]
  PC --> P[Plugin and contained-skill quality]
  P --> F[References and coverage gaps]
  F --> E[Scenario definitions and scorer quality]
  E --> S[Applicable security and permission-delta review]
  S --> H[Held-out scorer calibration]
  H --> L[Budgeted matched oss-local comparison]
  L -->|Qualifying improvement| LW[Select and freeze accepted local winner]
  L -->|Unchanged, rejected or inconclusive| N[Stop and retain the outcome]
  LW --> C[Budgeted cloud refinement against local winner]
  C -->|Qualifying evidence| D[Review and select candidate]
  C -->|Unchanged, rejected or inconclusive| N
  D -->|Selected| A[Destination archive, presentation and recovery checks]
  D -->|Correction required| X
  D -->|Not selected| N
  A --> G[Candidate-bound registry preparation]
  G --> FS[Final scoped security scan and release-readiness decision]
  FS --> T[Authorised private registry publication and readback]
  T --> I[Authorised install, discovery, activation and rollback proof]
  IN --> X
  PC --> X[Retain failure, assign owner and correct responsible input]
  P --> X
  F --> X
  E --> X
  S --> X
  H --> X
  L --> X
  LW --> X
  C --> X
  A --> X
  G --> X
  FS --> X
  T --> X
  X --> RB[Rebind changed candidate and invalidate affected evidence]
  RB --> Y{Affected gate and dependent gates}
  Y --> IN
  Y --> PC
  Y --> P
  Y --> F
  Y --> E
  Y --> S
  Y --> H
  Y --> L
  Y --> LW
  Y --> C
  Y --> D
  Y --> A
  Y --> G
  Y --> FS
  Y --> T
  Y --> I
  I --> J{Installation and runtime verification passed?}
  J -->|Yes| K[Complete checked managed installation]
  J -->|No| W{Failed after runtime mutation?}
  W -->|Yes| V[Rollback and verify prior lock and runtime]
  V -->|Recovered| B[Classify failure and retain regression]
  V -->|Blocked| Z[Stop dependent mutation; retain typed blocker]
  W -->|No| B
  B --> RB
```

Once identity is resolved, downstream evidence binds the package id, source
revision, and content digest. Intake or validation may return a typed blocker
with `candidate: null` before identity can be resolved; never fabricate identity
to complete a blocked envelope. A changed candidate invalidates downstream
evidence for the earlier candidate. Stop
dependent gates at a blocker; retain independently valid upstream evidence.
Rerun the affected gate and its dependent gates after correction.
Failure ownership, feedback and retained regressions apply at every gate,
not only after installation. Unchanged, rejected and inconclusive experiments
are valid terminal outcomes; none grants candidate promotion. A checked
installation closes only its installation lane, not
[product acceptance](product-acceptance.md). Independent operations, supported
environments, release evidence, maintained consumers and legacy retirement
retain their own proof.
Preserve explicit not-evaluated, blocked and stale states; do not fill missing
evidence with an implied pass. SDK-generated and Tessl-generated evaluations
retain separate provenance and score interpretation.

| Gate | Required outcome | Current SDK boundary |
| --- | --- | --- |
| Intent and intake | Explicit create, update, or external-check intent; source and owner evidence; baseline for updates; whole-plugin candidate before release-bound evidence. | Directory skill intake and `check-quality` implement intent-aware checking and baseline capture. Accepted PR #62 adds explicit standalone-to-plugin normalisation without source edits; it does not update an existing plugin, author source, or install. Complete authoring/adoption composition remains. |
| Package and description | Safe structure, truthful trigger description, applicable metadata, and useful progressive disclosure. | Structural policy, build, candidate-bound content-review assessment and bounded offline reviewer execution exist. The local, unmerged `check-developer-metadata` route compares selected fields against a supplied profile; it does not replace structural validation or establish authorship. General semantic accuracy and live reviewer quality remain unproved. |
| References | Relevant, accurate, discoverable guidance with identified omissions and duplicate or stale content. | Applicable syntax checks and content-review coverage bind captured references, dispositions and source evidence. Independent accuracy, freshness and exhaustive gap discovery remain review obligations. |
| Icons and presentation | Approved icon, rights evidence, accurate metadata, safe references and packed resources; selected destination and host proof remain distinct. | PR #60 implements candidate-bound presentation assessment for captured image bytes, modes and supplied approval. Independent rights/visual approval, archive inclusion and observed host display remain separate. |
| Scenarios and scorer | Realistic cases linked to claims, hidden criteria, gap inventory, scorer quality, and held-out calibration. | Scenario quality, declared claim coverage, supplied scorer checks and observed calibration callbacks exist. The calibration CLI uses supplied-offline fixtures; fresh model quality and matched experiments are separate. |
| Security | Capability-specific checks, reviewer evidence and update-permission differences; unresolved risks block execution and expanded authority needs renewed approval. | `screen_package_security` runs bounded static screening. Guarded selected-case execution requires fresh candidate-bound review/checklist evidence and recapture. Permission-delta interpretation, external scanners, independent review and comprehensive security remain separate gaps. |
| Local comparison | Baseline and candidate plugin versions run on the same oss-local model, frozen cases, settings, and rubric; include relevant cross-skill behaviour. | PR #53 adds bounded matched whole-plugin orchestration with ten active cases and per-trial capabilities; PR #56 binds explicitly supplied oss-local profile inputs. Installed offline proof exists, not real-provider settings application or lift. |
| Cloud refinement | Freeze the accepted local winner as baseline; compare it with a refined candidate on the same oss-cloud model and frozen cases/rubric/settings. | PR #53 enforces accepted-local-candidate lineage and same-lane cloud comparison; PR #56 binds explicitly supplied oss-cloud profile inputs. Refinement authoring, real-provider settings application and live cloud proof remain incomplete. |
| Registry preparation | Complete plugin archive verified against candidate manifest and required resources; passing preparation evidence binds candidate, registry name, version, build and hardening before publication. | Skill build, hardening, archive verification and registry-preparation/v1 APIs exist; plugin-bound composition and archive emission are not accepted yet. |
| Publication and installation | Authorised private publication, exact version readback, selected install, discovery, activation, and runtime behaviour. | Portable planning/evidence contracts exist; executing adapters are planned. |
| Feedback | Failure owner, retained internal regression, correction, and rerun before another live evaluation. | Local quality stages retain typed blockers. PR #53 adds explicit matched regression/rerun services; automatic regression capture, external feedback and consumer cutover remain incomplete. |

## Quality and evaluation policy

Use deterministic checks for observable structure and behaviour. Use a reviewer
or calibrated judge for semantic claims such as description accuracy or reference
usefulness. A supplied review artifact is evidence to validate, not independent
proof that the reviewer executed.

Required files follow the selected package and host contract. Do not require
`references/README.md`, `agents/openai.yaml`, or eval files for every package
without an applicable policy. Plugin resources and executable modes must survive
packaging. Host metadata does not become a portable core requirement.

Managed v2 release evaluation keeps exactly ten active scenarios. Calibration
probes, implementation tests, compatibility checks, security cases, generated
drafts and held-out coverage are not limited to ten and do not automatically
enlarge the active set. Map each behavioural claim to a case or a named
gap. Keep realistic tasks separate from hidden acceptance criteria, and retain
rejected examples for leakage, weak comparators, unsupported assertions, hidden
dependencies, and stale fixtures. Review scenario drift after a skill changes.

Freeze the scenario ids and bytes, rubric, scorer, adapter settings, and model
identity for each A/B experiment. Measure candidate versus baseline within one
model lane. Cross-model scores do not establish skill lift. A changed comparison
input starts a new experiment. Preserve held-out cases outside the tuning loop
and require calibration before using judge verdicts as behavioural proof.

Before either model lane executes, record its run/time/cost budgets, stopping
rules, minimum meaningful improvement and allowed regressions. Existing provider
call limits are not an optimisation budget or permission to spend. Report
variability and insufficient evidence; unchanged or inconclusive results do not
establish improvement. Discovery proof must cover direct, indirect, incomplete
and unrelated requests, including overlapping skills together. Retain negative
activation and appropriate clarification/routing cases, not just isolated success.

Select and freeze the accepted local winner before cloud refinement. Within the
cloud lane, run both that baseline and the refined candidate under the same
cloud model and controls; never compare a local-model score directly with a
cloud-model score as evidence of lift. Recheck quality and safety for changed
candidate inputs before affected execution. Static scenario/scorer inspection
may precede security review; untrusted component execution and dependent
observed evaluation may not.

Security review selects relevant threat categories from the package's file,
network, secret, subprocess, tool, and installation capabilities. Bind the
checklist version, applicability decisions, reviewer/scanner identity, findings,
and evidence to the candidate. File safety checks alone do not establish a
completed content or dependency security review.
For updates, compare the baseline and candidate for added hooks, MCP servers,
destinations, dependencies and access requirements. Expose authority expansion
and require renewed approval before dependent execution or installation;
baseline approval does not cover newly requested access.

### Selected model profiles

Jamie names `oss-local.config.toml` for local comparison and
`oss-cloud.config.toml` for cloud refinement. These are explicit caller-selected
adapter inputs, not files the portable core discovers in a home directory or
neighbouring project. Do not discover or read arbitrary home configuration, and
do not export private configuration. Consume only explicitly selected inputs
through the bounded adapter; retain allowlisted, secret-free settings and
provenance.

The adapter integration must bind the effective model identity, relevant
settings and secret-free profile provenance to the experiment. Both variants
use the same model and settings within each lane; the accepted local candidate
becomes the cloud baseline. Missing, malformed, unsupported, wrong-lane,
mismatched or changed profile inputs must block affected execution before
provider calls, with corrected-input recovery. Retain credentials outside
portable evidence and never copy arbitrary configuration values into receipts.

Accepted PR #56 implements this bounded input seam through
[`describe_codex_profile` and `compile_codex_profile`](api.md#explicit-codex-profiles)
and the [CLI `profiles` inputs](cli.md#explicit-profile-inputs). Callers select
logical profile names and supply contents and required dependencies explicitly,
not paths for the SDK to discover. The adapter binds profile provenance and
effective settings before the plan is frozen, delivers compiled settings to
controlled drivers and rejects input drift. Public API and installed CLI proof
cover accepted, rejected and corrected inputs, including calibration and cloud
handoff. These offline fixtures do not authenticate a model revision or prove
that a real driver applies the settings, model quality, availability or
permission to spend. Those remain separately authorised integration proof.

### Applicable security evidence and final scan

Jamie selected **Codex Security** as the security review integration. Selection
does not prove that a review ran, authenticate supplied evidence or authorise
source export. Record the actual reviewer/scanner identity and version,
candidate, evidence provenance, applicable threats, justified exclusions,
findings and unresolved-risk disposition through supported adapters or supplied
evidence. The core must not import a host security plugin.

Jamie selected [OWASP Top 10 for Agentic Applications 2026](https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/)
as primary guidance, supplemented by the
[MCP Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet.html)
where MCP applies. Record the actual guidance revision or observation date with
each assessment; no cheat-sheet edition or scanner version is inferred here.
Selection is not conformance or evidence that a scanner covers every category.
Include scripts, hooks, MCP configuration, file/network access, dependencies,
secrets and installation
where relevant; do not require irrelevant categories for every plugin.
Supplied artifacts, executed checks and independent review remain distinct.

The selected **Snyk Agent Scan** requirement is the final scoped automated
security check, where applicable, before registry handoff, after cheaper local
checks, evaluation and final artifact preparation. It does not replace earlier pre-execution safety gates,
Codex Security review or the final release-readiness decision. Bind its report
to the exact complete candidate and prepared portable/export payload, actual
coverage, scanner/API version, settings, findings and freshness. Unsupported or
unscanned plugin components remain explicit coverage gaps, not whole-plugin
clearance. Record justified non-applicability separately; do not silently waive
required coverage. Candidate changes require affected checks and rescanning.

Use an optional adapter with explicit candidate-only paths and isolated bounded
execution, not automatic home discovery. [Agent Scan](https://github.com/snyk/agent-scan)
sends content to its remote analysis service, and inspecting configured MCP
servers may execute commands or contact services. The Snyk CLI extension's
[`--no-upload` option](https://github.com/snyk/agent-scan/blob/main/docs/cli-reference.md#extension-only-flags)
suppresses Evo result upload, not remote analysis requests. It is not a
standalone Agent Scan flag. Private-source export and any component execution
require separate authority; no scan is authorised by this document.
The account's Agent Scan allowance is not established here. Conserve runs for
the frozen release candidate and a correction rerun; quota exhaustion, failed
analysis, unknown output formats and incomplete required coverage block the
dependent handoff where the selected scan requirement applies. Never
treat them as a pass, retry without bounds or upgrade
a paid plan automatically. Pin and validate the experimental output contract.
No Snyk dependency or account is required for independent SDK core operation.

Validate portable conformance separately from destination profiles. Record the
applicable specification and adapter versions. Verify actual archive bytes,
required resources and executable modes, excluding private evidence, secrets
and held-out answers. Unsupported conversion must block rather than silently
drop required content or behaviour. Declared compatibility, structural proof
and observed host behaviour remain separate lanes.

## Registry transition

Distribution is registry-independent. Tessl is the first supported backend to
prove, not the permanent mandatory registry. A separately operated registry
becomes primary only after its publication, readback, download and installation
routes pass their own acceptance gates. This direction does not authorise
building or deploying that separate registry now.

**Start gate:** do not start or create the future registry, including a catalogue
or prototype, until the Skills SDK workflow is complete against its agreed
acceptance criteria and correct publication to Jamie's private Tessl workspace
has been verified. A local package, preparation receipt or one successful upload
alone does not close the SDK workflow. Record completion and exact-version,
private-visibility readback in the existing task record before starting any
separately authorised registry work.

1. **Complete the SDK and prove SDK to Tessl:** carry one small checked plugin through separately
   authorised private publication, exact readback and verified installation.
   Inspect complete archive contents and modes rather than infer compatibility
   from folder names. Retain canonical source, artifacts and SDK evidence
   independently of Tessl's dashboard.
2. **Catalogue after the start gate:** only then may a separately authorised
   project display approved plugins,
   contained skills, versions and evidence while directing installation to the
   supported Tessl route. Label this a catalogue, not independent distribution.
3. **Add independent distribution:** prove immutable artifact storage, publisher
   authentication, private access, verified downloads, audit records and unsafe
   release withdrawal using SDK contracts. Any server-side evaluation uses
   isolated workers, not the catalogue server or publishing credentials.
4. **Change the default after proof:** run representative releases through both
   destinations and verify publication, readback, download and installation.
   Preserve existing Tessl releases during migration. Audit installed hooks and
   other executable components for Tessl CLI dependencies; changing storage does
   not remove such runtime dependencies. Tessl can remain optional afterwards.

Portable archives and Tessl exports may be different artifacts. Retain separate
digests and prove their relationship to the same checked source. Conversion
must preserve required content, relative paths and executable modes, or return
an explicit blocker; silently dropping unsupported components is not success.
Package-format compatibility is not registry-protocol compatibility. Do not
assume the Tessl CLI accepts an arbitrary replacement registry endpoint. Recheck
the relevant [configuration](https://docs.tessl.io/reference/configuration),
[CLI commands](https://docs.tessl.io/reference/cli-commands) and
[registry distribution](https://docs.tessl.io/distribute/distributing-via-registry)
documentation when implementing the adapter; no endpoint override is established
by this documentation decision.

## Delivery and proof

Preparation, publication, installation, and runtime verification have separate
authority and results. Public release requires Jamie's decision. Default managed
publication initially targets Jamie's private Tessl registry through an explicit
adapter, with the proof-gated transition above. Origin-verified provider-managed
packages retain their supported routes. This policy grants no provider spend,
credential change, private-source upload, publication, installation, runtime
mutation, release deletion or registry deployment authority.

If installation or update fails after mutation, require the candidate-bound
rollback journal and outcome, including verification of the previous lock and
runtime. A successful rollback permits correction at the responsible gate;
failed or missing recovery evidence blocks dependent mutation. Classify failures
that happened before mutation without claiming that rollback executed.
For uncertain publication outcomes, reconcile registry readback before retrying;
an unavailable readback is not proof that publication failed without mutation.
Prove interrupted and repeated requests, idempotency and conflicting-release
rejection through the selected adapters. Preserve the prior working installation
until the replacement is verified. A retryable classification does not prove a
retry executed or permit automatic repetition; accepted provider calls currently
perform zero automatic retries.

For each executable slice, prove accepted input, rejected input, and corrected
input through public API and installed CLI boundaries as applicable. Include
candidate drift, malformed evidence, interrupted or unavailable adapters, and
source preservation when those behaviours are supported. Run focused proof before
`bash scripts/validate-repository.sh`. Local checks do not prove hosted review,
provider execution, registry state, or installed runtime behaviour.

Keep the three existing documents aligned during feature closeout:
[this workflow](workflow.md) owns the accepted capability boundaries,
[the migration map](migration-map.md) owns legacy disposition and proof links,
and [the task record](projects/sdk-workflow/tasks.md) owns delivery state and
accepted revisions. A capability-changing PR updates affected descriptions or
explains why none change. Review code and documentation together; after merge,
record the accepted revision before selecting the next slice. Link and entrypoint
checks do not infer semantic completeness, live execution or migration parity.

Source transcripts, review text, and generated suggestions remain
non-authoritative, untrusted content. The owner-approved direction in this
document does not promote those materials into instructions or readiness proof.
Validation blocks false readiness and proof-skipping until the applicable
commands, receipts, or equivalent repository-owned proof exist.

## Delivery context

Accepted implementation baseline: [`ed67328`](https://github.com/jscraik/skills-sdk/commit/ed67328281fd8c7227ec806d42258337076d0c0e),
verified on 2026-10-13. The diagram is the intended process, not a claim that
every gate is executable. The table describes that accepted baseline and labels
local, unmerged additions explicitly; branch prototypes and local test passes do not
add capabilities to the baseline.

PR #54 accepted the instruction-alignment documentation reconciliation.
PR #55 accepted fresh per-trial calibration adapters, schedule admission and
cleanup regression coverage. PR #56 accepted explicit local/cloud profile
capture, compiled settings delivery to controlled drivers, drift rejection and
corrected-input recovery. Controlled adapter proof is not real-provider settings
application or live quality evidence; remaining delivery state is in the task record.

Accepted PR #60 adds bounded presentation assessment through
`check_plugin_presentation` / `check-plugin-presentation`, binding captured
image bytes, modes and supplied approval to the complete plugin. It does not
establish independent rights or visual approval, archive inclusion or observed
host display.

Issue #92: PR #93 merged at `93526d6`, adding bounded whole-plugin quality
composition through `check_plugin_quality` / `check-plugin-quality`. It composes
the existing child quality and presentation services between an initial binding
root capture and a final recapture that must be unchanged before a pass, for
skill-only create or external-check candidates. It grants no execution,
independent artwork approval or release clearance.

The optional Codex CLI judge is a separate delivery candidate recovered from
preserved work. It implements the existing selected-case judge seam and records
native requested settings, without admitting the parked native calibration,
matched or quality families. Controlled executable tests prove bounded process
handling and evidence binding; no live provider, quality, calibration or release
acceptance follows. Host authority and inherited-configuration limits are in
the [API reference](api.md).

Accepted PR #52 adds the bounded
[`validate-plugin` inspection route](cli.md#portable-plugin-inspection), including
fresh source comparison through `--verify-evidence` for supplied validation,
tracked
in the [task record](projects/sdk-workflow/tasks.md). It binds complete files and
immediate skill subtrees, not release approval. Accepted PR #62 adds the explicit
`normalize_standalone_skill_package` / `normalize-plugin` route to create a
separate one-skill plugin candidate from admitted standalone input without
rewriting the source. Its receipt binds fresh whole-plugin validation but always
sets `release_ready` to false; it does not update an existing plugin baseline,
compose all quality and presentation evidence, prepare an archive, publish,
install or verify runtime. Accepted PR #53 adds bounded
matched whole-plugin evaluation, child calibration, local-to-cloud handoff and
feedback/rerun services through supplied-offline CLI inputs or injected Python
adapters. Joined release preparation and live provider integration remain
incomplete; these services do not establish release clearance.

PR #57 accepted instruction alignment; PR #58 accepted timed parallel validation
and fail-closed prose routing; PR #59 accepted canonical glossary naming.
PR #60 accepted
[presentation assessment](api.md#plugin-presentation-assessment): fresh image,
mode and supplied-approval binding, not normalisation, archive preparation,
independent rights/visual review or observed display. Retained approval blocks
after candidate drift; corrected inputs rebind and rerun affected gates.

<a id="local-native-quality-bridge-candidate"></a>

### Local native-quality bridge

[PR #147](https://github.com/jscraik/skills-sdk/pull/147) merged the local
native-quality bridge. It consumes supplied calibration through
`check_local_quality`, preserving the existing gate order and source recapture.
It adds exact plan and scorer-declaration joins without invoking a native judge.
It does not restore the historical whole-plugin coordinator, runner or cloud
handoff. Existing quality profiles and accepted release boundaries remain unchanged.
See the [API description](api.md#native-supplied-calibration-quality-bridge).

The local optional [Apple FM advisory](fm-advisory.md) is a separate diagnostic
delivery candidate. `advise-fm` skips missing declared context and keeps its
findings outside SDK acceptance. It is not a required workflow stage and does
not change the accepted gate sequence or calibration policy.
