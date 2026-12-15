# Find out why a check stopped

Start with the output to distinguish failure types. SDK usage errors exit with code `2`. If the shell reports `mise: command not found`, setup failed before the SDK ran. This normally exits with `127`.

| What you see                              | What to do next                                                                                                                                                                                                                                  |
| ----------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `mise: command not found`                 | Stop at setup. Check that mise is installed and available in this shell. No SDK check ran.                                                                                                                                                       |
| Usage text on stderr, no result on stdout | Check the command and required arguments against the [CLI reference](https://github.com/jscraik/skills-sdk/blob/1fba1df357f11328d145fde5f2a846f7ef457acc/docs/cli.md#distinguishing-usage-errors-from-typed-blockers).                           |
| JSON with `status` set to `blocked`       | Read each finding code and message. Correct the cause and repeat the same check.                                                                                                                                                                 |
| `discovery-only:` and exit `3`            | The command is reserved. Stop the workflow and consult the [route register](https://github.com/jscraik/skills-sdk/blob/main/src/skills_sdk/cli/routes.py).                                                                                       |
| Validation passes but an evaluation fails | Keep both results. Check the candidate, test case, expected result and actual behaviour using [SOP-09](https://github.com/jscraik/skills-sdk/blob/d0bb14a783c3cb8136998e3e57d5a52e5d0c9413/gitbook/skills-sdk-sop-library/evaluate/diagnose.md). |

## Fix a package finding

For `missing_description`, add a meaningful description to the frontmatter in your own skill. For `name_mismatch`, compare the directory name with the frontmatter name. A rename changes identity. Record the corrected revision and obtain fresh evidence.

If the problem persists, follow [Support](https://github.com/jscraik/skills-sdk/blob/1fba1df357f11328d145fde5f2a846f7ef457acc/SUPPORT.md). Include the SDK and Python versions, operating system, redacted command and smallest reproducible example. Keep private source, credentials and receipts out of public issues.
