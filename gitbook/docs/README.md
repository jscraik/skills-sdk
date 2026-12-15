# Skills SDK quickstart

Use Skills SDK to check the structure of an Agent Skill package from your terminal. In this walkthrough, you’ll validate the repository’s bundled synthetic skill and read the result.

### 1. Set up a checkout

You’ll need Git and mise on your PATH. The SDK supports Python 3.12. The checkout pins the tools and Python dependencies used below.

Run this from a directory where you can create a new checkout.

```
git clone https://github.com/jscraik/skills-sdk.git
cd skills-sdk
export MISE_CEILING_PATHS="$PWD/.."
export MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml"
mise install python uv ruff vale
mise exec -- uv sync --frozen
```

Keep using the same shell. Leave the bundled fixture unchanged so the Git revision identifies the source you validate.

### 2. Validate the bundled skill

Run this from the checkout root.

```
mise exec -- uv run --frozen skills-sdk validate tests/fixtures/synthetic-skill --source-revision "$(git rev-parse HEAD)" --json --robot
```

Expect exit code 0 and a skill-package-validation/v1 JSON result. Check that status is "pass", candidate.package\_id is "synthetic-skill", and mutation\_performed is false.

A pass confirms that the fixture met the SDK’s structural validation checks. Skill execution, installation and release clearance require their own evidence.

If the command stops before returning JSON, check that you’re at the checkout root and that dependency setup completed. If the JSON reports "blocked", read the finding code and message, resolve the finding, then rerun.



[Work with an agent](https://skills-sdk-docs.brainwav.io/skills-sdk-sop-library/start)
