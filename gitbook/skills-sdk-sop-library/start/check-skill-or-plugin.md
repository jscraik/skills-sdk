# Check your skill or plugin

**Form:** How-to

Check the structure of a skill or a portable plugin before handing it off. If your release policy specifies developer details, run the developer metadata check after the structural check.

## Check the package structure

Complete the [first validation setup](first-validation.md) and work from the SDK checkout root. Set `PACKAGE_ROOT` to the package directory. Set `SOURCE_REVISION` to the full 40-character lowercase Git commit ID for the package you’re checking. Use the SDK checkout’s commit only if it identifies that package. The SDK records the supplied commit ID as a label. Verify that it matches the source you checked.

**Standalone skill.** Use the directory containing `SKILL.md`.

```bash
mise exec -- uv run --frozen skills-sdk validate "$PACKAGE_ROOT" \
  --source-revision "$SOURCE_REVISION" --json --robot
```

**Portable plugin.** Use the directory containing the root `plugin.json`. The check includes bundled skills. For a Codex-only manifest, follow the host’s structural checks and use the SDK for the supported metadata check below.

```bash
mise exec -- uv run --frozen skills-sdk validate-plugin "$PACKAGE_ROOT" \
  --source-revision "$SOURCE_REVISION" --json --robot
```

A structural pass exits `0` and reports `status: "pass"`. Use the [recovery guide](fix-blocked-validation.md) if validation blocks.

## Check developer metadata when required

Take the expected name, email, website and category from the approved profile. Choose the category independently of the package you’re checking. For Jamie-owned work, use the [developer profile](../reference/templates.md#jamies-developer-metadata-profile). Preserve upstream authorship on adapted work.

| Package                                | Format and category                                                                        |
| -------------------------------------- | ------------------------------------------------------------------------------------------ |
| Standalone or bundled skill            | Use `skill` and the category approved for that skill. Check each bundled skill separately. |
| Portable plugin with no OpenAI listing | Use `agent-plugin` and omit `--category`.                                                  |
| OpenAI or Codex plugin                 | Use `openai-plugin` and the category approved for the listing.                             |

For example, this checks an OpenAI plugin where Example Publisher is both its author and listing developer. Replace the example values with the approved ones.

```bash
mise exec -- uv run --frozen skills-sdk check-developer-metadata "$PACKAGE_ROOT" \
  --format openai-plugin --author 'Example Publisher' --email team@example.com \
  --url https://example.com --category 'Developer Tools'
```

Expect `check-developer-metadata: pass` and exit `0` for a match. On exit `2`, correct the field named in the output and rerun. When the package author and listing developer are different, verify the two sets of fields separately. The command uses the same expected name and URL for both.

Keep the source revision and each check result with the [SOP-03 check record](../author/check-package.md). Use [SOP-07](../evaluate/stage-release.md) for release and destination readback.

[CLI reference](https://github.com/jscraik/skills-sdk/blob/c0433c5219df5953d8f42ee8e471c3fca632d341/docs/cli.md)
