# Run your first SDK validation

**Form:** Tutorial

Run a structural check on the SDK’s sample skill and read the result. You’ll need Git, `mise` and an SDK checkout. The SDK reads the tracked `synthetic-skill` fixture without running it.

Before installing tools or running the check, confirm that the task authorises those actions in this environment. Follow the [safe-execution guidance](../reference/status-evidence.md).

1. Clone the repository using [Skills SDK setup](https://github.com/jscraik/skills-sdk/blob/c0433c5219df5953d8f42ee8e471c3fca632d341/README.md#get-the-source). To repeat this tutorial at the tested revision, run `git switch --detach c0433c5219df5953d8f42ee8e471c3fca632d341` from the fresh checkout before installing the pinned tools.
2.  From the SDK checkout root, set the checkout’s tool configuration and sync the pinned dependencies.

    ```bash
    export MISE_CEILING_PATHS="$PWD/.."
    export MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml"
    mise exec -- uv sync --frozen
    ```
3.  Keep the sample files unchanged and run the check from the same directory.

    ```bash
    mise exec -- uv run --frozen skills-sdk validate tests/fixtures/synthetic-skill \
      --source-revision "$(git rev-parse HEAD)" --json --robot
    ```

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:379f57755d0223b1e1ec798732b7c92f26912e74e6db69966201a8b1ed1e0431 -->

## Validation record

**Revision:** `c0433c5219df5953d8f42ee8e471c3fca632d341`

**Outcome:** Pass (exit `0`). The result reported schema `skill-package-validation/v1`, package ID `synthetic-skill`, `status: pass` and `mutation_performed: false`. The tracked fixture remained unchanged.

Command run from the pinned checkout after the frozen sync above:

```bash
mise exec -- uv run --frozen skills-sdk validate tests/fixtures/synthetic-skill \
  --source-revision "$(git rev-parse HEAD)" --json --robot
```

## Read the result

<!-- /coderabbit-ai-generated:v1 -->

Expect exit `0`, schema `skill-package-validation/v1`, package ID `synthetic-skill`, `status` set to `pass`, and `mutation_performed` set to `false`. The pass covers the sample’s structural checks. Review what a real skill says and does separately.

If you get exit `2`, use [Fix a blocked SDK validation](fix-blocked-validation.md). When you’re ready to check your own source, follow [Check your skill or plugin](check-skill-or-plugin.md).

See [SOP-03](../author/check-package.md) for the evidence to keep after checking a package.
