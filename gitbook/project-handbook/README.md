# Contribute to Skills SDK

Start by identifying what the reader or caller should be able to do. For example, if a validation finding changes, record the input that used to fail, the new result and what should still be rejected.

## Choose where to make the change

| Change                | Source to update                                                                                                                                                                 | Evidence to include                                                   |
| --------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------- |
| A CLI route or result | [Route registry](https://github.com/jscraik/skills-sdk/blob/main/src/skills_sdk/cli/routes.py) and [CLI reference](https://github.com/jscraik/skills-sdk/blob/main/docs/cli.md)  | A successful case, a rejected case and the effect on existing callers |
| A Python contract     | [API](https://github.com/jscraik/skills-sdk/blob/main/docs/api.md) and affected schemas                                                                                          | Compatibility tests and an example of the returned value              |
| A review or approval  | [Workflow](https://github.com/jscraik/skills-sdk/blob/main/docs/workflow.md) and the relevant [operating procedure](https://skills-sdk-docs.brainwav.io/skills-sdk-sop-library/) | Who decides, what they inspect and when work must stop                |
| A guide               | The page where a reader first gets stuck                                                                                                                                         | A repeatable task, expected result and recovery step                  |

## Prepare a review

Follow the [contribution guide](https://github.com/jscraik/skills-sdk/blob/main/CONTRIBUTING.md). Keep the change focused. Record the exact revision, commands, outcomes and any untested paths. A missing tool leaves the affected check blocked. A draft PR still needs its creation receipt.

For a release, compare the [changelog](https://github.com/jscraik/skills-sdk/blob/main/CHANGELOG.md) with the [compatibility guidance](https://github.com/jscraik/skills-sdk/blob/main/docs/compatibility.md). Explain what existing users need to change and how to recognise a successful upgrade.
