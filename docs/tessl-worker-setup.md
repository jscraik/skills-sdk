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

## Validation and cloud verification

Local regression tests use disposable directories and stand-in tools. They
check repeat execution, preserved input and settings, scoped trust, credential
removal and early failures. CI bootstrap tests separately exercise checksum
verification. Neither proves installation on a real Factory worker.

Use the documented
[Tessl cloud setup checker](https://docs.tessl.io/automations/cloud-setup-hook)
against the exact delivered branch before accepting the cloud setup. Select
the `skills-sdk-lab/skills-sdk` project explicitly, with `codex` and
`gpt-6.1-sol`; read-only GitHub access is sufficient for this check. The checker
must report both hook runs passing, `AGENT=codex`, an empty `WORKDIR` for the
repository root, and the expected Python and uv versions. Then verify the
agent can execute `mise exec -- bash scripts/validate-repository.sh`, the SDK
validation command. Record the exact revision, command and pass/fail/blocked
outcome; preparation success alone does not prove validation.
The hook's child-process PATH does not configure the later agent, so that
command must find mise through Tessl's documented `~/.local/bin` path.

The checker is a paid cloud run and requires separate launch approval.
A timeout includes preparation time and does not enforce a credit cap.
Preserve the owner's 20,000-credit reserve and check the current allowance,
revision, environment and stop conditions before any authorised launch.
Do not enable automatic triggers merely to verify this hook. Keep local,
hosted CI, cloud preparation and actual task validation results separate.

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
log reports a successful native signer probe and profile admission. Confirm
the launcher rejects a sibling checkout and a receipt outside the admitted
path. A live setup check requires its own paid-run approval. Preserve the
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
