# Fix a blocked SDK validation

**Form:** How-to

If a validation command exits `2`, read stdout and stderr to see what needs correcting. If you need to set up the SDK or try the check on a sample, follow [Run your first SDK validation](first-validation.md).

## Identify what blocked

| What you see                                                     | What to do                                                                                                                                                                 |
| ---------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| JSON with `status: "blocked"`                                    | Read `findings` in the result. Record the code, message and path when provided. Correct the affected input and rerun the same check.                                       |
| `usage:` and `error:` on stderr, with no JSON result             | Check the command and its arguments with route help, such as `mise exec -- uv run --frozen skills-sdk validate --help`. A usage error can happen before validation begins. |
| `check-developer-metadata: blocked` followed by a file and field | Compare that field with the approved profile and expected category, then rerun the metadata check.                                                                         |

## Correct common findings

| Finding                   | Correction                                                                                                                                        |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `missing_description`     | Add a non-empty `description` to the `SKILL.md` frontmatter.                                                                                      |
| `name_mismatch`           | Match the frontmatter `name` to the skill directory name. If you rename the directory, validate the new path.                                     |
| `invalid_source_revision` | Supply the full 40-character lowercase hexadecimal commit ID for the package source. Use the revision for the package you’re actually inspecting. |
| `required_file_missing`   | Check the relative path in the finding and restore the file if the selected policy requires it.                                                   |

For example, if `SKILL.md` lacks a description, the check reports `missing_description`. Add an accurate description, identify the corrected source revision and rerun validation. For the disposable sample used to check this guide, adding the missing description changed the result from `blocked` with exit `2` to `pass` with exit `0`. Use [Check your skill or plugin](check-skill-or-plugin.md) for the commands to rerun.

If the same finding persists, record the exact SDK version, package revision, command and finding code. Use [SOP-09](../evaluate/diagnose.md) to diagnose the stalled stage. Follow the [SDK support guidance](https://github.com/jscraik/skills-sdk/blob/c0433c5219df5953d8f42ee8e471c3fca632d341/SUPPORT.md) if you need to report an issue. Keep private source and credentials out of the report.

[Read the CLI error and result reference](https://github.com/jscraik/skills-sdk/blob/c0433c5219df5953d8f42ee8e471c3fca632d341/docs/cli.md#distinguishing-usage-errors-from-typed-blockers)
