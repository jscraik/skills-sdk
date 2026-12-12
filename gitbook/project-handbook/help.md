# Report a problem

First identify where the problem occurred. The SDK can report a valid package even if a host later fails to load it.

| What happened                               | Where to start                                                                                                                                                                                                                     |
| ------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A local check produced an unexpected result | [SDK support](https://github.com/jscraik/skills-sdk/blob/main/SUPPORT.md)                                                                                                                                                          |
| A host cannot load the installed version    | Compare the installed identity with the intended release using the [runtime copy guide](https://github.com/jscraik/skills-sdk/blob/main/docs/runtime-copy-integration.md). Contact the host maintainer for host-specific problems. |
| The result may expose private information   | Follow the [security reporting policy](https://github.com/jscraik/skills-sdk/blob/main/SECURITY.md) before sharing details.                                                                                                        |

## Give the maintainer a reproducible example

Include the SDK version, Python version, operating system, expected result, observed result and the smallest redacted input that reproduces it. Include the exit code and finding code where available. Remove credentials, private source and generated receipts.

For example, “The validator reports a missing description on this short sample” tells a maintainer where to start. Include the sample and the command you actually ran so they can repeat the check.
