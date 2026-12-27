# Code style

Skills SDK is a Python 3.12 library and command-line interface for Agent Skills
packages. Its public APIs, CLI routes and versioned receipts are maintained
together.

## Python and public contracts

- Target Python 3.12 and annotate every public function, method, and parameter.
- Validate untrusted data at ingress with explicit Pydantic or boundary models.
  Internal deterministic logic consumes normalized values and emits typed
  errors or blockers rather than ambiguous booleans.
- Use `pathlib.Path` at filesystem boundaries. Portable contracts contain only
  logical relative paths, never home directories, checkout paths, credentials,
  environment dumps, or host identities.
- Give each callable one responsibility. Keep functions, methods and lambdas
  to 15 physical lines from declaration through the end of the body. Count
  blank lines and comments in that span. Exclude preceding decorators.
  Public functions and methods can have at most five parameters.
- Limit nested statement blocks to three levels. An `elif` stays at the
  level of its `if`. Keep the SDK's Python AST decision count at five or
  less per callable. The checker starts at one and counts branches,
  additional Boolean operands, comprehension iterations and filters,
  exception handlers, and refutable match cases and guards. Nested callables
  have their own budgets. Ruff owns formatting and linting.
- Keep handwritten Python files to 500 physical lines, including blank lines
  and comments. A cohesive shorter module can stand on its own.
- Avoid mutable global state, broad exception handlers, hidden I/O, and
  nondeterministic identity generation in core code.

## Architecture and compatibility

- Preserve dependency direction: models and core contracts remain independent
  of validation, packaging, evaluation, providers, host adapters, and CLI code.
  Services may depend on core contracts. The CLI composes services.
  Inside `core`, `models` and `validation`, import the module that owns the
  symbol. Root `skills_sdk` imports and root-level re-exports are reserved for
  callers outside those layers. See the
  [package build and validation boundary](ARCHITECTURE.md#dependency-direction-and-boundaries).
- Keep schema versions explicit. Additive families must preserve the
  meaning of existing models and generated schemas. The
  [schema registry](src/skills_sdk/core/schema_registry.py) validates Draft
  2020-12 with format checks and rejects unknown receipt families. The
  repository quality wrapper verifies the generated schema resources.
- Keep validation, provider execution, registry mutation, runtime installation,
  and publication as separate evidence lanes.
- Trace the normal CLI or API caller before changing a boundary. Check
  re-exports, configuration, serialized fields, and generated schemas for
  consumers that import searches miss. Preserve defaults, error behavior, and
  ordering unless the change explicitly revises the contract.
- Keep policy with its owning service and compose operations at the entrypoint.
  Extract a shared mechanism when it removes repeated caller work or protects
  a named invariant. For a migration, identify the old and new entrypoints,
  affected callers, compatibility checks, and conditions for retiring the old
  form.

## Failure and diagnostics

- Handle or propagate specific exceptions. An all-pass handler fails the
  repository guard. Return the declared blocker at the owning service
  boundary. For example,
  the package builder carries the validator's finding into a blocked
  receipt. The CLI renders that receipt once and exits with status 2.
- Keep machine-readable CLI output on stdout. The
  [maintainer validation caller](scripts/capture_package_validation.py)
  writes a single redacted failure record to the caller's chosen file.
  Follow the [diagnostic retention contract](docs/standards.md#package-validation-diagnostics).
  SDK validation leaves the package directory untouched, including on failure.

## Verification for maintainers and agents

From the checkout root, install the pinned tools and create the Python
environment with image support. Locked sync rejects stale project metadata.
Subsequent frozen runs use the existing lockfile without checking freshness.

```bash
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise install python uv ruff vale pipx:prek gitleaks
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv sync --locked --extra images
```

### Choose the check

Start with the affected caller. For the shared Python baseline, run quality
then baseline in a full checkout. The full aggregate includes both phases.

| Task | Command | What a pass establishes |
| --- | --- | --- |
| Check code and prose | `bash scripts/validate-codestyle.sh` | Formatting, lint, mypy, repository rules, links and Vale passed. |
| Check repository quality | `bash scripts/validate-repository.sh quality` | Locked sync, CPython 3.12.16, revision, hooks, schemas, codestyle, both redacted scans and diagnostic tests passed. |
| Check the Python baseline | `bash scripts/validate-repository.sh baseline` | Interpreter, ty, test collection, shape and supply-chain tests and dependency audit passed. |
| Run behavioural tests | `bash scripts/validate-repository.sh tests` | The local suite or selected CI shard passed. |
| Check the full checkout | `bash scripts/validate-repository.sh` | All local phases passed, including builds, installed-package checks and diff hygiene. |

If a phase fails, use the first failing step in its log to select the focused
check. After the repair, rerun the affected phase and retain both results.
If the command cannot run, record the blocker and the nearest available check.

### Record the evidence

- Use [the CLI reference](docs/cli.md) and [the API reference](docs/api.md) to
  find the maintained entrypoint. Verify the normal caller path, one relevant
  rejection, and any state change the operation promises. Derive expected
  results from the contract or a fixture with independently known output.
- Record the candidate revision and relevant local changes, the command,
  interpreter, exit status, and evidence location. Report local, hosted, and
  installed-package results independently. After a failure, check whether the
  operation changed state before retrying and preserve the original result.
- The codestyle step runs `ruff check --no-cache .`,
  `ruff check --no-cache --preview --select RUF055 .`, and
  `ruff format --check --no-cache .` with the locked Ruff executable.
- The quality phase runs `mise exec -- uv run --frozen --extra images mypy`
  over `src`, `scripts` and `tests`. The baseline phase runs ty 1.4.0 against `.venv`, `pytest --collect-only` and
  `pytest -q tests/test_python_shape.py tests/test_ci_supply_chain.py` from
  the locked environment.
- The wrapper runs pip-audit 2.10.1 in an isolated uv tool environment
  against the project's installed site-packages. Allow access to the package
  index and advisory service for this check.
- The same baseline scans every locked PyPI dependency with pinned
  OSV-Scanner. It requires an advisory snapshot updated within 24 hours and
  records the candidate and tested revision, lock digest and complete
  package inventory. CircleCI checks this evidence in `osv-audit` before
  the required `validate` job can pass.

### Review Codestyle bindings and community defaults

The [Codestyle policy](.codestyle-policy.json) maps the selected Python
sources and shared checks to the SDK wrappers. For the binding review,
use Codestyle 0.17.0 with the pinned mise tools in a clean, full checkout.
The [phase controls](scripts/foundation-control.sh) use disposable tool doubles
to check failure propagation and recovery. Only real tools prove their
individual results. Review changed pins, scripts, settings and expected
rejections before updating file hashes and the corresponding binding digest.

For the PyYAML 6.0.5 binding review on 27 December 2026, we used Codestyle
0.17.4 (receipt format 0.17.2) because 0.17.0 was unavailable. It reproduced
both decision digests at `969e052666f9`, `64007c4553eb` and `54eb71397eab`.
At each revision it rejected a stale guide and a changed gate timeout.
This substitution applies only to that binding review. Community checks
and full adoption still require 0.17.0.

Follow the [account review procedure](docs/standards.md#community-verification)
before claiming that the repository meets the shared requirements.
Run `bash scripts/verify-community.sh check` with the reviewed values and
the installed skill directory in `CODESTYLE_SKILL`. Review the command
arrays before using Codestyle's separate `verify --run` command.
The read-only check leaves commands unrun. Follow the
[full adoption procedure](#full-adoption-verification) for the two longer test commands.

## Enforcement

The SDK checker owns the Python complexity limit. Codestyle reports its own
decision metric against the same limit of five. A pass from either checker
cannot replace the other. Review handler signals at the caller that owns
the diagnostic, including any recovery or cleanup path.

- The repository guard enforces the size, nesting, and complexity limits for
  tracked and nonignored untracked Python files throughout the checkout.
  Review each function's responsibility during code review.
- Do not use lint, type, formatter, test, coverage, security, or validation
  suppressions. Repair the cause or return a typed blocker.
- Run `bash scripts/validate-codestyle.sh` for formatter, lint, type, structural,
  documentation-link, configuration, dependency-direction, and suppression
  checks. The same command runs the repository-pinned Vale binary against all
  Markdown, MDX, AsciiDoc, and reStructuredText prose using the SDK-owned
  `SkillsSDK` rules. Use British spelling in prose and the names in the
  [SDK vocabulary](.vale/styles/config/vocabularies/SkillsSDK/accept.txt).
  Preserve literal CLI options, identifiers and examples as code. When
  changing a rule or vocabulary entry, test rejection and repair in
  [the prose tests](tests/test_repository_prose_standards.py).
- MyPy semantically checks the repository-standards implementation and its
  regressions. The repository-wide AST gate separately requires typed public
  interfaces without reinterpreting frozen Pydantic v1/v2 inheritance.
- The repository quality phase runs the staged whitespace and Python hooks,
  redacted working-tree and Git history scans, and the validation
  diagnostic contract tests. See [the hook and scan scope](docs/standards.md#hooks-and-secret-scans).
- Before a commit or pull request, run focused checks for the changed behaviour,
  applicable static/contract checks, and diff hygiene. Use permitted maintained
  entrypoints; record blocked local lanes rather than bypassing guards or
  requiring manual execution. A full local run is optional when permitted.
  Require the appropriate current hosted aggregate, independent review and
  readiness evidence before merge. Opening a PR does not establish acceptance.
  `bash scripts/validate-repository.sh` remains the full validation contract.
  Ordinary prose-only changes may use
  `bash scripts/validate-docs.sh --base <accepted-base> --head <current-head>`
  after its exact-change classifier confirms that scope. Agent instructions,
  validation policy, templates, code, configuration and symlinks require full
  hosted validation. Accepted-main CI always runs the full route. Do not rerun
  an unchanged successful local aggregate solely to create or update a PR.
  The prose route retains documentation-dependent contract tests as well as
  schema, codestyle and diff checks; it does not prove the full behavioural suite.
  Both validation wrappers bind trust to this checkout's plain-version
  `.mise.toml` for the command and invoke `uv` through `mise`; they do not
  mutate global trust state or accept an ambient `uv` release.
  Generated output must be checked, not hand-edited, and caches/build artifacts
  remain ignored.
- Record every validation command with an explicit `pass`, `fail`, or `blocked`
  outcome. A blocked result includes its concrete reason and nearest meaningful
  fallback; it is never reported as a pass.
- Tool versions are exact and destination-owned in `pyproject.toml`,
  `.mise.toml`, and `uv.lock`. Vale is pinned in `.mise.toml`; its local style
  package is source-controlled under `.vale/styles/SkillsSDK/`.
- Third-party GitHub Actions are pinned to audited, immutable lowercase
  40-character commit SHAs. Local actions and digest-bound container actions
  keep their native reference forms.

See [Repository standards](docs/standards.md) for enforcement details and
[Compatibility](docs/compatibility.md) for public versioning rules.

## Full adoption verification

Use a clean checkout and the reviewed Codestyle 0.17.0 candidate that supports
`--allow-long-gates`. Set `CODESTYLE_SKILL` to the directory containing
`scripts/codestyle.py`. Inspect the commands in the [policy](.codestyle-policy.json)
before running them. Use a private directory outside the checkout for each run.

```bash
set -eu
SKILLS_SDK_VALIDATION_DIR="$(mktemp -d)"
export SKILLS_SDK_VALIDATION_DIR
export UV_PROJECT_ENVIRONMENT="$SKILLS_SDK_VALIDATION_DIR/venv"
git ls-tree -rz HEAD > "$SKILLS_SDK_VALIDATION_DIR/tree.raw"
python3 "$CODESTYLE_SKILL/scripts/codestyle.py" verify --run --allow-long-gates --tracked --root . \
  < "$SKILLS_SDK_VALIDATION_DIR/tree.raw" > "$SKILLS_SDK_VALIDATION_DIR/verify.json"
```

The adoption scripts use the locked Python environment. The standalone style
check also sends caches outside the checkout. For a source export without
Git metadata, move the project environment outside the export first.
An export cannot establish tracked acceptance.

Both full test commands have a two-hour limit. The other SDK gates keep
their existing limits of at most 120 seconds. Without explicit consent,
the longer commands block acceptance. Timeouts and failed audits also block it.

The local test phase clears inherited pytest selectors. The fresh collection
ignores `PYTEST_ADDOPTS`. Local and hosted checks reject an empty suite,
missing or repeated cases, failures and all skips, including platform skips.
Compare the receipt inventory with the complete Git tree before claiming a pass.
This SDK policy has no approved exceptions to its 15-line callable limit.
