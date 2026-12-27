# Architecture

Skills SDK is a portable Python library and CLI for Agent Skills packages.
The CLI calls local services for validation, intake, build and evaluation.
Those services use shared models and core primitives. Provider, registry and
host integrations belong to SDK adapters outside the portable core.

## Start here

| If you need to | Start with |
| --- | --- |
| Run the SDK | [README quick start](README.md#quick-start) |
| Follow package processing | [Standalone build flow](#standalone-build-flow) and the [detailed map](#package-schema-and-integration-paths) |
| Find the owner of a change | [Code map](#code-map) and [common change paths](#common-change-paths) |
| Check what a layer may import or do | [Dependency boundaries](#dependency-direction-and-boundaries) and [architectural invariants](#architectural-invariants) |
| Understand product responsibilities and planned routes | [Product family](#brainwav-product-family), [ownership and migration](#product-ownership-and-migration), and the [workflow](docs/workflow.md) |

## Bird's-eye view

### Standalone build flow

The diagram follows the implemented standalone `build` route. Arrows show
execution order within one invocation.

```mermaid
flowchart TD
    Start([Start standalone build]) --> Input[/Package directory and source revision/]
    Input --> Validate[Run package validation]
    Validate --> Decision{Validation blocked?}
    Decision -->|Yes| Blocked([Return blocked receipt])
    Decision -->|No| Compose[Compose candidate-bound manifest]
    Compose --> Built([Return built receipt])
```

[The CLI](src/skills_sdk/cli/main.py) calls
[`build_skill_package`](src/skills_sdk/packaging/manifest.py), which uses
[the standalone validator](src/skills_sdk/validation/skill_package.py)
before composing a manifest. A blocked result ends the flow with the first
validation finding. An invalid source revision can leave the candidate
unresolved. A passing result binds the manifest and receipt to the captured
candidate. Both paths leave package bytes unchanged.

The builder uses the validator's path-sorted file records to compose the
manifest. A second scan could read a file changed after validation and put
those bytes in a manifest under the earlier candidate identity.

A plugin capture groups files by direct skill and passes those records and
their captured bytes to the same validator. Each child uses paths relative to
its own root. The plugin keeps the full paths and a separate permissions
digest. Importing a claim repeats the inventory checks without reopening
source files. Quality stages select the applicable receipt type and compare
successive captures. A freshness check still needs a new capture.

The [identity checks](tests/test_package_identity.py) follow a skill from a
folder through a standalone ZIP and a restored plugin. They also exercise
saved-release and recovery provenance and the quality-to-safety handoff.

### Package, schema and integration paths

The first map shows three independent calls. Each uses the same validation
service. Intake also requires source and ownership context. Only a successful
build produces a manifest. The next two maps show how the SDK checks contract
payloads and which components consume local evidence.

```text
Standalone package calls
    +--> validate: validation/skill_ir.py and validation/skill_package.py
    |        +--> SkillPackageValidation (pass or blocked)
    +--> intake: intake/normalization.py with SkillPackageIntakeContext
    |        +--> SkillPackageIntakeReceipt (normalised decision or typed blockers)
    +--> build: packaging/manifest.py calls the validator
             +--> validation blocked: blocked PackageReceiptV2 with the first blocker
             +--> validation passed: built PackageReceiptV2 with a PackageManifest

JSON-shaped contract payload
    |
    v
core/schema_registry.py + models/*
    |
    --> successful validation (`None`) after structural and applicable semantic checks, or ContractError

Local candidate-bound contracts
    |
    +--> distribution/private_registry.py
    |    (local receipt composition only; no registry interaction)
    |
    +--> models/provider_execution.py
    |    (locally validated envelopes for externally observed provider evidence;
    |     no external transport or locally proved provider outcome)
    |
    +--> providers/call.py
    |    (bounded offline orchestration through one injected adapter;
    |     no discovery, credentials, network transport, or provider truth)
    |
    +--> lifecycle/planning.py
         (intended runtime-lock transition only; no host mutation)
```

The [optional provider adapters](#optional-provider-adapters) and
[existing-copy maintenance](docs/runtime-copy-integration.md) are implemented
outside the portable core. The [migration map](docs/migration-map.md) tracks
the remaining registry and host installation work. A local plan alone cannot
establish publication, installation or activation.

The CLI is an outer adapter over the implemented local services. `intake`,
`validate`, and `build` execute the package-processing paths above.
`check-local` composes read-only intake, validation, scenario quality, scorer
quality and supplied-artifact calibration. `eval scorer-quality` and
`eval scorer-calibration` also expose their separate static assessment services;
none of these commands proves a live judge ran. `eval
scenario-quality` lazily invokes the separate read-only
`evaluation/quality.py` service, prints its versioned assessment, and exits 0
for a passing assessment or 2 for a blocked assessment. `eval selected-case`
composes one package-local case with an injected bounded provider adapter and
separately bound semantic assertion evidence; it does not own credentials,
provider discovery, model selection, or semantic judging.
The additive Python `execute_selected_case_with_judge` path calls one injected
provider adapter before requesting evidence from an injected judge adapter;
the JSON CLI remains a controlled supplied-output route. Neither path owns
host credentials, adapter discovery, or judge-result storage. `compare-copy`
performs two read-only validations and compares captured files.
`maintain-entrypoint` checks an existing host entrypoint and permits a
digest-bound replacement only with explicit `--apply`. The other lifecycle
names `inventory`, `package`, `project`, and `tessl` are parseable discovery
boundaries and do not perform provider,
installation, runtime, or publication work. See
[Runtime copy integration](docs/runtime-copy-integration.md) for maintenance
authority, backup, platform, and concurrency limitations.

`verify recurring-findings` and `verify pr-sweep-dirty-closeout` execute local
repository-evidence validators. Their proof remains separate from hosted PR
readiness, provider execution and runtime installation. Use
[CLI status](docs/cli.md) for the maintained command surface.

Accepted PR #60 at `ed673282` adds read-only S2 presentation assessment through
`check_plugin_presentation` and its CLI over fresh complete-plugin capture.
Pure models bind supplied approval; optional raster decoding is lazy in the
validation helper. No provider, registry or host dependency enters core.
Asset validity, supplied approval, archive proof and observed display stay
distinct. This is not a standalone normalisation or release-preparation writer.

### Managed plugin inspection and admission

The installed [inspection command](docs/cli.md#check-managed-plugin) and
[managed admission](docs/api.md#managed-plugin-admission) use one inspector
in `host.managed_report`. It checks a private copy against the operator's
profile and returns a schema-validated report. The checkout script reuses
the checklist and keeps its flat list of findings.

[Snapshot handling](src/skills_sdk/host/_plugin_snapshot.py) gives inspection
and offline scanning separate, bounded copies. It checks each copy and its
source after use. Only checkout inspection and delivery comparison may skip
root Git metadata.

`host.managed_admission` runs the checklist once per verified intake attempt.
It matches the candidate, modes and child paths before requesting independent
reviews. It keeps only the source inventory from inspection. After scanning
each child, final review and safety screening, it compares the current tree
with that inventory and rechecks evidence freshness. A saved report grants
no approval. A pass permits evaluation preparation only.

Intake, plugin quality and admission keep separate worker limits. They use
[one submission helper](src/skills_sdk/core/_workers.py) to prevent a task
queued during a failed thread start from running when another caller retries.
Accepted work keeps its slot until it finishes, even after cancellation.

## Code map

The paths below are coarse-grained ownership boundaries. Use symbol search for
the named types and functions; detailed behavior belongs in the module
docstrings and the linked API or CLI guides.

| Area | Responsibility | Start with |
| --- | --- | --- |
| `src/skills_sdk/core/` | Shared typed errors, portable paths, generic receipt parsing, and packaged schema lookup/validation. | `ContractError`, `require_portable_relative_path`, `Receipt`, `SchemaRegistry` |
| `src/skills_sdk/models/` | Frozen Pydantic contract families for identity, inventory, intake, evaluation, risk, security, validation, manifests, and receipts. | `PackageCandidateIdentity`, `SkillPackageValidation`, `PackageManifest`, `PackageReceipt` |
| `src/skills_sdk/validation/` | Read-only skill and portable-plugin capture, closed-frontmatter parsing, safe no-follow traversal, deterministic file evidence, and typed findings. Plugin validation composes captured child bytes without changing standalone contracts. | `SkillIR`, `read_frontmatter`, `validate_skill_package`, `validate_plugin_package` |
| `src/skills_sdk/intake/` | Read-only standalone intake plus explicit create-only normalization into a separate plugin destination. Both preserve source and bind caller-supplied ownership, rights and admission evidence; neither performs Foundry admission or runtime installation. | `intake_skill_package` in `normalization.py`; `normalize_standalone_skill_package` in `plugin_normalization.py` |
| `src/skills_sdk/packaging/` | Standalone build and receipt-only hardening, plus whole-plugin build and hardening that recaptures source to verify freshness, plus in-memory ZIP emission from a passing hardening receipt. | `build_skill_package` in `manifest.py`, `harden_skill_package` in `hardening.py`; `build_plugin_package` and `harden_plugin_package` in `plugin.py`; `emit_plugin_archive` in `plugin_archive.py` |
| `src/skills_sdk/evaluation/` | Definition/scorer checks, selected-case execution, observed calibration and bounded matched whole-plugin local/cloud evaluation with feedback/rerun over injected adapters; no provider discovery, credentials, or live-model authority. | `evaluate_scenario_set`, `assess_scenario_quality`, `execute_selected_case`, `execute_scorer_calibration`, `execute_matched_lane`, `prepare_matched_cloud_handoff` |
| `src/skills_sdk/evaluation/quality.py` | Read-only, candidate-bound assessment of package-local scenario definitions; no scenario or provider execution. | `assess_scenario_quality` |
| `src/skills_sdk/lifecycle/` | Pure planning of candidate-bound intended runtime-lock transitions; no installation, host inspection, rollback execution, or runtime mutation. | `plan_runtime_install` in `planning.py` |
| `src/skills_sdk/distribution/` | Deterministic, local preparation of a private-registry receipt over immutable package and hardening receipts; no credentials, network access, upload, or publication. | `prepare_private_registry_candidate` in `private_registry.py` |
| `src/skills_sdk/models/safety.py` | Candidate-bound package-safety evidence states, typed findings/blockers, and digest-bound evidence references; no scanner, rights, admission, or runtime behavior. | `PackageSafetyEvidenceReceipt` |
| `src/skills_sdk/models/provider_execution.py` | Secret-free request metadata and adapter-supplied observations of external provider outcomes; no provider client, credentials, network action, billing, or generic receipt dispatch. | `ProviderExecutionRequest`, `ProviderExecutionResult` |
| `src/skills_sdk/providers/call.py` and `codex_profiles` | Bounded offline complete and pull-stream orchestration; explicit profile capture/compilation delivers bound settings to caller-supplied drivers. No home discovery, credential resolution, network transport, retries, or provider authorization. | `execute_provider_call`, `TextProviderAdapter`, `describe_codex_profile`, `compile_codex_profile`; [profile contract](docs/api.md#explicit-codex-profiles) |
| `src/skills_sdk/providers/codex_judge.py` | Optional POSIX CLI judge delivery candidate; explicit host authority, version/settings binding, bounded process/output handling and selected-case evidence. Inherited host configuration/authentication and retrospective tool rejection do not establish complete isolation or backend truth. | `CodexJudgeAdapter`, `CodexJudgeSettings`; [API limits](docs/api.md) |
| `src/skills_sdk/models/runtime_evidence.py` | Candidate-bound adapter observations for installation, rollback, discovery, activation, and runtime outcome; no host path resolution, filesystem mutation, activation, or runtime invocation. | `InstallationResult`, `RuntimeOutcomeReceipt` |
| `src/skills_sdk/cli/` | Argument parsing, route discovery, JSON/human rendering, and stable exit behavior at the process boundary. | `build_parser`, `main`, `_print_result` |
| `src/skills_sdk/host/` | Read-only managed inspection and the operator-configured admission workflow, including offline scanning. Entrypoint repair and invocation preparation retain their separate, explicit write controls. No package installation or release. | `check_entrypoint`, `repair_entrypoint`, `prepare_invocation`, `invocation_findings`, `managed_report.inspect`, `admit_managed_plugin` |
| `src/skills_sdk/schemas/` | Committed JSON Schema resources: generator-managed contracts plus hand-maintained `receipt-base.v1`, `blocker.v1`, and `package-identity.v1` resources, each covered by its applicable schema checks. | `scripts/generate_schemas.py`, `SchemaRegistry.load` |
| `tests/` | Contract, fixture, CLI, import-boundary, and validation-architecture proof. | `test_skill_package_validation.py`, `test_skill_validation_architecture.py`, `test_public_repository_boundary.py` |
| `docs/` | Reader-facing API, CLI, compatibility, and first-run detail. | `docs/agent-entrypoint.md`, `docs/api.md`, `docs/cli.md`, `docs/compatibility.md` |
| `scripts/` | Repository-owned schema generation and aggregate validation commands. | `generate_schemas.py`, `validate-repository.sh` |
| `examples/` | Small dependency-light examples of portable contract use. | `examples/inventory_contract.py` |

## Dependency direction and boundaries

- `core` contains host-independent primitives. It may be shared by models and
  services, but it must not import a provider or host adapter.
- `models` express portable data and cross-field invariants. They may use
  shared core primitives such as portable-path validation; they do not perform
  filesystem, provider, runtime, or publication work.
- `validation` depends on core and models. It does not depend on the packaging
  service, which keeps the read-only inspection path independently loadable.
  These lower layers import the owner of each symbol directly. The public
  `skills_sdk` facade brings higher-level services into the import graph and
  remains available to external callers. The repository guard checks direct
  and relative static imports. The import-order tests exercise actual loading.
- The package build boundary is `build_skill_package` in
  [the build service](src/skills_sdk/packaging/manifest.py) and the `skills-sdk build`
  route. The validator owns filesystem inspection and findings. The builder
  uses the captured records to bind a manifest and receipt to the candidate.
  Callers provide the package root and source revision. They receive a receipt
  or a typed blocker without following capture order or rescanning the package.
  A name mismatch returns a blocked receipt and exit status 2 through the CLI.
  The [CLI tests](tests/test_skill_package_cli.py) exercise both paths.
- `packaging` composes validation and packaging models. Standalone hardening
  consumes the build receipt without rescanning source state. Whole-plugin
  hardening recaptures source before and after optional presentation checks to
  verify freshness and stability. Its public wrapper loads service implementations
  lazily so validation and packaging imports remain acyclic.
- `distribution` composes validated v2 package, hardening, and registry
  identity contracts into a local preparation receipt. It does not contain a
  registry client, credential boundary, filesystem writer, or publication
  operation.
- `lifecycle` composes package and registry receipts with an existing logical
  runtime lock to produce a deterministic intended transition. It does not
  inspect a host, resolve installation paths, apply files, or execute rollback.
- `cli` is the outermost process adapter. During `main()` dispatch, the
  `intake`, `validate`, and `build` routes import their intake, validation, and
  packaging services lazily, while `eval scenario-quality` lazily imports
  `assess_scenario_quality` from `evaluation/quality.py`. The routes print
  versioned results and map blocked results, normalized non-admit intake
  decisions, and blocked scenario assessments to the documented exit status.
- `schemas` are contract resources, not an independent source of domain
  meaning. The generator and the Pydantic models are changed together when a
  public contract changes.
- Host maintenance depends on read-only validation helpers, never the reverse.
  It accepts local paths outside portable receipt contracts and does not
  implement the package-installation or runtime-lock planning protocols.
- The CLI service-invocation paths include
  `CLI -> intake/validation/packaging -> models/core` and
  `CLI -> evaluation/quality/selected_case -> validation/models/core`:
  `intake`, `validate`, `build`, `eval scenario-quality`, and
  `eval selected-case`, and the two `verify` PR-sweep checks invoke those services. `compare-copy`
  also composes validation, while `maintain-entrypoint` invokes the explicit
  host adapter. The remaining reserved routes stay parse-only. This is not
  the package import graph. Importing `skills_sdk.cli.main` first initializes
  `skills_sdk/__init__.py`, whose public convenience exports eagerly import
  evaluation, distribution, lifecycle, and their model dependencies. Those
  Python API services otherwise follow
  `evaluation/distribution/lifecycle -> models/core`; the reserved CLI routes
  do not call them. Provider transports, host-runtime and registry operations
  remain outside the portable core; supported adapters and orchestration belong
  to SDK integration layers when implemented.

## Architectural invariants

These are the absences and relationships that are easy to miss when reading a
single module:

- **Package validation and build are read-only.** `validate_skill_package` and
  `build_skill_package` do not execute package code, write receipts into the
  package, create archives, install anything, or publish anything. Successful
  and blocked results carry `mutation_performed: false`.
- **Resolved downstream local artifacts are candidate-bound.** Once candidate
  identity is resolved, manifests and successful receipts carry the tuple of
  `package_id`, `source_revision`, and `content_sha256` that identifies the
  captured source state. A blocked receipt may have `candidate: null` when an
  identity cannot be resolved, such as for an invalid source revision; callers
  must not invent one. A package digest describes the manifest artifact and
  does not replace candidate identity.
- **The filesystem boundary is conservative.** Validation uses descriptor-
  relative, no-follow traversal; rejects symlinks, unsafe directories,
  screened credential filenames, unreadable or unstable content, and
  non-portable paths; the filename and directory policies are fixed denylists,
  and the filename policy does not scan arbitrary file contents for secrets.
  Observed source changes are typed blockers, but the before/after stat check is
  best-effort rather than a transactional snapshot. It records a deterministic
  sorted file manifest.
- **Failures are explicit at each public entry point.** `SchemaRegistry.validate`
  translates unknown schemas and schema/model failures into `ContractError`,
  while direct Pydantic model construction may raise `pydantic.ValidationError`.
  Package `validate` and `build` paths return versioned results; blocked results
  carry typed findings or blockers. There is no waiver or silent success path
  for a failed contract.
- **Shape and meaning are separate checks.** Packaged Draft 2020-12 resources
  establish structural shape, but `SchemaRegistry` loads only its registered
  schema names. It applies additional Pydantic semantic checks only for
  registered families; other packaged resources are loaded directly with a
  Draft 2020-12 validator, as described in the [API guide](docs/api.md).
- **Core ownership stays portable.** The core contains no implicit import
  of Agent-Skills, Tessl, Codex, a provider account, a host runtime, or a
  machine-specific filesystem layout. SDK-owned integrations must collect
  candidate-bound evidence from external adapters.
- **Evidence lanes do not collapse.** A local validation or receipt proves
  only its local lane. It does not prove hosted checks, provider acceptance,
  runtime installation, registry publication, or installed behavior.
- **Runtime planning is intended state only.** `RuntimeLock` and `InstallPlan`
  bind package, registry, target, file, and digest identities while retaining
  `mutation_performed: false`. A future SDK-owned host integration owns apply and rollback
  journals, race handling, installation results, discovery, activation, and
  runtime-outcome evidence.

## brAInwav product family

The owner-approved product structure has two separate repositories, not a
combined runtime or a new SDK dependency:

| Repository | Responsibilities |
| --- | --- |
| `skills-sdk` | Portable library, CLI and contracts; validation and evaluation; package preparation; registry and host adapters. |
| `skills-registry` (future) | Website/API and search; publisher accounts; package/version catalogue; artifact storage and access; job scheduling and operations. Keep UI, API, administration and workers in this one registry repository initially. |

Registry workers use an installed, pinned SDK package version for validation,
evaluation and preparation through public APIs and versioned schemas. Production
must not use neighbouring checkouts, editable installations, private SDK imports
or duplicated validation rules. Record the package version with job evidence.
The service owns worker scheduling and isolation; the SDK owns the reusable
operation and its contracts. Shared repository custody does not grant untrusted
evaluation workers the website's publishing credentials. Separate processes and
permissions need not become separate repositories.

SDK registry adapters may call supported APIs but must not import registry server
code. Offline validation, preparation and applicable local evaluation require no
registry account, database or running website. Neither project depends on
Agent-Skills or Foundry at runtime. Prove both sides: isolated SDK operation and
registry consumer tests against the installed SDK package actually deployed.
Separate repositories alone do not prove independence or security.

The SDK determines what candidate-bound evidence establishes; registry policy
decides publication, storage, presentation and distribution. The target SDK icon
gate validates approved artwork and binds packaged bytes; the registry displays
that exact version's artwork and attributed evidence, never silently replaces
released assets. Coordinate a boundary change through an SDK release or explicit
candidate package and a tested registry dependency update, not shared source.
Reconsider repository consolidation only if repeated cross-repository
coordination becomes a demonstrated problem and Jamie approves that change.

This is a responsibility boundary, not permission to create `skills-registry`
now. The [registry start gate](docs/workflow.md#registry-transition) still
requires completed SDK acceptance and verified private Tessl publication first.

## Product ownership and migration

Use [the canonical workflow](docs/workflow.md) for the owner-approved gate
sequence and correction loops. The [migration map](docs/migration-map.md)
records source capability disposition; the [task record](docs/projects/sdk-workflow/tasks.md)
tracks bounded implementation and acceptance proof.

Skills SDK owns the agent-facing `SKILL.md`, references, evaluation workflow,
and executable tooling to create, update, check, and admit external skills and
plugins, then orchestrate installation of selected checked versions through
supported registry and host adapters, initially Tessl and Codex. This is target ownership, not a claim that
all routes currently execute. Skills Foundry holds candidates awaiting SDK
processing, including blocked candidates; its custody does not grant approval,
distribution, or installation and need not be permanent after processing.
Agent-Skills is only a migration source; new SDK lifecycle behavior must not
be added there.

The [managed release format](docs/workflow.md#managed-release-format) selects
Agent Plugins as the release unit even for one skill, with root `plugin.json`
canonical and client-specific settings behind extension/adapter boundaries.
Whole-plugin identity precedes release-bound quality, security and evaluation
evidence. Standalone skills remain intake and validation inputs, not a second
managed release format. Accepted plugin inspection and bounded matched
evaluation do not replace the remaining normalisation, presentation and release
preparation work or change the standalone skill-level contracts below.

The [mandatory icon policy](docs/workflow.md#icons-and-presentation) belongs to
SDK release readiness. Bind approved artwork, its rights evidence and referenced
presentation assets to the whole-plugin candidate. Portable capture belongs to
the reusable core; destination image rules and observed display belong to the
selected adapters. Asset generation, normalisation and repair are explicit
preparation operations; validation and build remain read-only. Generic asset
hashing is not image validation, approval or host-display proof.

The target managed path is optional candidate holding/intake, whole-plugin
SDK checking, a verified registry version and selected host installation.
Tessl `jscraik` is the initial private distribution backend, not a permanent
SDK dependency. Do not start or create the separate registry, even a catalogue
or prototype, before completing the SDK workflow and verifying correct private
Tessl publication. A separately operated registry becomes primary only after
publication, readback, download and installation proof; see the
[registry transition](docs/workflow.md#registry-transition). The SDK remains
usable and testable while either registry service is unavailable. Registry
services own storage, search, access control, presentation and distribution;
they consume SDK validation/evaluation rather than duplicate it. Tessl-specific
manifests are import/export adapter outputs over one canonical content source.
Only Jamie decides public release. Verify origin before exempting OpenAI-provided plugins
or OpenAI system skills; keep their provider-managed loading paths intact.
None of these registry, installation, or exemption outcomes is proved by the
current local SDK contracts.

Moving a stage means moving its executable behavior, versioned contracts,
tests, fixtures, schemas, documentation, and evidence production together. A
wrapper that imports or shells into Agent-Skills is not a completed migration.
The repository may preserve historical provenance, but normal development,
validation, release, and consumer paths must work without an Agent-Skills
checkout.

Agent-Skills can be retired after all of these conditions are true:

1. SDK-owned lifecycle stages run independently through documented public
   entrypoints and return candidate-bound results or typed blockers.
2. Model/provider execution remains behind explicit adapters while evaluation
   and judging contracts, observations, receipts, and handoff evidence remain
   portable SDK surfaces.
3. Foundry candidate holding and intake consume SDK contracts without owning
   or duplicating lifecycle logic or treating held status as SDK clearance.
4. Repository-wide searches and clean-room tests show no active Agent-Skills
   imports, subprocess calls, filesystem assumptions, or required fixtures.
5. Every former Agent-Skills command and document has a verified SDK/Foundry
   replacement or an explicit retirement decision.

Use the public SDK entrypoints named in `docs/cli.md` and `docs/api.md`, then run
`bash scripts/validate-repository.sh` as the canonical repository gate. Record
each retirement condition as `pass` only when its required evidence exists and
the relevant command exits zero, `fail` when an assertion or contract check
exits non-zero, and `blocked` when the exact route cannot run; a blocked record
must name the blocker and nearest meaningful fallback. A partial or fallback
result never counts as a retirement pass.

Retain candidate-bound receipts and results as external evidence references,
not generated repository artifacts. Retain repository proof in the pull request
and hosted check run for the exact commit:

| Retirement condition | Required retained evidence |
| --- | --- |
| Independent SDK lifecycle entrypoints | Exact CLI/API commands, typed result or blocker families, focused tests, and the passing canonical repository-gate run. |
| Portable evaluation and judging | Candidate and scenario identities, provider request/result references, observations, evaluation receipt, and handoff evidence with matching digests. |
| Foundry separation | Candidate holding/intake consumer proof against released SDK contracts, including blocked-candidate preservation and no implied clearance, plus dependency inspection showing no duplicated lifecycle implementation. |
| No active Agent-Skills dependency | Clean-room SDK and Foundry runs plus repository-search output covering imports, subprocess calls, filesystem paths, and fixtures. |
| Replacement or retirement coverage | A reviewed inventory mapping every former command and document to its SDK/Foundry entrypoint and proof, or to an explicit retirement decision. |

## Cross-cutting concerns

### Vocabulary and reader routing

Use [GLOSSARY.md](GLOSSARY.md) for terms that change the action, especially
“build”, “validate”, “verify”, “install”, “publish”, “candidate”, and “receipt”.
The active agent rules live in [AGENTS.md](AGENTS.md); implementation style and
contribution workflow remain in `CODESTYLE.md` and `CONTRIBUTING.md`.

### Schema generation and compatibility

`scripts/generate_schemas.py` derives the generator-managed committed resources
from the public models and applies the JSON-Schema-expressible constraints. It
does not regenerate the hand-maintained `receipt-base.v1.schema.json`,
`blocker.v1.schema.json`, or `package-identity.v1.schema.json` resources. Run
its `--check` mode for the generated subset. The canonical focused route for
the hand-maintained subset is:

```bash
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen pytest tests/test_core_contracts.py tests/test_package_lifecycle.py tests/test_package_receipts.py
```

That route loads all three resources through `SchemaRegistry.load`, which
performs the Draft 2020-12 schema check, and exercises their candidate
identity, generic receipt, and typed-blocker contracts. The aggregate
`bash scripts/validate-repository.sh` command includes these modules through
its full pytest run, but does not execute a separate hand-maintained-schema
command. Record `pass` only when the focused command exits `0` with all tests
passing, `fail` when it exits non-zero with a schema or contract assertion, or
`blocked` when it cannot run or complete; a blocked result must include the
concrete reason and nearest meaningful fallback. All of these resources are
part of the compatibility surface; pair public changes with schema, behavior,
and compatibility tests.

### Errors, statuses, and evidence

The public result contracts distinguish `pass`, `built`, and `blocked` states;
the generic receipt API normalizes those into proof-lane status while retaining
the artifact status. Portable evidence references point inside the captured
package rather than exposing machine paths. See `docs/api.md` for the wire
shapes and model-level rules.

### Testing

Tests concentrate on the boundaries that carry the most meaning: Pydantic and
JSON Schema contracts, safe package traversal and frontmatter, candidate and
receipt binding, CLI output and exit codes, import isolation, and public-doc
surfaces. The repository wrapper is the aggregate local proof for those lanes.

### Optional provider adapters

The local optional [Apple FM advisory](docs/fm-advisory.md) lives in
`providers/fm_advisory.py`, with separate portable diagnostic models and an
explicit `advise-fm` CLI. It reuses the existing owned-process supervisor
without adding FM to validation or acceptance. It consumes caller-supplied
snapshots and identities; it does not discover host package paths or establish
source authenticity, calibrated judging or release clearance.

The optional `providers/codex_judge.py` delivery candidate invokes an explicitly
authorised, caller-selected Codex CLI through the selected-case judge seam.
Its controlled process proof does not establish live model acceptance. It sits
outside the portable core and inherits host configuration and authentication;
see the [API limits](docs/api.md).
Private provider-owned supervisor and channel modules preserve process-group
ownership through teardown. Only the live isolated supervisor signals its own
group; the parent uses bounded status and control pipes instead of cached
numeric group identifiers. This does not supervise synchronous SDK filesystem
work or establish hardened host containment.

## Common change paths

1. **A new or changed contract:** edit the owning model in `models/`, regenerate
   and inspect its schema, add or update focused fixtures/tests, then update
   `docs/api.md` or `docs/compatibility.md` if the public meaning changed.
2. **A validator rule:** keep parsing in `validation/skill_ir.py`, filesystem
   policy and findings in `validation/skill_package.py`, and add a regression
   fixture or architecture test for the boundary you changed.
3. **A receipt or manifest rule:** preserve validation-first composition in
   `packaging/manifest.py`, enforce cross-field rules in the packaging models,
   and test both built and blocked receipts.
4. **A CLI route:** change `cli/main.py` and its help/output tests together;
   keep reserved routes parse-only until their owning service exists.
5. **A terminology or instruction change:** update the canonical glossary and
   the nearest pointer in `AGENTS.md`, then check the reader-facing links in
   [README.md](README.md) and this architecture map.

### Entry points by task

- New to the repository: read [README.md](README.md), then follow
  `docs/agent-entrypoint.md` for the smallest first-run route.
- Changing a public contract or schema: start in `src/skills_sdk/models/`,
  inspect the matching resource under `src/skills_sdk/schemas/`, and read
  `docs/api.md` and `docs/compatibility.md`.
- Changing package validation: start with `SkillIR` in
  `src/skills_sdk/validation/skill_ir.py`, then follow
  `validate_skill_package` in `src/skills_sdk/validation/skill_package.py`.
- Changing the receipt path: follow `build_skill_package` through
  `src/skills_sdk/packaging/manifest.py` and the receipt models under
  `src/skills_sdk/models/packaging.py`.
- Changing private-registry preparation: follow
  `prepare_private_registry_candidate` in
  `src/skills_sdk/distribution/private_registry.py` and the versioned models
  under `src/skills_sdk/models/registry.py`.
- Changing package-safety evidence: start with
  `PackageSafetyEvidenceReceipt` in `src/skills_sdk/models/safety.py`; it
  validates adapter-supplied evidence and does not run a scanner or review.
- Changing provider execution envelopes: start with
  `ProviderExecutionRequest` and `ProviderExecutionResult` in
  `src/skills_sdk/models/provider_execution.py`; injected transport adapters
  supply credentials and provider-result truth, while supported integration
  remains an SDK orchestration responsibility.
- Changing offline provider-call orchestration: start with
  `execute_provider_call` in `src/skills_sdk/providers/call.py`, then follow its
  additive contracts in `src/skills_sdk/models/provider_call.py`. Injected
  adapters own transport and external truth; the SDK owns only bounded local
  orchestration and public evidence.
- Changing runtime-lock planning: follow `plan_runtime_install` in
  `src/skills_sdk/lifecycle/planning.py` and the versioned models in
  `src/skills_sdk/models/lifecycle.py`; a future SDK-owned host integration
  must coordinate apply, rollback, discovery, activation, and runtime-outcome
  evidence through an explicit Codex adapter.
- Changing command behavior: start at `main` and `build_parser` in
  `src/skills_sdk/cli/main.py`, then read `docs/cli.md`.
- Changing vocabulary or agent routing: read [GLOSSARY.md](GLOSSARY.md)
  and [AGENTS.md](AGENTS.md) before editing prose or instructions.

## Validation route

Use the [pinned development setup](CODESTYLE.md#verification-for-maintainers-and-agents)
before a commit or pull request. Select checks for the changed caller and contract
boundaries. Full local validation is optional when permitted; the appropriate
current hosted aggregate, independent review and readiness are required before
merge. A denied local wrapper is a blocked lane, not a reason to bypass a guard
or require manual execution. Follow the
[validation order](docs/standards.md#validation-order-and-evidence).

The full `bash scripts/validate-repository.sh` contract checks generated-schema
drift, Ruff, the full pytest suite, source
and wheel builds, and `git diff --check`. For an executable change, also run
the exact CLI or Python path touched and record whether the result was `pass`,
`fail`, or `blocked`; local evidence does not substitute for hosted, provider,
runtime, or publication evidence.

Historical results for the capability-map update are retained in the
[instruction audit record](docs/workflow-remediation.md#retained-historical-architecture-evidence).
They describe that earlier candidate and do not establish current readiness.

## Further reading

- [README.md](README.md) — reader-facing overview and first local commands.
- [AGENTS.md](AGENTS.md) — active task routing, boundaries, and validation rules.
- [GLOSSARY.md](GLOSSARY.md) — canonical project vocabulary.
- `docs/agent-entrypoint.md` — minimal cold-agent route.
- `docs/api.md` — contract families and schema validation.
- `docs/cli.md` — command behavior and exit codes.
- `docs/compatibility.md` — versioning and evidence separation.
