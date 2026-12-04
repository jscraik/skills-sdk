# Tessl worker setup

Tessl runs `.tessl/cloud-launch-setup.sh` from the selected repository checkout
before starting a Factory agent. The hook prepares SDK dependencies; it does
not run validation, start another agent, publish packages or grant task authority.

The hook supports Linux x86_64, matching the SDK's CI bootstrap archive.
It reuses `scripts/circleci-mise-bootstrap.sh` to fetch and verify the pinned
mise archive, installs mise into `~/.local/bin`, and installs the tools declared
in `.mise.toml`. Frozen dependency setup includes the `images` extra used by
the full validation route. Tool preparation does not require GitHub credentials;
the hook removes those variables from its child environment. The later agent's
permissions remain controlled by its selected Tessl environment.

Trust is scoped to the checkout through environment variables. Global and system
configuration are excluded from preparation without changing worker-owned files.
Preparation state, including mise trust records, is kept in a temporary
directory and removed whether setup succeeds or fails. Installed tools
remain available to the agent;
existing worker trust records are unchanged. Repeated execution refreshes the
same tools and dependency environment. A failed bootstrap or dependency sync
stops preparation; it does not establish validation success. Installed tools
can remain after a later failure in the disposable worker.

## GitHub issue intake preflight

Before applying the `tessl` label, identify the active issue loop ID in Tessl
and fetch the source branch the loop uses. Compare the loop's live project
with the manifest at the exact source revision:

```bash
python3 scripts/check_tessl_loop_project.py --revision "$source_revision" --loop "$loop_id"
```

The command uses the signed-in Tessl CLI and starts no cloud run. If the
command fails, resolve the project mismatch or lookup failure before labeling
the issue. The command reads the committed manifest, so local edits to
`tessl.json` do not affect the result.

## Paid task preflight

Run these checks from the repository root before submitting a paid task:

```bash
tessl doctor --automations --json
tessl project list --workspace skills-sdk-lab --json
tessl launch models --workspace skills-sdk-lab --json
```

The linked project is `skills-sdk-lab/skills-sdk`. Confirm that its source is
`jscraik/skills-sdk` and that the Tessl App can reach it. Review the live
loops and archived-plugin checks as well as the local manifest verdict.
Use an explicit workspace for direct cloud launches. A private skill must
be installable by the worker in the linked workspace. A successful
`tessl plugin info` lookup under your own account establishes package
visibility for that account. Review the worker's workspace separately.
Keep the project link tied to this repository when selecting a skill.

## Verify the worker

`verify-sdk-worker` is a manual, read-only action. It uses the pinned public
[Tessl cloud setup checker](https://docs.tessl.io/automations/cloud-setup-hook).
The manifest leaves the environment unset for repository read access. For a
PR-writing loop, verify its own project binding and GitHub permissions against
the task it performs. See [Tessl environments](https://docs.tessl.io/schedules/environments).

After the declaration is synced to the linked project, confirm the live
action with `tessl doctor --automations --json`. For an authorised run, use the
verified project ID from the listing, the exact current main commit and a
unique request ID:

```bash
tessl action trigger verify-sdk-worker \
  --project-id "$sdk_project_id" \
  --input "EXPECTED_HEAD=$expected_head" \
  --request-id "$request_id" \
  --json
```

Reuse the same request ID if the submission response is lost or uncertain.
Keep the returned run ID and inspect both the preparation and the result:

```bash
tessl launch progress "$run_id" --filename prepare-subphases.json
tessl launch view "$run_id" --json
```

The checker must report both hook runs passing, `AGENT=codex`, an empty
`WORKDIR`, the pinned tool versions, and the focused setup and bootstrap tests
passing. Retain the exact revision and command exit. Run the task's own
validation separately using the SDK's maintained entrypoints. Full repository
validation uses `bash scripts/validate-repository.sh` from the checkout root.
The hook's child-process PATH does not configure the agent. The agent must
find mise through Tessl's `~/.local/bin` path.

Local regression tests use disposable directories and stand-in tools to check
repeated execution, scoped trust, credential removal and early failures.
The cloud checker is the proof for actual Tessl worker preparation. A
successful smoke does not exercise an issue-to-PR loop, signing or PR
readiness.

The checker requires separate paid-run approval. Preserve the owner's
20,000-credit reserve and check the current allowance, revision and
environment before launch. The action's 15-minute timeout includes setup.
Keep scheduled and event starts disabled for this check.

## Issue-to-PR delivery

Apply the `tessl` label only after verifying the live loop against the committed
manifest with `scripts/check_tessl_loop_project.py`. Check that the active loop
watches `github:issues.labeled` for `tessl`, uses the intended environment,
and targets the repository's current default branch.

For an environment dedicated to signed PR delivery, provision an authorised
native Git signer for the worker identity. Set `SDK_TESSL_REQUIRE_SIGNED_PR=1`
in that environment after the signer is available to the setup hook. The hook
requires `commit.gpgsign=true` and performs a signing probe in a disposable
object directory before dependency preparation. The probe does not write to
the checkout index, create a branch, or verify GitHub's recognition of the
signature. The signed worker then installs the pinned Dots Linux PR-create
profile in the same checkout. Its preflight verifies the protected tools,
the GitHub origin, the worker-owned checkout and the ignored receipt path.
Leave the signing setting unset for checks that do not need this profile.

To configure native SSH signing through the hook, supply the dedicated key
as the sealed `SDK_TESSL_SIGNING_KEY_B64` environment value. Bind the configured
GitHub signing identity through `SDK_TESSL_SIGNING_NAME` and
`SDK_TESSL_SIGNING_EMAIL`. Register the public key as a GitHub signing key.
The hook keeps the private key outside the checkout and removes the value
from the dependency setup process. On setup failure, the hook removes its Git
configuration include and the temporary key. Limit this environment to approved
project work. A worker with the key can sign commits as that identity.

For a rollout check, use this signed environment and the same repository,
project, checkout and agent family as the publication loop. Verify the setup
log reports a successful native signer probe and profile admission. From the
root of the admitted checkout, use the installed launcher to check both
boundaries:

```bash
helper="$HOME/.codex/scripts/pr-readiness.py"
outside="$(mktemp -d "${TMPDIR:-/tmp}/sdk-unbound.XXXXXXXX")"

/usr/bin/python3 -I -B "$helper" --check-installation
/usr/bin/python3 -I -B "$helper" --phase create --check-receipt --repo-root "$outside"
/usr/bin/python3 -I -B "$helper" --phase create --check-receipt --receipt "$outside/receipt.json"
rmdir "$outside"
```

The first command should exit 0 and report that the checkout, receipt path,
and protected tools were admitted. The next two commands should each exit 2
and report that the path is outside the bound checkout. The third command
checks a receipt path and does not write a receipt. Record each outcome as
`pass`, `fail`, or `blocked` against the exact SDK and Dots revisions.

For local containment proof, run
`python3 -m unittest discover -s tests -p test_worker_readiness.py` from a
Dots checkout at the revision pinned in the installer. Record that result
separately from the installed Linux worker checks.

A live setup check requires its own paid-run approval. Preserve the
20,000-credit reserve and apply the issue label only after setup is verified.

After preparation, retain the image dependencies. If a sync is necessary,
run `mise exec -- uv sync --frozen --extra images` with checkout-scoped trust.
Use focused proof before PR creation and the hosted aggregate before merge.

Prepare the PR body from the target base template. Copy both
`.github/PULL_REQUEST_TEMPLATE.md` and `.github/scripts/validate_pr_template_body.py`
from the verified base commit with `git show`. Run
`python3 "$validator" --template "$template" --body-file "$body"` before publishing.
Use the same body file to create the PR. Pass the repository, base and head
explicitly to `gh pr create` for the signed worker. Preserve the normal create-readiness
receipt and independent review requirements in
[CONTRIBUTING.md](../CONTRIBUTING.md). Count delivery only when GitHub shows
the linked PR, the exact candidate head and a verified signature. If any
publishing prerequisite is missing, report the blocker and verify that the
proposed patch is retrievable through an authorised handoff. A file that only
exists on the worker does not establish retrieval.
