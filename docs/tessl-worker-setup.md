# Tessl worker setup

Use `skills-sdk-lab/skills-sdk` for `jscraik/skills-sdk`. Confirm both the
workspace and project IDs. A matching repository name alone is ambiguous.

The Linux x86_64 hook `.tessl/cloud-launch-setup.sh` verifies the pinned mise
archive through `scripts/circleci-mise-bootstrap.sh`. It installs mise in
`~/.local/bin`, prepares pinned tools and syncs frozen dependencies with
`images`. The worker must expose that directory on PATH. Setup strips GitHub
credentials from child processes, isolates machine configuration and clears
temporary trust state on exit. Reruns refresh dependencies. Discard a failed
worker even if some tools remain. Setup grants no publishing authority.

## GitHub issue intake preflight

Before enabling issue intake or applying the `tessl` label, fetch the exact
source revision and check the committed manifest against the live loop.

```bash
python3 scripts/check_tessl_loop_project.py --revision "$source_revision" --loop "$loop_id"
```

This check starts no worker. Stop on a mismatch. Check the event, environment
and destination branch separately. Keep duplicate project loops paused.

## Paid task preflight

Obtain separate approval and preserve 20,000 credits after the run. Check
the current balance, repository access, worker access to any private skills,
plugin availability and model support before submitting. Specify the workspace.

```bash
tessl org usage --org jscraik --json
tessl doctor --automations --json
tessl project list --workspace skills-sdk-lab --json
tessl launch models --workspace skills-sdk-lab --json
```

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

Require both hooks to pass, `AGENT=codex`, empty `WORKDIR`, the pinned tools
and passing setup and bootstrap tests. Record revision, command, count and
exit. The 15-minute timeout includes setup. Keep this check manual. Local
fixtures cannot establish cloud readiness. Verify signing, issue delivery
and `bash scripts/validate-repository.sh` separately.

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
signature. The signed worker checks the SDK origin, checkout ownership,
permissions and system tools. Signing alone does not authorise publication.
Use the [CircleCI publisher](circleci-publisher.md) for verified drafts.

To configure native SSH signing through the hook, supply the dedicated key
as the sealed `SDK_TESSL_SIGNING_KEY_B64` environment value. Bind the configured
GitHub signing identity through `SDK_TESSL_SIGNING_NAME` and
`SDK_TESSL_SIGNING_EMAIL`. Register the public key as a GitHub signing key.
The hook keeps the private key outside the checkout and removes the value
from the dependency setup process. On setup failure, the hook removes its Git
configuration include and the temporary key. Limit this environment to approved
project work. A worker with the key can sign commits as that identity.

For a rollout check, use this signed environment and the same repository,
project, checkout and agent family as the publication loop. Record the SDK
revision. Check the setup log for `SDK Tessl native signing probe passed.`
and confirm the setup hook exits with status 0. The checkout preflight runs
after the signer probe and is silent on success. From the checkout root,
verify that `bash scripts/publisher-preflight.sh` exits with status 0 and
that adding a path argument returns a nonzero status. Keep publisher
credentials on CircleCI.

Only enable intake after the exact trusted revision passes setup and the
credit preflight. Retain image dependencies. For a resync use checkout-scoped
trust and `mise exec -- uv sync --frozen --extra images`.

Use the verified base template and validator. Submit the reviewed patch and
exact scope through the [CircleCI draft publisher](circleci-publisher.md).
Keep its App credentials in CircleCI. Follow [Contributing](../CONTRIBUTING.md)
for review and update evidence. Confirm the draft, exact head and verified
signature on GitHub. If blocked, provide a retrievable authorised handoff.
A file left only on a disposable worker cannot be recovered by the reviewer.
