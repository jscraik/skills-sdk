# Contributing

## Contributor steps

1. Create a dedicated branch for one contract, lifecycle operation, provider
   or compatibility boundary.
2. Prepare the pinned Python 3.12 environment from the checkout root.
3. Make the change using [CODESTYLE.md](CODESTYLE.md). For a public contract
   change, update its schema, exports, parser registration, fixtures and
   compatibility guidance together. Check the [changelog rules](#changelog).
4. Run the [required local checks](#before-commit-and-pr) and record each
   command and outcome.
5. Sign the commit using the configured Git signer. Fill in the
   [PR template](.github/PULL_REQUEST_TEMPLATE.md) and run the
   [create readiness gate](#pull-request-receipts).
6. Check [the merge requirements](#before-merge) for the exact candidate.

Follow the [verification guide](CODESTYLE.md#verification-for-maintainers-and-agents)
for ordinary setup. Use its shared Python baseline when assessing adoption.

## Changelog

For changes to `src/`, `pyproject.toml`, `uv.lock` or `.python-version`, add a
new top-level `- ` bullet under [Unreleased](CHANGELOG.md#unreleased). Choose
the caller or maintainer group. Describe the effect in at least three words
on the first line. For example, `- Reject empty evaluation evidence.`
Keep historical entries intact. Moving an old bullet, adding a link or
writing a placeholder does not count.

Use the existing **Compatibility impact** field in the PR description.

- Start with `Breaking:` for a breaking change. Include a new bullet such as
  `- Migration: Replace the old option with the new name.`
- Start with `Security:` for a material security change outside the package.
  Describe the effect without exposing private details. Follow
  [the security policy](SECURITY.md) for confidential reports.
- For an internal Python refactor with unchanged behaviour, use
  `Changelog exempt (internal):` followed by a concrete reason. This exception
  cannot cover CLI, model, schema, package export or dependency changes.
  Reviewers check the reason and the accuracy of release notes.

Documentation, tests and routine maintenance alone normally need no entry.
Before publication, check the committed branch against its common ancestor
with current `origin/main`. Replace `pr-body.md` with your local draft path.

```bash
base="$(git merge-base origin/main HEAD)" &&
  python3 .github/scripts/validate_pr_template_body.py --base "$base" --head HEAD --body-file pr-body.md
```

Without a revision pair the validator checks the description alone.
CircleCI uses the validator from trusted `main` with the final PR description
and compares that base with GitHub's verified test merge. If the check fails,
correct the note or declaration and rerun it. A note never replaces contract
tests or compatibility review.

## Local pre-commit checks

Before installing hooks, run `git config --get core.hooksPath` and inspect
the path returned by `git rev-parse --git-path hooks/pre-commit`. Where
supported, use `git hook list pre-commit` to find hooks registered in Git
configuration too. Preserve existing hooks and managed hook paths.
Linked worktrees can share the same hooks directory. Check every affected
checkout before installing. Use a disposable clone to test registration
without changing another checkout.

In an unmanaged checkout with no existing hooks, use the repository's
pinned prek from the checkout root.

```bash
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- prek validate-config .pre-commit-config.yaml
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- prek install
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- prek run --all-files
```

After installation, stage the intended files and run `git hook run pre-commit`
to verify the Git integration. The whitespace check examines only staged
changes, even with `--all-files`. The Python hook lints selected Python files.
The codestyle hook runs `bash scripts/validate-codestyle.sh` across the checkout.
Confirm the intended paths with `git diff --cached --name-only`. An ignored
or filtered file and a skipped hook provide no evidence of lint coverage.
Correct failures and stage the repairs before committing. Hosted validation
and review still apply.

## Validation and delivery

### Before commit and PR

- Run focused checks for the affected behaviour, including relevant rejected
  and boundary cases. Public contract changes need schema, behaviour and
  compatibility proof.
- Run `bash scripts/validate-codestyle.sh` and `git diff --check`. For
  configuration changes, verify the affected triggers, permissions,
  destinations, dependencies or spending controls.
- Record the exact commands and their outcomes in the PR. If a local wrapper
  is denied or unavailable, record the blocker and use the normal signed PR
  route when authorised. Follow the
  [validation order](docs/standards.md#validation-order-and-evidence).

A full local aggregate is optional. Use the
[scope and phase guide](docs/standards.md#validation-scope-and-phases) to
choose the right validation route. `CONTRIBUTING.md`, `docs/standards.md`,
and other policy or configuration changes require full hosted validation.

### Before merge

Require CodeRabbit coverage, Codex code and security reviews and Tessl
approval on the current head before merge.
Follow the [independent review rules](docs/standards.md#verify-required-reviews).
Require passing hosted validation on the exact candidate or verified merge
result, zero unresolved findings, and a passing update readiness receipt. The
[scope classifier](docs/standards.md#ordinary-prose-validation) decides
whether hosted validation uses the full or ordinary-prose route.

### Pull request receipts

Use Conventional Commit subjects and native Git signing. Keep hooks enabled.

- For requests outside the [publisher contract](docs/circleci-publisher.md),
  including workflow edits, targets other than `main` (such as SOP carry-over
  to `gitbook-sync`), JSON larger than 64 KiB or more than 200 paths, stop
  before submission. Keep the required target and all repository restrictions.
  Ask a maintainer for the signed local creation procedure and approved
  create validator. Verify its receipt binds the repository, base, branch,
  signed head, scope and template before creating the PR. If the procedure
  or evidence is missing, stop before pushing and hand off the local diff.
- For eligible paths, submit the exact repository-relative scope and patch through the
  [CircleCI draft publisher](docs/circleci-publisher.md). Its create receipt
  covers only that signed commit. Reconcile any existing branch before retrying.
- Before updating a PR description or claiming merge readiness, require a
  separate update receipt for the current hosted head, branch, base, scope,
  checks, reviews and threads. Stop if that evidence is unavailable.
- Refresh a PR description only through a receipt-bound, body-only helper.
  This repository ships no general update helper. The CircleCI publisher
  handles creation only. Ask a maintainer to identify the approved validator
  and body writer for the specific PR. Record the tool versions and receipt
  with the review evidence. If either tool is unavailable, leave the description
  unchanged and keep the PR blocked. Follow the
  [PR template and receipt guidance](docs/standards.md#pull-request-contract-provenance)
  for the trusted-base template check and the bounded metadata-repair route.

## Contract acceptance and review

### Contributing skill authoring and update behaviour

Skills SDK owns the authoring guidance and enforcement for managed skills,
not only inspection after authoring elsewhere. Use the
[skill authoring contract](docs/workflow.md#skill-authoring-contract) when
designing or updating `SKILL.md`, its resources and its evaluation evidence.
Keep the portable implementation independent of Agent-Skills and Foundry.
This responsibility does not imply that every authoring route is executable;
check [current CLI support](docs/cli.md) before claiming automation.

1. Select create, update or inspect/adopt before changing a candidate. For
   creation, define the user outcome and selection boundaries. For an update,
   retain the known baseline and the finding or regression being corrected.
   For external adoption, retain provenance, ownership, rights and risk evidence
   before execution; do not silently rewrite the supplied source.
2. Choose a layout suited to the task and identify applicable package rules.
   Explain inputs, resources, authority limits, actions, recovery, outputs and
   completion evidence. Use supporting files only when they serve that outcome.
   Required fields and safe resource relationships are contracts; identical
   headings, line counts and prose style are not universal quality proof.
3. Separate deterministic validation from semantic review and behavioural
   evaluation. Retain findings and gaps, test neighbouring negative cases and
   corrected inputs, and distinguish skill selection from successful execution.
   An authoring improvement needs observed evidence, not only a cleaner document.
4. Bind changed source to a fresh candidate and rerun affected and dependent
   gates. Preserve the baseline and legitimate unchanged, rejected or
   inconclusive results. Bare-skill proof does not grant whole-plugin release
   clearance; publication, installation and runtime proof remain separate.

Change existing SDK guidance, services and tests together when their contract
changes. Do not create a second authoring framework or transfer ownership back
to a neighbouring repository. Review research-derived recommendations before
turning them into enforced rules; use the public-contract procedure below.

Before implementation, name one consuming workflow, the contract invariant,
and accepted and rejected examples. Keep these cases in the existing tests or
fixtures. For migration, follow the
[source-parity requirements](docs/compatibility.md#workflow-migration-proof).

For each changed invariant, select the supported boundaries that can expose
it: raw mappings or JSON, valid typed objects, forged top-level or nested typed
objects, direct models, packaged JSON Schema, `SchemaRegistry`, and the public
service or CLI. Cover malformed, empty, conflicting, and boundary values when
relevant, with a valid neighbouring case. Record intentional differences
between structural schema checks and semantic validation. Do not add tests
for unsupported entrypoints or infer complete coverage from the test count.

When review reproduces a defect, inspect that invariant across related
entrypoints before publishing the repair. Retain the reproduction, supported
neighbours, and any remaining coverage gap. Ask independent reviewers to
examine named failure mechanisms and the complete candidate; a clean focused
repair review proves only its inspected scope.

Complete known in-scope corrections before requesting fresh hosted review.
Run focused proof during repair and require the appropriate hosted aggregate
on the final candidate or verified merge result before merge. A full local run
is optional when permitted, not a prerequisite to commit or PR creation.
Repeat checks only after relevant changes, failures, or uncovered
risks. Keep one writer per branch. A signing, CI, or review blocker stops only
dependent actions; continue independent authorized diagnosis and local work.

Use behavioural tests for executable claims. Documentation checks may prove
links, examples, and required structure; matching prose or historical commit
identifiers does not prove runtime behaviour. Store dated validation outcomes
in audit records rather than making their wording a permanent test contract.

### Changes that affect capability status

A capability-changing PR must update the affected status descriptions, or
explain in its description why none change. Use the existing
[workflow](docs/workflow.md) for accepted capabilities and boundaries,
[migration map](docs/migration-map.md) for legacy disposition, entrypoints,
proof and remaining actions, and [task record](docs/projects/sdk-workflow/tasks.md)
for delivery state. Review code and those documentation changes together.
After merge, reconcile the accepted revision in the task record before selecting
the next slice. Unmerged work remains labelled separately. Link and entrypoint
checks must not infer semantic completeness, live execution or migration parity.
