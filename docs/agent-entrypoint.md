# SDK entrypoint

Validate a package from a Skills SDK checkout. If you need the pinned tools
or Python dependencies, follow the [README setup](../README.md#get-the-source)
first.

## Inspect an existing skill read-only

From the checkout root, use the tracked synthetic fixture. The two Git checks
ensure the fixture starts and ends clean, including any ignored files.

```bash
fixture_status="$(git status --porcelain --ignored --untracked-files=all -- tests/fixtures/synthetic-skill)" &&
  test -z "$fixture_status" &&
  source_revision="$(git rev-parse HEAD)" &&
  MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk validate tests/fixtures/synthetic-skill --source-revision "$source_revision" --json --robot &&
  fixture_status="$(git status --porcelain --ignored --untracked-files=all -- tests/fixtures/synthetic-skill)" &&
  test -z "$fixture_status" &&
  echo "validation passed; fixture unchanged"
```

Expect exit `0` and a `skill-package-validation/v1` result with
`"status": "pass"` and `"mutation_performed": false`. This proves structural
conformance for the inspected package. Semantic review, execution,
admission, publication and installation require separate evidence.

To inspect your own package, pass its directory and a source revision that
identifies the inspected source. Keep the tracked fixture for practice.
See the [CLI reference](cli.md#revision-metadata-and-captured-content) for
revision requirements and capture limits.

## Reproduce package validation

Run five synthetic cases from the checkout root after setup.

```bash
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen --no-sync python scripts/verify_scenario.py package-validation
```

Open the printed `summary.json` under `.tmp/`. Exit zero means the valid
and corrected inputs passed and the missing description, invalid revision
and name mismatch produced their expected blockers. Each case records the
command, streams, exit status, input hashes and filesystem differences.
The revisions are synthetic. Keep the evidence local and remove it after review.

## Recover from a blocked check

For `"status": "blocked"`, use the finding's `code` and `message` to decide
what to fix, then rerun validation. An invalid `--source-revision` produces
`invalid_source_revision` with `"candidate": null`. Exit `2` can also
indicate a [usage error](cli.md#distinguishing-usage-errors-from-typed-blockers)
before the CLI has produced a result.

### Recover from a missing description

For `missing_description`, add a non-empty `description` to the package's
`SKILL.md` frontmatter and rerun validation. The validator reports the missing
field while leaving the file unchanged.

### Recover from a name mismatch

For `name_mismatch`, match the package directory name to the frontmatter
`name`, then validate the corrected package path. Use the source revision
that identifies that package. A directory rename changes the package identity.
Generate fresh receipts for the corrected candidate.

## Choose the next route

Browse the [documentation index](README.md) for the SDK guides and stage maps.

- Check the [CLI reference](cli.md) for command options and which routes run
  today. Route help also covers names reserved for future operations.
- Follow the [authoring contract](workflow.md#skill-authoring-contract) for the
  evidence needed after structural validation. Use the
  [migration map](migration-map.md) to check which workflow stages are available.
- For repository changes, see the [contribution guide](../CONTRIBUTING.md)
  and [validation order](standards.md#validation-order-and-evidence).
