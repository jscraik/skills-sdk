# Skills SDK

![CodeRabbit Pull Request Reviews](https://img.shields.io/coderabbit/prs/github/jscraik/skills-sdk?utm_source=oss&utm_medium=github&utm_campaign=jscraik%2Fskills-sdk&labelColor=171717&color=FF570A&link=https%3A%2F%2Fcoderabbit.ai&label=CodeRabbit+Reviews)

Skills SDK is a portable Python library and CLI for checking Agent Skills
packages and producing versioned receipts. Start by validating a sample skill.
The SDK is in its `0.x` series. Local validation, inspection and build routes are
available today. The end-to-end registry and host installation workflow is
still in development.

## Get the source

You need Git and `mise`. The [repository tool pins](.mise.toml) select Python
3.12 and the tools used by the commands below.

```bash
git clone https://github.com/jscraik/skills-sdk.git
cd skills-sdk
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise install python uv ruff vale pipx:prek gitleaks
```

## Quick start

From the checkout root:

```bash
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv sync --frozen
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk validate tests/fixtures/synthetic-skill --source-revision "$(git rev-parse HEAD)" --json --robot
```

Keep the tracked fixture unchanged so the checkout revision identifies the
source being checked. Expect exit `0` and a `skill-package-validation/v1` result
with `status: "pass"`, `mutation_performed: false`, and
`package_id: "synthetic-skill"`. The check reads the package without executing
its skill. Semantic review, installation and release require separate evidence.

Check the installed CLI version or inspect the inventory command's inputs:

```bash
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk --version
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk inventory --help
```

Use the [CLI reference](docs/cli.md) to see which commands are executable.
The [agent entrypoint](docs/agent-entrypoint.md) shows how to check that the
fixture stayed unchanged and recover from common validation findings.

## Go further

Browse the [documentation index](docs/README.md) for guides, state maps,
and project records.

- **Check a package or build a receipt.** Find commands, inputs, exit codes and
  examples in the [CLI reference](docs/cli.md#existing-local-routes). Read the
  [security policy](SECURITY.md) before handling untrusted package content.
- **Integrate from Python.** Use the [Python API reference](docs/api.md) and
  [inventory example](examples/inventory_contract.py). Check
  [compatibility](docs/compatibility.md) for versioning and schema guarantees.
- **Plan a managed release.** Follow the [workflow](docs/workflow.md) for
  required evidence and the [migration map](docs/migration-map.md) for which
  stages the SDK currently implements.
- **Contribute.** Start with [contribution and validation guidance](CONTRIBUTING.md).
  Find code boundaries in the [architecture guide](ARCHITECTURE.md) and
  shared terms in the [glossary](GLOSSARY.md).

See the [changelog](CHANGELOG.md) for recorded changes and
[support](SUPPORT.md) for help and reproduction guidance.
