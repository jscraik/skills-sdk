# Skills SDK

![CodeRabbit Pull Request Reviews](https://img.shields.io/coderabbit/prs/github/jscraik/skills-sdk?utm_source=oss&utm_medium=github&utm_campaign=jscraik%2Fskills-sdk&labelColor=171717&color=FF570A&link=https%3A%2F%2Fcoderabbit.ai&label=CodeRabbit+Reviews)

Skills SDK is a Python library and CLI for checking Agent Skills packages.
Validate a skill's structure without running it or changing its files.
You can also inspect packages and build versioned receipts locally.

The SDK is in its `0.x` series. The end-to-end registry and host installation
workflow is still in development.

## Get the source

You need Git and `mise`. Install the [pinned versions](.mise.toml) of Python
3.12 and uv for the quick start. Contributors can follow the
[full development setup](CODESTYLE.md#verification-for-maintainers-and-agents).

```bash
git clone https://github.com/jscraik/skills-sdk.git
cd skills-sdk
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise install python uv
```

## Quick start

The sample skill belongs to this repository. Keep it unchanged so that
`git rev-parse HEAD` identifies the source you check. The
[agent guide](docs/agent-entrypoint.md) shows how to verify that the sample
stays unchanged. Use `--inexact` to keep optional packages already installed.

From the checkout root:

```bash
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv sync --frozen --inexact
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk validate tests/fixtures/synthetic-skill --source-revision "$(git rev-parse HEAD)" --json --robot
```

Expect exit code `0`. The JSON result includes these fields.

```json
{
  "schema_version": "skill-package-validation/v1",
  "status": "pass",
  "candidate": { "package_id": "synthetic-skill" },
  "mutation_performed": false
}
```

A pass confirms structural conformance. Semantic review, installation and
release require separate evidence.

If the status is `blocked`, read each finding's `code` and `message`, then
[correct the package and retry](docs/agent-entrypoint.md#recover-from-a-blocked-check).
Exit code `2` without a JSON result can indicate a command usage error.

Check the installed version and validation options with these commands.

```bash
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk --version
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk validate --help
```

## Validate your own skill

Read the [security policy](SECURITY.md) before handling untrusted packages.
For a skill in a separate Git repository, stay in the SDK checkout and replace
`/path/to/my-skill` with the directory containing your `SKILL.md`. First check
that the package files match the commit you intend to validate.

```bash
skill=/path/to/my-skill
revision="$(git -C "$skill" rev-parse HEAD)" &&
  MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk validate "$skill" --source-revision "$revision" --json --robot
```

The SDK checks that the revision contains 40 lower-case hexadecimal characters.
It cannot verify that the files came from that commit. See
[revision metadata and captured content](docs/cli.md#revision-metadata-and-captured-content).

## Go further

Browse the [documentation index](docs/README.md) for guides, state maps,
and project records.

- **Check a package or build a receipt.** Find commands, inputs, exit codes and
  examples in the [CLI reference](docs/cli.md).
- **Integrate from Python.** Try the [skill validation example](docs/api.md#validate-a-skill)
  in the [Python API reference](docs/api.md) or explore the
  [inventory example](examples/inventory_contract.py). Check
  [compatibility](docs/compatibility.md) for versioning and schema guarantees.
- **Plan a managed release.** Follow the [workflow](docs/workflow.md) for
  required evidence and the [migration map](docs/migration-map.md) for which
  stages the SDK currently implements.
- **Contribute.** Start with [contribution and validation guidance](CONTRIBUTING.md).
  Find code boundaries in the [architecture guide](ARCHITECTURE.md) and
  shared terms in the [glossary](GLOSSARY.md).

See the [changelog](CHANGELOG.md) for recorded changes, [support](SUPPORT.md)
for help and the [Apache 2.0 licence](LICENSE) for reuse terms.
