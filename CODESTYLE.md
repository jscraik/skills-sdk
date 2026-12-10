# Code style

This repository owns its standards. The portable rules below are adapted from
the Agent-Skills engineering contract; Agent-Skills paths, host tooling, and
runtime policy are not dependencies of this SDK.

## Python and public contracts

- Target Python 3.12 and annotate every public function, method, and parameter.
- Validate untrusted data at ingress with explicit Pydantic or boundary models.
  Internal deterministic logic consumes normalized values and emits typed
  errors or blockers rather than ambiguous booleans.
- Use `pathlib.Path` at filesystem boundaries. Portable contracts contain only
  logical relative paths, never home directories, checkout paths, credentials,
  environment dumps, or host identities.
- Give each function or method one responsibility. Use at most 15 physical
  lines, counted from the `def` or `async def` line through the last line of
  the body. Public functions and methods can have at most five parameters.
- Limit control-flow nesting to three levels and cyclomatic complexity to five
  per function or method. An `elif` stays at the level of its `if`.
- Keep Python files between 150 and 500 physical lines, inclusive. Empty or
  docstring-only `__init__.py` files may be shorter. A re-export module may
  also be shorter if it contains only an optional docstring, imports, and a
  final unannotated `__all__` assignment to a nonempty literal list or tuple
  of distinct imported names.
- Avoid mutable global state, broad exception handlers, hidden I/O, and
  nondeterministic identity generation in core code.

## Architecture and compatibility

- Preserve dependency direction: models and core contracts remain independent
  of validation, packaging, evaluation, providers, host adapters, and CLI code.
  Services may depend on core contracts; CLI code composes services.
- Keep schema versions explicit. Additive families must not reinterpret a
  frozen v1 model or generated schema. Unknown receipt families fail closed.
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

## Verification for maintainers and agents

- Use [the CLI reference](docs/cli.md) and [the API reference](docs/api.md) to
  find the maintained entrypoint. Verify the normal caller path, one relevant
  rejection, and any state change the operation promises. Derive expected
  results from the contract or a fixture with independently known output.
- Record the candidate revision and relevant local changes, the command,
  interpreter, exit status, and evidence location. Report local, hosted, and
  installed-package results independently. After a failure, check whether the
  operation changed state before retrying and preserve the original result.
- For the shared Python baseline, use CPython 3.12.16. Use uv's
  `--locked` sync option and select the `images` extra. Run `ruff check --no-cache .`,
  `ruff check --no-cache --preview --select RUF055 .`, and
  `ruff format --check --no-cache .` with the locked Ruff executable.
  See the [Dots Python profile](https://github.com/jscraik/dots/blob/7ff72c9e3f8f5d782301473160fd6c87655083df/codex/instructions/project-baselines.md#2-python-profile).
- Point `ty check --python <project-environment>` at that environment for the
  shared check. Keep the existing MyPy gate until a migration demonstrates
  equivalent coverage. Use `pytest --collect-only` and
  `pytest -q tests/test_python_shape.py tests/test_ci_supply_chain.py` from
  the locked environment.
- Run `pip-audit` against the locked project's installed dependency directory.
  If the audit tool runs from its own environment, pass the project's
  site-packages directory with `pip-audit --path`.

## Enforcement

- The repository guard enforces the size, nesting, and complexity limits for
  tracked and nonignored untracked Python files throughout the checkout.
  Review each function's responsibility during code review.
- Do not use lint, type, formatter, test, coverage, security, or validation
  suppressions. Repair the cause or return a typed blocker.
- Use Python 3.12. Install the repository-pinned Python, `uv`, Ruff, and Vale tools with
  `MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise install python uv ruff vale`, then run
  `MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv sync --frozen`
  before validation to create or refresh the
  exact pinned environment.
- Run `bash scripts/validate-codestyle.sh` for formatter, lint, type, structural,
  documentation-link, configuration, dependency-direction, and suppression
  checks. The same command runs the repository-pinned Vale binary against all
  Markdown, MDX, AsciiDoc, and reStructuredText prose using the SDK-owned
  `SkillsSDK` rules.
- MyPy semantically checks the repository-standards implementation and its
  regressions. The repository-wide AST gate separately requires typed public
  interfaces without reinterpreting frozen Pydantic v1/v2 inheritance.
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
