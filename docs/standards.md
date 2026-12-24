# Repository standards

[CODESTYLE.md](../CODESTYLE.md) defines policy. This guide explains how the
repository checks it. See [CONTRIBUTING.md](../CONTRIBUTING.md#contributor-steps)
for the contributor steps.

## Required checks

| When | Required evidence |
| --- | --- |
| Before committing or opening a PR | Focused proof for the change, applicable schema and compatibility checks, codestyle, and diff hygiene. Record the command outcomes. |
| Before merging a PR | Passing hosted validation for the exact candidate or verified merge result, current CircleCI OSV audit evidence, [both independent reviews](#verify-both-independent-reviews), zero unresolved findings, and an update readiness receipt. |
| After a change lands on `main` | Full CI validation. |

The OSV job verifies the lockfile audit stored by `prepare` against the PR
head and the prepared revision. Missing, incomplete or stale evidence fails
the job and blocks `validate`. PR readiness requires an authenticated
`ci/circleci: osv-audit` success for the current head posted within six
hours. If the prepared evidence expires, rerun the validation workflow from
`prepare` to collect a fresh snapshot. Rerunning only `osv-audit` reuses the
expired receipt. The baseline continues to require the installed-environment
pip-audit run.

The standalone OSV verifier uses only the Python standard library. It runs
through pyenv in the pinned `cimg/python:3.12.12` image so the verification
job can check evidence without installing the mise project environment.

The [scope classifier](#ordinary-prose-validation) permits the shorter route
only for allowlisted ordinary prose. Source, configuration, contributor
instructions and validation policy require the full hosted route. A full
local run is optional. See [validation order and evidence](#validation-order-and-evidence)
for blocked checks and when to rerun.

## Validation entrypoints

Use the [verification guide](../CODESTYLE.md#verification-for-maintainers-and-agents)
for ordinary setup or shared Python baseline verification. The validation
wrappers apply the same checkout-scoped trust binding and invoke `uv` through
`mise`, so an ambient tool release or persistent global trust record cannot
silently change the proof path.

Run `bash scripts/validate-codestyle.sh` while editing. It checks Ruff formatting
and lint, semantic typing for the standards tooling, and the repository-wide
structural standards program, where local execution is permitted.
`bash scripts/validate-repository.sh` is the full contract for schema drift,
codestyle, the full test suite, package builds, installed-package proof and
diff hygiene. A full local run is optional, not required before every commit
or pull request. Required hosted validation and review remain merge gates.

The quality phase checks the lockfile with image support and verifies CPython
3.12.16 inside the project environment. CircleCI provisions that interpreter
through mise. The base container's Python is only for bootstrap. The same
phase runs the Ruff preview rule RUF055 and mypy. The full local wrapper
and CircleCI prepare job also run `bash scripts/validate-repository.sh baseline`
for ty, pytest collection, focused standards and CI tests, and pip-audit.
The local documentation wrapper omits this network-dependent phase.
Collection does not execute the full test suite.

## Package CLI reference cases

Run
`MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen pytest tests/test_package_cli_reference.py`
in a checkout containing the pre-codestyle commit
`acfdca1005cf3f54ec2b18b255e765271bc9ac66`. The tests extract its SDK source
and synthetic skill into a temporary directory. They compare validation and
build results for a missing package, an invalid revision and a valid skill.
Stable output must match byte for byte. For timed build receipts, only the
ordered UTC start and finish values may vary. JSON formatting and object
key order are immaterial. The tests also compare stderr, exit status and
fixture contents. These six cases cover the source CLI only.

## Instruction coverage

The [standards checker](../scripts/check_repository_standards.py) requires
the root guide to link the project documents and shared conduct policy.
It declares [documentation](AGENTS.md), [scripts](../scripts/AGENTS.md)
and [SDK source](../src/skills_sdk/AGENTS.md) as separate scopes. Each
links to the root guide. Other directories, including tests, inherit the
nearest guide. When ownership changes, update the declarations and test
missing guides, incorrect links and repairs in `tests/test_python_shape.py`.
These checks verify repository files. Host discovery needs separate evidence.

## Validation order and evidence

Before committing or opening a PR, run focused caller-visible proof for the
owned change, rejected and boundary cases, applicable schema/compatibility and
static checks, and diff hygiene. Choose checks by risk and the maintained
consumer. Configuration that changes automation, permissions or spending needs
the relevant structural and operational checks; it is not automatically prose.

If a local wrapper is denied or its toolchain is unavailable, record that lane
as blocked. Do not change command spelling, use another executor or request
manual terminal execution to evade the restriction. The normal signed PR route
may obtain required hosted proof without a per-task validation-order exception,
subject to its create receipt and explicit remote/CI authority. An unsatisfied
publication gate still blocks that action; this document does not waive it.

Before merge, require every applicable hosted phase to pass for the current
candidate or verified base/head merge result, current Codex and CodeRabbit reviews,
zero unresolved findings and the normal readiness receipt. The CI scope rules
below still determine full versus ordinary-prose validation. Local proof does
not replace hosted proof, and opening a PR is not stage or product acceptance.

Reuse a successful full run only while its assessed inputs and receiving
contract remain unchanged. Relevant source, dependency, test, policy or base
changes invalidate affected evidence. Do not repeat an unchanged successful
local aggregate merely to publish a PR. Preserve failed and interrupted runs;
focused passes cannot relabel them successful. Required full hosted gates are
not removed to reduce latency, and no numeric speed improvement is assumed.

## Verify both independent reviews

Both Codex and CodeRabbit must pass on the current head before merge.
Together they satisfy the independent review requirement for Skills SDK.
This is an explicit exception to the advisory CodeRabbit baseline.
The Skills SDK maintainer required both reviewers for
[PR #244](https://github.com/jscraik/skills-sdk/pull/244) after
[PR #234](https://github.com/jscraik/skills-sdk/pull/234) merged with
both reviews outstanding. The evaluator checks the bot account and app
IDs for `chatgpt-codex-connector[bot]` and `coderabbitai[bot]` in
[`review_readiness.py`](../scripts/review_readiness.py).
Approval to implement the check leaves activation as a separate decision.

For PRs targeting `main`, run
`python3 -I -B scripts/review_readiness.py --pr NUMBER` with GitHub CLI
authenticated for this repository. Exit 0 means the observed head has both
review signals. A nonzero result blocks the local decision. Continue to
require the [PR receipts](../CONTRIBUTING.md#pull-request-receipts), current
CI and an independent assessment of findings. Recheck after any push.

The [review workflow](../.github/workflows/review-readiness.yml) reads the
protected default branch only. It publishes `review-readiness` on each
open PR head targeting `main`. It uses the same evaluator locally and on
GitHub. PR events, bot comments and base pushes trigger evaluation. A
[signal workflow](../.github/workflows/review-signal.yml) has no token
permissions. Its run name requests a refresh for change requests and
dismissals from any reviewer. The PR branch can affect this signal, so
missing signals carry no readiness meaning. Verify live review state
before merging. Ordinary external comments wait for the next sweep. Maintainer
and provider activity can trigger immediate refreshes. The default
branch publisher reads GitHub again without loading PR code or artifacts.
An hourly sweep covers delayed checks and missed events to limit API use.
Keep GitHub's required conversation resolution enabled. Resolving or
reopening a thread alone may leave the published status stale. Run
`gh workflow run review-readiness.yml --ref main` after a thread change
when authorised, or wait for the scheduled refresh. Verify the current
threads and status before merging. The workflow job
can succeed when it successfully publishes a blocking decision. Require
the **commit status** on the candidate.

GitHub shares commit statuses across PRs with the same head. A new PR
can briefly show another PR's success. PR events publish pending before
evaluation. Scheduled runs leave the previous status visible until the
new decision. Evidence collection has a two-minute API budget. If it
expires, the evaluator attempts to publish an error using a separate
request timeout. If GitHub cannot accept that update, pause merges until
the current result is verified. The evaluator rejects duplicate open
heads targeting `main` before publishing success.

For the first deployment only, verify that the publisher is absent from
protected `main` and that this PR adds it. Require the local evaluator to
pass on the current head. Record both review links, the head and base
SHAs, resolved discussions, passing CI and required receipts before
seeking merge approval. Only the unpublished status is unavailable.
Repeat verification if either revision changes.

For subsequent PRs into `main`, require the published status even before
branch protection enforces it. Check that its description begins with
`PR #NUMBER on BASE:` for this PR and the first 12 characters of its
current base SHA. Run `python3 -I -B scripts/review_readiness.py --pr NUMBER`
again. Stop if the command fails or the status names another PR or base.

* Codex must report a completed code review on this head with both finding
  flags false. A security summary alone cannot satisfy this requirement.
* CodeRabbit must cover this head and complete the associated review check
  successfully. A skipped review or a green check alone is insufficient.
  Read the coverage record from the authenticated CodeRabbit PR summary
  comment. The inline review body need not contain it.
* An unresolved thread, requested changes, ambiguous evidence or a provider
  error blocks clearance. Repair the issue and obtain a fresh review.
  Only a later approval by the same reviewer on this head clears their
  change request. Dismissal does not clear it. Missing dismissal history
  blocks the decision. A bot comment cannot clear a change request. Approval
  leaves the time of the latest finding intact for both freshness checks.
* An empty formal review or explicit clean verdict adds no finding time.
  Both reports and all thread checks are still required. Treat unknown
  provider text as a finding. Edits to findings and earlier thread comments
  count toward the latest finding time. Incomplete history blocks clearance.
  After a finding or thread reply, resolve it
  and request fresh reviews from both providers. Check that CodeRabbit
  started and Codex completed its code review after the latest comment.
  Use the Code Review row for this head. Ignore summary edit times and
  security review times. Preserve Codex's fractional completion time and
  require it to fall after the full second in which GitHub recorded the
  finding. Verify the latest editor of each edited summary
  is the provider bot and the body still matches GitHub's current copy.
  This also applies to a resolved CodeRabbit thread created during its
  own run. Request a full review if the original check predates the thread.
  A summary edit alone cannot prove a fresh run. Verify the review receipt.
* A push changes the candidate. Discard previous review and CI decisions
  and issue fresh receipts. The workflow rechecks the PR and discussions
  before granting success. A base change during the check also blocks it.

### Activate and verify enforcement

This source change alone does not enable a branch rule. A trusted workflow
must be on the default branch before it can process PR events. Verify its
publisher from a live run. A GitHub Actions source identifies the integration,
not an individual workflow. If other workflows can issue the same status,
use a dedicated trusted App before activation.

1. After trusted deployment, pilot on a disposable PR into `main` with
   a separate test rule in evaluation mode. Inspect rule insights for
   expected failures. Evaluation mode cannot demonstrate a merge block.
   If evaluation mode is unavailable, pause the pilot until a protected
   test environment is available. Keep CircleCI and thread resolution.
   Configure the evaluation rule as a required status
   rule for `review-readiness` bound to the verified publisher, with no
   bypass actors. Require an up-to-date candidate for base changes.
2. Use an isolated PR with passing CI. Record the head, rules, status source,
   review evidence and rule insights for each observation.
   Test a change request when the review signal does not arrive. If stale
   success still permits a merge, require a trusted event source or a
   native merge rule that blocks the change request before activation.
   Inspect the simulated results while both reviews are missing, while only
   one has completed and after both pass. An unavailable check must block.
3. Push a new commit. Verify that the old result cannot clear the new head.
   Repeat with an unresolved finding. Resolve it and collect both fresh
   reviews. Never merge the probe into the protected default branch.
4. With separate authorisation, enforce the rule after the pilot. Read back
   the rule and repeat steps 2 and 3 on a disposable PR. Verify in the
   browser and API that GitHub blocks merging until both reviews pass.
   A local test or draft status alone cannot establish enforcement.
5. If the publisher fails, pause merges and repair it. If rollback is
   authorised, remove only the added rule and retain existing protections.
   Record the resulting gap before reopening merges.

## Validation scope and phases

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:08b5ab9063861c30478924f8b3204e704499819758d8b68b7f4ea120c76fb2f7 -->

CircleCI accepts a feature branch as a PR target only for an open GitHub
stack rooted at current `main`. The stack must identify the same repository,
ordered branches, commits and immediate parent as the PR. Merged layers
may appear below the open chain. Each open layer through the candidate must
descend from the preceding commit, starting from current `main`. Refresh the
stack if the trunk or parent moves. A branch name or a link in the PR body
cannot establish membership.

Stack layers targeting a feature branch run full validation. Layers targeting
`main` use the normal scope classifier. The template and validator come from
verified `main`. The changelog check compares the immediate parent with
GitHub's verified test merge. For each open layer, the only test merge parents
are the preceding test merge (or current `main` for the first open layer) and
the layer head. The merge tree must match the layer head. Preparation checks
the stack and trunk again before handing off that merge. This result covers
only that layer. Recheck the new merge result after retargeting. Review and
release gates still apply.

<!-- /coderabbit-ai-generated:v1 -->

The default aggregate runs every phase and stops at the first failure. Each
phase prints its start, exit status and elapsed seconds. The hosted `prepare`,
`tests` and `installed` jobs run quality, build, diff hygiene, test shards and
installed-entrypoint proof. For full scope, the `validate` job succeeds only after
the applicable jobs succeed and complete source-bound shard evidence passes
verification. For docs scope, downstream jobs halt before test-shard and
installed-package execution; this does not establish full-suite proof.
The same wrapper accepts `quality`, `baseline`, `docs-tests`, `tests`, `build`, `installed` or `diff`
for those steps. Running one phase does not establish aggregate completion.

The test phase uses pinned pytest-xdist with four independent worker processes,
retains all collected tests, and prints the 25 slowest cases. Temporary fixture
paths and environment changes remain worker-local. CircleCI pins the existing
`large` Docker resource class, with four vCPUs and 8 GB of memory, so worker count
does not depend on the provider's default resource class. CircleCI prepares the
trusted merge once, runs quality checks and builds the wheel, then distributes
that exact revision and wheel to two test containers and one installed-proof
container. The full baseline saves its pytest collection against that revision.
Each test container independently collects the suite and compares it with the
saved list. CircleCI assigns batches of whole files from a shared queue.
Each batch runs pytest with four workers. Both containers
record the same partition from their respective selections. The join rejects
conflicting plans, missing or repeated cases and results from another revision.
The local shard runner without `--timings` uses alternating sorted test IDs.
Installed proof retains its `large` allocation and runs concurrently.
The required `validate` check waits for both lanes and verifies complete,
successful test receipts against the prepared revision. The full local wrapper
retains sequential phases. Runtime source recapture, calibration,
drift, failure and recovery checks are not cached or removed for speed.

The CircleCI tool bootstrap cache stores only the pinned Linux x64 mise release
archive. Prepare on `main` is the sole configured writer. Each job verifies the
archive checksum before installation, including after a cache hit. If a cache
entry is missing or invalid, the job downloads and verifies the pinned release.
CircleCI cannot replace an existing cache with the same key. Bump the key prefix
if a corrupt shared entry keeps causing downloads.

Matched-lane execution may reuse closed YAML parsing within its own operation.
The cache holds at most 32 entries and 2 MiB of accounted retained data; inputs
over 64 KiB bypass it. Exact current text identifies entries, callers receive
independent values, and malformed input is never cached. Source capture, digest
verification and safety decisions still run. Cache data is cleared on return,
failure or cancellation; child tasks and threads cannot use a parent's cache.

Both test routes write JUnit results under `test-results/`. CircleCI uploads
these results to expose per-test timings and failures in its Tests tab. The XML
includes test file names for timing-based splitting. Test uploads do not enable
paid test selection or automatic retries. The dynamic splitting trial uses
two nodes with four pytest workers each. Each node checks every batch and
combines its results before the existing full collection check. Dynamic
splitting can incur charges beyond the included test allowance.
Missing, failed, stale or inconsistent shard evidence fails validation.
The [shard runner](../scripts/ci_test_shards.py) compares every JUnit case
with the collected selection. A skipped case, an expected failure reported
as skipped, or a missing result fails validation. An idle node can return
an empty report only when its assignment is empty. Both nodes must agree
on the allocation and together cover every collected test.
If the runner lacks a required
platform capability, rerun on a compatible host. Keep the failed result.

### Diagnose an installed-package check

If the installed phase reports `expected exactly one wheel`, check
`dist/skills_sdk-<version>-*.whl` for the current SDK version. If multiple
wheels match, move the stale matches out of `dist/` before rebuilding. The
build phase leaves existing wheels in place. Run
`bash scripts/validate-repository.sh build` if the wheel is missing or you
need a fresh build.

For failures after that wheel check, start with the first failing
`installed-smoke` step. Check that the wheel came from the checkout under test.

On macOS, `native-calibration-check` can report `package_validation_blocked`
when the temporary path goes through a symlink such as `/var`. Resolve the
temporary directory to its physical path and rerun the installed phase from
the SDK checkout root.

```bash
SDK_SMOKE_TMPDIR="$(cd "${TMPDIR:-/tmp}" && pwd -P)" &&
  TMPDIR="$SDK_SMOKE_TMPDIR" bash scripts/validate-repository.sh installed
```

Keep both results in the validation record. If the same step still fails, use
its diagnostic to investigate the selected package and fixture setup. A pass
here covers the installed phase for that wheel.

### Ordinary prose validation

The documentation-only route is
`bash scripts/validate-docs.sh --base <accepted-base> --head <current-head>`.
It runs schema drift, all codestyle/structural/link/prose checks, documentation-dependent
contract tests and diff hygiene
only after an exact-change classifier accepts ordinary prose. The allowlist is
`docs/` prose with Markdown, MDX, AsciiDoc or reStructuredText suffixes, plus
root `README.md`, `ARCHITECTURE.md`, `GLOSSARY.md`, `CHANGELOG.md` and
`SUPPORT.md`. Instructions, validation policy, templates, executable examples,
source, fixtures, configuration and dependencies are outside that exception.
Both `CONTRIBUTING.md` and `docs/standards.md` require full scope, as
does any nested `AGENTS.md`.
Symlink and executable-mode changes, empty comparisons, stale or unknown heads
and non-prose dirty paths cannot select documentation-only proof.
The base must be an ancestor of the locally fetched `origin/main`; refresh that
ref before selecting an accepted baseline. The current accepted ref must also
be an ancestor of the exact head. A historical caller-supplied base cannot hide
accepted changes missing from a stale branch; that case selects full validation.
An unmerged candidate cannot serve
as its own accepted base to hide earlier executable changes. Index and working
tree modes are checked separately. Classifier queries force file-mode detection
even when checkout configuration ignores it, without changing that configuration.
Tracked non-executable files are also checked for group- or other-execute bits
that Git's file-mode tracking does not report.
Optional Git index refreshes are disabled for those read-only queries.
Assume-unchanged, skip-worktree and other
non-ordinary index flags select full validation, even when tracked bytes appear
unchanged. The classifier does not clear these flags or modify the index.
Inherited Git directory, worktree, index and configuration selectors are removed
from classifier subprocesses. If accepted main advanced after a branch was
created, the non-ancestor comparison selects full validation instead of blocking
the otherwise valid PR.

Hosted PR scope comes from the trusted base classifier, never from an unreviewed
candidate classifier. A base without that classifier uses full validation.
CircleCI fetches GitHub's synthetic PR merge result and verifies its two parents
against the live base and head before checkout, so tests, builds and installed
proof include the base changes. Classification alone runs in a
temporary detached worktree at the exact PR head; it does not move or rewrite
the validation checkout. An advanced base requires full merge-tree proof, not
head-only tests. Invalid head identity blocks classification; corrected inputs
recover. The temporary head worktree is removed after successful classification.
The `docs-tests` phase runs `test_public_repository_boundary.py` and
`test_skill_validation_architecture.py`, retaining their repository-document,
portable-boundary and documented-command checks. Keep this bounded set aligned
with tests that read allowed prose. Those tests also run once within the full
suite; the full aggregate does not repeat the separate documentation phase.
All accepted-main push runs remain full. Documentation proof does not establish
full behavioural regression, build or installed-entrypoint proof, and must be reported
as documentation-only rather than as a full aggregate result.

### Community verification

Run `bash scripts/verify-community.sh` from the repository root with GitHub
CLI read access. Set `CODESTYLE_SKILL` to the trusted Codestyle 0.17.0
skill directory containing `scripts/codestyle.py`. This separate account
check needs no local plugin path in the SDK or its CircleCI configuration.

1. Check the reported [shared revision](https://github.com/jscraik/.github/commits/main)
   and the conduct link in the GitHub community profile. Inspect the shared
   templates and policies against the [override register](../AGENTS.md#github-community-defaults).
2. After reviewing the effective defaults, the reviewer supplies
   `CODESTYLE_GITHUB_REVIEW` as `jscraik/skills-sdk@<shared commit>`.
   Rerun the command and retain the proposed `override_sha256` from
   `scaffold.community_check` with the reviewed revision and files.
3. An authorised reviewer must check each dependency, owner and retirement
   condition before supplying `CODESTYLE_GITHUB_OVERRIDES_SHA256`. Rerun
   with both reviewed values. Require a verified community result. Never
   copy a newly observed digest into an approval automatically.

Keep attestations outside the candidate. Refresh the review when shared
defaults, local overrides or root guidance change. Run this gate in a trusted
review context. An ordinary CircleCI quality result cannot attest to GitHub
inheritance or approve the candidate's own overrides.

### Hooks and secret scans

Follow the [local pre-commit checks](../CONTRIBUTING.md#local-pre-commit-checks)
to inspect existing hooks and set up the pinned tools. The
`bash scripts/validate-repository.sh quality` phase invokes the staged
whitespace check, which can see an empty index in CI. The `diff` phase
checks committed changes against `SDK_CI_BASE_SHA` for a pull request.
Quality runs the Python hook on tracked Python files. It runs the same codestyle
script as the pre-commit hook in a separate timed step so it runs only once.

The same phase runs Gitleaks on the working directory and on all commits
reachable from `HEAD`. The history check requires a complete checkout.
CircleCI's prepare job uses a full checkout before calling the wrapper.
Both scans redact findings and return status 23 for a detection. The
[scanner configuration](../.gitleaks.toml) excludes ignored pytest reports
and the exact placeholder JWT used in two registry rejection tests.

### Package validation diagnostics

The maintainer caller wraps `skills-sdk validate` and preserves its stdout
and exit status. Give each invocation a new diagnostic filename in an
existing private directory outside the package. For example:

```sh
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen python scripts/capture_package_validation.py candidate --source-revision "$REVISION" --diagnostic-file evidence/validation.jsonl
```

A blocked validation creates one owner-only record with the operation,
outcome and exit status. The record excludes package paths, raw input, and
the original finding message. Successful validation creates no record.
If the validator cannot start, the caller exits with status 1, emits a fixed
stderr message and attempts to record a failed operation. A persistence
failure preserves the original result. A separate cleanup warning means an
owner-only temporary record may remain, even after successful publication.
The caller removes records from the private directory after review.

### Repository-wide checks

The standards program scans Python source, scripts, tests, and examples for
public annotations, file and function length, control-flow nesting, cyclomatic
complexity, broad exception handling, global declarations,
dependency-direction violations, suppressions, and machine-specific paths. It
also parses repository TOML, JSON, and workflow YAML; checks exact tool pins,
immutable full-commit references for third-party actions and reusable
workflows, required ignored output, and local Markdown link targets; and fails
with typed, path-bound findings. Local actions and digest-bound container
actions retain their native reference forms.

The Python checker enforces the 500-line file cap, callable span and
complexity, statement nesting, and static SDK dependency direction.
The shape suite exercises its command-line exit for accepted and
over-limit files. The dependency suite covers absolute and relative
imports of the root SDK facade as well as direct imports of the owning
module. These checks cover source shape and static edges. Review
cohesion, dynamic imports, and public side effects against
[the architecture guide](../ARCHITECTURE.md#dependency-direction-and-boundaries)
and the applicable SDK behavior tests.

The narrower semantic MyPy lane is intentional: versioned frozen Pydantic
models retain their public v2-subclasses-v1 compatibility, while the structural
gate prevents untyped public interfaces and suppression comments across the
whole repository.

Generated schemas under `src/skills_sdk/schemas/` remain committed projections.
Change their Pydantic source and run the generator; do not edit projections by
hand. Caches, virtual environments, builds, local receipts, and machine state
are not source artifacts.

## Portable inheritance boundary

The adapted rules cover Python 3.12, Pydantic contracts, deterministic core
logic, explicit errors, portable paths, documentation and configuration drift,
signed Conventional Commits, and exact SDK tool pins. They do not import
Agent-Skills scripts, infrastructure, Codex configuration, skill graphs, local
memory, runtime installation, Tessl workflows, or non-Python toolchains.

Vale is pinned by `.mise.toml` and runs from `scripts/validate-codestyle.sh`
against the repository's tracked prose files only.
The destination-owned `SkillsSDK` package rejects absolute, evidence-free
readiness and security claims while allowing truthful negated or scoped claims,
and enforces the project name in reader-facing prose. The rules
lint Markdown, MDX, AsciiDoc, and reStructuredText while leaving code spans and
blocks to their language-specific tools. The current repository is the clean
baseline: there are no exclusions, inline suppressions, imported Foundry or
Agent-Skills rule packages, or active code dependencies on those repositories.
Intentional migration and historical provenance terms remain reader-facing SDK
documentation.

## Dots policy baseline

Skills SDK adopts the [Dots instruction front door at `9d1fc0002133cc7bab3d5287526e15aec71b6b45`](https://github.com/jscraik/dots/blob/9d1fc0002133cc7bab3d5287526e15aec71b6b45/codex/instructions/README.md)
as the shared developer policy reference for all SDK assessment contexts,
including Cloud Setup Companion. SDK repository policy and validation remain
authoritative for the SDK workflow.

This adoption records a policy reference only. It does not install or project
Dots, change SDK dependencies or provider permissions, repin either worker's
installer, or establish that update readiness has been deployed. Before
adopting a new revision, review the guidance changes and refresh the Cloud
assessment for the new baseline.

## Pull-request contract provenance

The initial comparison used Agent-Skills `origin/main` at
`b3478dc42363b0fb0f3551cc271dd845a6c636ff` as historical extraction evidence.
That revision is not an upstream dependency or continuing inheritance source.
The SDK owns the destination contract and its portable controls:

| Source control | SDK disposition | SDK mechanism |
| --- | --- | --- |
| `.github/PULL_REQUEST_TEMPLATE.md` | adapted for this repository | Preserve SDK contract, schema, provider, runtime, distribution, and compatibility boundaries; add exact readiness and guarded-refresh evidence fields. |
| PR-body contract validator and focused tests | portable and required | Validate exact section/field/checklist order, non-empty required values, replayable command outcomes, explicit pending checklist states, and stale-template rejection. |
| Create/update readiness receipts | already equivalent external control | Use the projected receipt gate bound to branch, head, base, scope digest, hosted checks, reviews, and threads; do not duplicate that state machine in SDK core. |
| Guarded PR-body refresh | already equivalent external control | Normally use the projected body-only helper after update readiness. When invalid metadata prevents that receipt, use its bounded `--repair --dry-run` preflight and apply only the verified body through the same helper. Raw broader PR editing is outside the SDK workflow. |
| Hosted template gate | adapted for this repository | CircleCI `prepare` validates the live PR body using the validator and template from the trusted base. |
| Agent-Skills release modes, Linear fields, Node/harness gates, and package commands | not migrated by this PR-control extraction | Move lifecycle behavior that belongs to the canonical workflow into SDK-owned contracts and entrypoints; retire repository-specific policy instead of importing it as a dependency. |

The aggregate repository gate executes the focused validator regressions through
the full pytest suite and statically requires the trusted-base hosted wiring.
Hosted body validation remains separate from local source proof and fails closed
when a body omits, reorders, duplicates, or leaves required template content
unclassified.

### GitBook SOP publication lane

The GitBook publication lane accepts pull requests targeting `gitbook-sync`.
Review SOP changes on `main` first, then carry only the approved changes into
a pull request targeting `gitbook-sync`. The stack validation route applies
to feature-branch targets in an open stack rooted at `main`.

The evaluator and publisher target `main` only. For the carry-over PR,
verify both providers manually against the review criteria above.
Record both review links and the carry-over head SHA with the PR receipts.
Check discussions, change requests, review freshness and CI again before
merge. Stop on missing or ambiguous evidence. A review of the original
PR cannot clear the carry-over commit. Repeat after every push.

On that branch, both the PR head and GitHub's test merge may change only
regular Markdown under `gitbook/skills-sdk-sop-library/` or the validation
controls listed in [the Prepare contract](../scripts/circleci_pr_contract.sh).
If a PR changes any of those controls, the entire listed set must match
accepted `main` on both revisions. A partial copy that leaves any control
out of sync is rejected.

The publication lane always runs full [validation](#validation-scope-and-phases),
not the ordinary-prose shortcut. Green checks do not establish publication:
verify the changed pages on the live GitBook site after sync.

## Evidence boundary

These checks prove repository source consistency for the exact candidate. They
do not prove hosted checks or reviews, provider execution, registry state,
publication, installation, discovery, activation, runtime behavior, or rights.

## Optional external readiness-parser probe

The `readiness-integration` dependency group supports a caller-authorised
synthetic parser probe against an external readiness helper. The default
developer group also includes this dependency so the normal test suite can
exercise its controls. Prepare the explicit group in
the checkout with
`MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv sync --frozen --group readiness-integration`.
Then run the probe without resolving or downloading dependencies:

```sh
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" \
  mise exec -- uv run --frozen --no-sync --offline --no-python-downloads \
  --group readiness-integration python -I scripts/verify_external_readiness.py \
  --probe <authorised-probe> --probe-sha256 <probe-sha256> \
  --helper <authorised-helper> --helper-sha256 <helper-sha256>
```

The caller must independently inspect and authorise both Python inputs, trust
the selected Python environment, and obtain expected digests from its own
trusted source. The command checks parser package versions and imports,
snapshots matching regular-file bytes, then runs
the probe with Python isolated mode, a limited environment and a 30-second
direct-child timeout. Probe output is suppressed; the JSON result records its
exit status and reports missing prerequisites, rejected inputs, failure or
timeout separately. Its result records verified input digests as byte identity,
not trust or environment-file attestation. `probe_attempted` is conservative:
a storage or cleanup error after an attempt can return a blocker after code
may already have run, so inspect before any retry. Exit zero means only that
the supplied probe exited zero.
The caller remains responsible for the probe's actual coverage. Digest matching
does not authenticate its author or prevent the authorised probe from changing
its own behaviour.

This command executes external code and is not a security sandbox. Filesystem
and network access remain subject to the host's effective controls; Python's
isolated mode does not provide containment. The timeout does not guarantee
cleanup of descendants created by a probe. Use only inputs that do not spawn
uncontrolled children. The external readiness policy stays with its owner;
this test cannot establish a hosted review, current-head receipt or merge
readiness, and does not change the default SDK runtime dependencies.
