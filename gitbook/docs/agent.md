# Ask an agent to inspect a package

Start with a read-only request. Give the agent the package path, its source revision and the reason for the check.

> Inspect the tracked synthetic skill from the Skills SDK checkout. Follow the SDK agent entrypoint and check the fixture is clean before and after validation. Return the command, revision, exit code, package identity, findings and what remains untested. Stop if you cannot establish the source or run the pinned tools. Do not edit, install, publish or run the skill.

## Check the answer

Compare the result with the [fixture walkthrough](https://skills-sdk-docs.brainwav.io/). If the agent only shows a command, ask for the observed result. If it reports a pass without a candidate, ask which package it checked.

For a real plugin, specify the plugin root and ask for the whole package result. If only a child passed, the plugin decision stays open. For an update, supply the baseline separately and ask which evidence still applies after the change.

[Agent entrypoint](https://github.com/jscraik/skills-sdk/blob/1fba1df357f11328d145fde5f2a846f7ef457acc/docs/agent-entrypoint.md) · [Authority and evidence](https://github.com/jscraik/skills-sdk/blob/d0bb14a783c3cb8136998e3e57d5a52e5d0c9413/gitbook/skills-sdk-sop-library/reference/status-evidence.md) · [Route register](https://github.com/jscraik/skills-sdk/blob/main/src/skills_sdk/cli/routes.py)
