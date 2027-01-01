---
schema_version: 1
---

# Skills SDK agent guidance

Skills SDK is the public, portable contract library and local tooling surface
for Agent Skills. It currently implements package intake, validation, and build routes
plus versioned security, evaluation, receipt, provider, distribution, and
lifecycle contracts described in the repository documentation. It is the
canonical owner of the agent-facing `SKILL.md`, references, and evaluation
workflow for creating, updating, checking, and admitting external packages,
then installing selected checked versions through supported registry and host
adapters. Those executable routes remain incomplete and must not be assumed
from ownership policy. The SDK does not hold candidate source as Foundry does,
operate the Tessl registry, or claim an installed runtime from local receipts.

## Scope and boundaries

- Keep the reusable core independent of Agent-Skills, Tessl, Codex, and local
  runtime filesystem layouts. SDK-owned integration layers orchestrate supported
  provider, registry, and host adapters without importing them into the core.
- Keep `skills-sdk` and future `skills-registry` in separate repositories within
  the [brAInwav product family](ARCHITECTURE.md#brainwav-product-family).
  Registry workers consume an installed, pinned SDK package through public APIs
  and versioned schemas; website, accounts, catalogue, storage, access control
  and job operations are not SDK responsibilities. Do not import registry
  server code into the SDK or duplicate SDK lifecycle rules in that service.
- For [managed releases](docs/workflow.md#managed-release-format), process
  plugins first and release only plugins, even for one skill. Root `plugin.json`
  is canonical. Skill receipts cannot clear a plugin. Apply the SDK's
  [presentation policy](docs/workflow.md#icons-and-presentation) and
  [release gates](docs/product-acceptance.md#managed-release-gates). Require
  an approved professional icon for every Jamie-owned managed plugin. Respect
  third-party rights and branding. Only explicit preparation may create or
  repair assets.
- Foundry custody grants no approval or distribution rights. Install exact
  SDK-checked versions through verified registry and host routes, initially
  private Tessl. Never install managed copies directly from Foundry or
  Agent-Skills. Preserve provider-managed exemptions only after verifying
  OpenAI plugin or system-skill origin.
- Before registry work, follow the [transition gates](docs/workflow.md#registry-transition).
  Do not start an independent registry, catalogue or prototype until SDK
  workflow completion and verified publication to Jamie's private Tessl
  workspace. Require the further gates before switching primary registry
  and Jamie's specific decision before any public release.
- Keep source, validation, runtime, provider, distribution, and publication
  evidence in separate lanes. Local contract proof does not establish hosted,
  installed, or published behavior.
- Treat `PackageCandidateIdentity` (`package_id`, `source_revision`, and
  `content_sha256`) as the binding identity for downstream manifests and
  receipts. Preserve stable receipt fields and schema versions.
- `validate_skill_package` and `build_skill_package` are read-only. Validation
  returns a `skill-package-validation/v1` result; a successful build returns a
  candidate-bound `package-receipt/v2`. The historical
  `package-receipt/v1` contract remains accepted for compatibility. A blocked build may have
  `candidate: null` when identity cannot be resolved, and neither path writes
  into the package.
- Validate untrusted data at the boundary. Never commit private skill source,
  credentials, opaque secret values, machine-specific paths, generated
  receipts, provider histories, or local runtime state.
- Never waive or suppress a failed contract. Repair the implementation or emit
  a typed blocker. Public contract changes require schema, behavior, and
  compatibility proof.

## Working language and discovery

- Start with [README.md](README.md) for setup and first use. Before changing
  lifecycle decisions or operation ordering, read [ALGORITHM.md](ALGORITHM.md).
- Check [LICENSE](LICENSE) before redistribution and [SECURITY.md](SECURITY.md)
  before reporting a security issue or handling sensitive evidence.
- For collaboration or conduct concerns, follow the
  [shared conduct policy](https://github.com/jscraik/.github/blob/main/CODE_OF_CONDUCT.md).
  Check [.gitignore](.gitignore) when adding generated files or local outputs.

- Keep skill authoring contracts rigid and task-specific content flexible.
  Enforce applicable schemas, safe resource paths, candidate binding and
  evidence gates; do not impose one universal `SKILL.md` body template.
  Names and descriptions still follow their applicable field constraints.
  Use the [authoring contract](docs/workflow.md#skill-authoring-contract)
  to separate deterministic checks, semantic review and behavioural proof.

- Use [`GLOSSARY.md`](GLOSSARY.md) as the canonical project vocabulary.
  Consult it when ambiguous public-contract terms such as “build”, “publish”,
  “install”, “candidate”, or “receipt” affect the requested action or meaning.
- Use [`ARCHITECTURE.md`](ARCHITECTURE.md) for the bird's-eye code map,
  dependency boundaries, and architectural invariants when changing module
  responsibilities, dependencies, or a public workflow. A typo repair or local
  implementation fix does not by itself require an architecture read.
- Follow [`CODESTYLE.md`](CODESTYLE.md) and its verification commands for the
  affected scope. Read [`CONTRIBUTING.md`](CONTRIBUTING.md) before commit or
  pull-request work.
- Before public-contract changes or workflow migration, follow the acceptance
  and review procedure in [`CONTRIBUTING.md`](CONTRIBUTING.md#contract-acceptance-and-review)
  and the source-parity requirements in
  [`docs/compatibility.md`](docs/compatibility.md#workflow-migration-proof).
- Use [`docs/agent-entrypoint.md`](docs/agent-entrypoint.md) for the short
  first-run route, [`docs/cli.md`](docs/cli.md) for command behavior,
  [`docs/api.md`](docs/api.md) for contract families, and
  [`docs/compatibility.md`](docs/compatibility.md) for versioning rules.
- Review Skills SDK SOP changes on `main` first. GitBook imports the SOP
  library from `gitbook-sync`; a merge to `main` is not publication. Carry over
  only the approved SOP changes, stop on conflicting GitBook edits, and verify
  the rendered pages before calling them published. Do not change sync settings
  to get a failed check through.
- Keep this file limited to rules every task needs. Put reader-facing detail
  and examples in the linked documentation surfaces.

## GitHub community defaults

Use the shared conduct policy linked above. Review these exceptions when
the SDK's submission checks or evidence requirements change.

GitHub override: .github/PULL_REQUEST_TEMPLATE.md | Trusted-base checks need a byte-for-byte copy from jscraik/.github | Skills SDK maintainers | Retire this entry when the validator can verify the master directly and repository policy allows inheritance.

GitHub override: CONTRIBUTING.md | Contributors need schema compatibility tests and revision-bound readiness receipts | Skills SDK maintainers | Retire when the shared contributor route directs SDK changes to these checks.

GitHub override: SECURITY.md | Reports must protect package source, provider receipts and runtime state | Skills SDK maintainers | Retire when the shared reporting policy covers these SDK redaction boundaries.

GitHub override: SUPPORT.md | Triage needs a redacted contract reproducer and separate host and provider routes | Skills SDK maintainers | Retire when shared support routes SDK reproductions and host issues separately.

## Development and validation

- Follow the [verification guide](CODESTYLE.md#verification-for-maintainers-and-agents)
  for Python 3.12 development setup and the separate shared baseline.
- Run the narrowest relevant check first. Schema changes require
  `MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen python scripts/generate_schemas.py --check` for the
  generator-managed subset and this canonical focused route for the
  hand-maintained resources:
  `MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen pytest tests/test_core_contracts.py tests/test_package_lifecycle.py tests/test_package_receipts.py`.
  That route checks the `receipt-base.v1`, `blocker.v1`, and
  `package-identity.v1` resources with Draft 2020-12 through
  `SchemaRegistry.load` and exercises their candidate, receipt, and blocker
  contracts. The repository wrapper's full pytest run includes these tests but
  does not run a separate hand-maintained-schema command. Record `pass` only
  for exit `0` with all tests passing, `fail` for a non-zero schema or contract
  assertion, and `blocked` when the command cannot run or complete; include a
  concrete blocker reason and nearest fallback for `blocked`. Public contract
  changes need focused schema, behavior, and compatibility tests.
- Before a commit or pull request, run proportionate focused regression and
  contract checks, applicable codestyle checks, and `git diff --check` through
  permitted maintained entrypoints. Record unavailable local checks as blocked;
  do not bypass an execution guard or require a manual terminal workaround.
  Full local validation is optional when permitted, not a prerequisite to
  publishing a reviewable PR. Before merge, require passing current hosted
  validation for the exact candidate or verified merge result, independent
  review and the normal readiness receipt. Publication is not acceptance.
  `bash scripts/validate-repository.sh` remains the full aggregate: generated
  schemas, Ruff, full pytest, builds, installed-package proof and diff hygiene.
  Ordinary prose-only changes may use
  `bash scripts/validate-docs.sh --base <accepted-base> --head <current-head>`
  after its exact-change classifier accepts that scope. Code, policy,
  configuration, symlinks, executable modes and unidentified revisions cannot
  use that exception. Code, configuration, policy and accepted-main CI remain
  full. Keep each required hosted check; do not repeat a successful unchanged
  local aggregate merely to open a PR. See the validation-order contract in
  `docs/standards.md` for blocked local checks and evidence invalidation.
  For test parallelism, job sequencing, and what each phase proves, see
  [Validation scope and phases](docs/standards.md#validation-scope-and-phases).
- Report exact validation commands as `pass`, `fail`, or `blocked`, including
  the blocker when the exact production or provider path cannot run.
