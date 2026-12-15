# Check your own skill or plugin

Once the sample passes, find the folder that contains your package. Check which files belong to the revision you want to validate. Use the full commit ID from your package repository. The SDK checkout may be at a different revision.

| What you have                                  | What to check                                                                         |
| ---------------------------------------------- | ------------------------------------------------------------------------------------- |
| A standalone skill with a SKILL.md file        | Use `validate` on the directory containing the file.                                  |
| A portable plugin with a root plugin.json file | Use `validate-plugin` on the plugin root. Review the findings for each bundled skill. |
| A host-specific manifest                       | Check the host's requirements before choosing a validator.                            |

Follow the [package check procedure](https://skills-sdk-docs.brainwav.io/skills-sdk-sop-library/start/check-skill-or-plugin) for commands and developer metadata.

## Read the result

Check the package identity first. A pass for one child tells you about that child. You still need the overall plugin result. If a finding blocks the check, read its code and message, correct the cause and repeat the check against the corrected revision.

A passing structural result leaves a separate question. Can the skill do the job you intended? Start with a task that should select the skill and a similar task that should leave it alone. Record what the agent actually did in both cases.
