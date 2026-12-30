# Repository standards

[CODESTYLE.md](../CODESTYLE.md) defines policy. This guide explains how the
repository checks it. See [CONTRIBUTING.md](../CONTRIBUTING.md#contributor-steps)
for the contributor steps.

## Required checks

| When | Required evidence |
| --- | --- |
| Before committing or opening a PR | Focused proof for the change, applicable schema and compatibility checks, codestyle, and diff hygiene. Record the command outcomes. |
| Before merging a PR | Passing hosted validation for the exact candidate or verified merge result, current CircleCI OSV audit evidence, [required reviews](#verify-required-reviews), zero unresolved findings, and an update readiness receipt. |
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
candidate or verified base/head merge result, current Codex code review,
CodeRabbit coverage, Tessl approval, applicable trust-boundary review,
zero unresolved findings and the normal readiness receipt. The CI scope rules
below still determine full versus ordinary-prose validation. Local proof does
not replace hosted proof, and opening a PR is not stage or product acceptance.

Reuse a successful full run only while its assessed inputs and receiving
contract remain unchanged. Relevant source, dependency, test, policy or base
changes invalidate affected evidence. Do not repeat an unchanged successful
local aggregate merely to publish a PR. Preserve failed and interrupted runs;
focused passes cannot relabel them successful. Required full hosted gates are
not removed to reduce latency, and no numeric speed improvement is assumed.

<a id="verify-both-independent-reviews"></a>

## Verify required reviews

Require Codex code review, CodeRabbit coverage and a Tessl
approval for the current head. All three providers must pass before merge.
This is an explicit exception to the advisory CodeRabbit baseline.
The Skills SDK maintainer required Codex and CodeRabbit for
[PR #244](https://github.com/jscraik/skills-sdk/pull/244) after
[PR #234](https://github.com/jscraik/skills-sdk/pull/234) merged with
both reviews outstanding. The evaluator checks the bot account and app
IDs for `chatgpt-codex-connector[bot]` and `coderabbitai[bot]` in
[`review_readiness.py`](../scripts/review_readiness.py).
[`review_providers.py`](../scripts/review_providers.py) checks the Tessl
reviewer (`tessl-reviewer[bot]`) and the app ID `4850038`. The
[review workflow](../.github/workflows/review-readiness.yml) also checks
that app ID on check events.
Cubic is advisory. A quota notice supplies no review credit.

### Accept an independent risk review

Use the changed files from the coverage check, including both paths on
a rename. Runtime code, policy, workflows, dependencies, shared test
helpers and unknown paths require review. Routine exceptions cover root
README, CHANGELOG, GLOSSARY and SUPPORT Markdown files and
md, mdx, rst or adoc files under docs or
gitbook. Always require review for `AGENTS.md` at any depth, the
entire `gitbook/skills-sdk-sop-library/` tree and the policy documents
`docs/standards.md`, `docs/compatibility.md`, `docs/workflow.md` and
`docs/product-acceptance.md`. Check these exceptions on both sides of a rename.

A reviewer independent of the writer examines the full diff. Record the
reviewer, PR, base and head, risk, tests, results and disposition of
findings outside Git. Give Jamie the report. Only Jamie may accept it.
Post the following standalone comment personally after the last finding.
Use the decimal PR number and full lowercase revisions.

```text
I reviewed the independent trust-boundary assessment for jscraik/skills-sdk#NUMBER (base BASE_SHA, head HEAD_SHA). I accept its conclusion that no findings remain unresolved.
```

The evaluator verifies Jamie’s personal account (`jscraik`, GitHub user ID
`154467285`) and the original comment.
It cannot verify the private report itself. Never post on Jamie’s behalf.
Keep one matching comment. Edits, minimization, deletion, a later finding
or a change to either revision invalidate acceptance. Recheck the risk
and obtain fresh acceptance. This supplies no native approval vote and
cannot clear any other gate.

### Check the hosted decision

Creating, editing or deleting a PR comment authored by `jscraik` triggers
an `issue_comment` refresh. Only the original, unedited acceptance can
satisfy the risk check. GitHub Actions (integration `15368`) publishes
the status. The commenter cannot publish it.

Keep the PR template’s `Security review` field to record the scan result
or its absence. The template validator checks the field, while the
review evaluator decides whether an unresolved finding blocks merge.

For PRs targeting `main`, run
`python3 -I -B scripts/review_readiness.py --pr NUMBER` with GitHub CLI
authenticated for this repository. Exit 0 means the observed head has all
required review signals. A nonzero result blocks the local decision. Continue to
require the [PR receipts](../CONTRIBUTING.md#pull-request-receipts), current
CI and an independent assessment of findings. Recheck after any push.

The [review workflow](../.github/workflows/review-readiness.yml) reads the
protected default branch only. It publishes `review-readiness` on each
open PR head targeting `main`. It uses the same evaluator locally and on
GitHub. The [signal workflow](../.github/workflows/review-signal.yml)
uses `pull_request` for PR activity targeting `main`. It has no token
permissions and checks out no code. The publisher avoids
`pull_request_target`, which GitHub blocked for this public repository.
The signal requests a refresh for PR updates, change requests and
dismissals. The publisher waits for the signal to finish. It recognises
PR updates by event type even when the run title is missing. Review
events still use the signal title to filter ordinary activity.
The publisher locates the open PR by number or head SHA
and reads its current head from GitHub. The PR branch can affect this signal, so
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

For every PR into `main`, require the published status. Check that
its description begins with
`PR #NUMBER on BASE:` for this PR and the first 12 characters of its
current base SHA. Run `python3 -I -B scripts/review_readiness.py --pr NUMBER`
again. Stop if the command fails or the status names another PR or base.

* Codex must complete code review on this head after the last finding.
  Both code review finding flags must be false.
* Codex Security is advisory for pull requests. An absent, stale or
  inconclusive scan supplies no clearance. A reported unresolved finding
  blocks merge, including one on an earlier revision. If findings were
  reported and their resolution is unknown, reconcile them before merging.
  The evaluator checks the authenticated summary history. An open finding
  needs a later completed result for that revision confirming resolution.
  If the finding and its resolution share a second, an identical result
  in a later edit needs a matching Security Review completion time after
  that second. A copied summary alone cannot establish a rerun.
  Obtain fresh personal acceptance after that result where risk review applies.
  Keep all existing OSV, Gitleaks and CodeQL requirements. This policy
  leaves managed package security and release requirements unchanged.
* Tessl must approve this commit with zero findings. Require the matching
  successful Tessl Reviewer check. A dismissed approval earns no credit.
* CodeRabbit must cover this head and complete the associated review check
  successfully. A skipped review or a green check alone is insufficient.
  Read the coverage record from the authenticated CodeRabbit PR summary
  comment. Verify when its review panel first appeared using the full edit
  history. If the panel is absent, require one authenticated formal review
  from the same run with the full inventory. The selected paths must match GitHub's changed files. Only
  changes consisting entirely of deletions can lack reviewable lines.
  Missing file lists or conflicting pending verdicts block the decision.
* An unresolved thread, requested changes, ambiguous evidence or a provider
  error blocks clearance. Repair the issue and obtain a fresh review.
  Only a later approval by the same reviewer on this head clears their
  change request. Dismissal does not clear it. Missing dismissal history
  blocks the decision. A bot comment cannot clear a change request. Approval
  leaves the time of the latest finding intact for all freshness checks.
* An empty formal review or explicit clean verdict adds no finding time.
  All reports and thread checks are still required. Treat unknown
  provider text as a finding. Edits to findings and earlier thread comments
  count toward the latest finding time. Incomplete history blocks clearance.
  After a finding or thread reply, resolve it and obtain fresh reviews.
  Verify that CodeRabbit started, Codex completed code review and Tessl
  approved this head after the latest finding or thread reply. A security
  scan is optional. Reconcile any open security findings. Count the time
  of a summary edit that reports an open security finding, even after
  resolution. Ignore unrelated summary edits. Preserve Codex's fractional
  completion time and require it to fall after the full second in which
  GitHub recorded the finding. Verify the latest editor of each edited summary
  is the provider bot and the body still matches GitHub's current copy.
  This also applies to a resolved CodeRabbit thread created during its
  own run. Request a full review if the original check predates the thread.
  A summary edit alone cannot prove a fresh run. Verify the review receipt.
* A push changes the candidate. Discard previous review and CI decisions
  and issue fresh receipts. The workflow rechecks the PR and discussions
  before granting success. A base change during the check also blocks it.

<a id="activate-and-verify-enforcement"></a>

### Verify hosted enforcement

On 27 December 2026 the maintainer authorised the update to the active
[main ruleset](https://github.com/jscraik/skills-sdk/rules/21647755).
It requires `review-readiness` from GitHub Actions (integration 15368)
and five checks from CircleCI (integration 302869). These are
`ci/circleci: prepare`, `ci/circleci: validate`, `ci/circleci: tests`,
`ci/circleci: installed` and `ci/circleci: osv-audit`. The rule requires
an up-to-date branch and has no bypass actors. Check the current settings
with `gh api repos/jscraik/skills-sdk/rulesets/21647755`.

The rule was enabled against the existing publisher before the disposable
pilot. The expanded evaluator runs only after deployment to the protected
default branch. The Actions integration identifies the app but cannot
distinguish workflows. If another workflow can issue the same status,
pause merges and require a dedicated trusted app. Keep the local checks
until the hosted pilot passes.

1. Use one disposable PR into `main`. Keep CircleCI and thread resolution
   enabled. Record the head, base, status source, rule insights and review
   evidence at each step. Never merge the probe.
2. With passing CI, verify in the browser and API that GitHub blocks a
   ready PR while required reviews are absent or incomplete. Check that
   all three providers can clear it. A draft or a local test cannot prove
   enforcement.
3. Push another commit and verify that earlier success cannot clear the
   new head. Check an unresolved finding and a change request with a
   delayed review signal. Resolve the finding after verification and
   obtain fresh reviews. Close the probe without merging.
4. If the publisher fails or cannot post a current result, pause merges
   and repair it before clearance. If stale success permits merging,
   require a trusted event source or a native rule that blocks the change
   request. Record any untested transitions.
5. If rollback is authorised, remove only the added review requirement.
   Retain the other protections and record the gap before resuming merges.

## Validation scope and phases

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

CircleCI `prepare` accepts pull requests targeting `main` or `gitbook-sync`.
It rejects other targets. Review SOP changes on `main` first, then carry only
the approved SOP changes into a pull request targeting `gitbook-sync`.

The evaluator and publisher target `main` only. For the carry-over PR,
manually verify Codex code review, applicable risk review, CodeRabbit coverage
and Tessl approval against the review criteria above. Record links to all
required reviews and the carry-over head SHA with the PR receipts.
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
