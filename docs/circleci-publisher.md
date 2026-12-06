# CircleCI Cloud publisher

Cloud submits a staged patch through the CircleCI pipeline API. CircleCI returns
the draft PR URL and exact head SHA in `publisher-result.json`. Use the signed
local PR workflow until a restricted context and one hosted draft rehearsal have
been verified. The publisher configuration alone grants no credentials.

## Submit a change

1. Start from current `main` and stage the intended files. Run the applicable
   [contributor checks](../CONTRIBUTING.md#before-commit-and-pr).
2. Build the request below with the exact base SHA and the filled
   [PR template](../.github/PULL_REQUEST_TEMPLATE.md).
3. Create a single-file GitHub Gist under `jscraik` with the JSON in
   `request.json`. Record its Gist ID, full revision, and the SHA-256 of the
   exact file bytes. An unlisted Gist is readable by anyone with the link.
4. Trigger the Skills SDK GitHub App pipeline through the
   [CircleCI pipeline API](https://circleci.com/docs/guides/orchestrate/triggers-overview/#trigger-a-pipeline-using-the-api).
   Use `main` for both config and checkout refs. Set `publisher_request_ref` to
   the Gist ID, revision and SHA-256 joined with colons.
5. Read `publisher-result.json` from the `cloud-publisher` job. Compare its
   `head_sha` with the GitHub draft head before reporting the result. The draft
   follows the usual PR checks and review process.

The submission file is a JSON object with these fields.

| Field | Value |
| --- | --- |
| `schema` | `skills-sdk-publisher/v1` |
| `base_sha` | Full lowercase SHA of the current GitHub `main` commit |
| `patch` | Standard base64 of `git diff --cached --binary --no-renames "$base"` |
| `scope` | Exact array of paths from `git diff --cached --name-only --no-renames -z "$base"` |
| `title` | Single-line draft title, up to 120 characters |
| `body` | Completed PR description, up to 24,000 characters |

The complete JSON body is limited to 64 KiB. Scope contains up to 200 unique
repository-relative paths. The publisher rejects `.github/workflows/` paths
at admission, including paths in nested directories. Workflow changes require
GitHub's Workflows permission. The publisher keeps only Contents and Pull
requests write access and rejects these submissions before minting a token.
Use the signed local PR route for workflow changes.

The publisher reserves `.tmp` for Dots evidence and rejects new or modified
symlink and submodule entries. Submit only content that can appear in a public
PR. Keep credentials and private source out of the request.

## Check an interrupted publication

Each equivalent request maps to the same `codex/cloud-` branch. If a job stops
after reporting that branch, read the branch and any draft on GitHub before
resubmitting. The publisher stops on an existing branch. A failed receipt can
leave a signed branch without a draft. Preserve it for inspection. If `main`
advanced, prepare a fresh patch against the new base.

## Provision the publisher

The job takes configuration and tooling from the same commit on
`jscraik/skills-sdk` `main`. Give Cloud access to trigger the GitHub App
pipeline through the CircleCI API and read the artifact. Gist creation can
use a GitHub token limited to the account's Gists write permission.
The publisher reads the pinned revision from the GitHub API without a token.

Before adding any publishing secrets, restrict the
`skills-sdk-cloud-publisher` context to the Skills SDK CircleCI project.
Set a [context expression restriction](https://circleci.com/docs/guides/security/contexts/)
that independently enforces the code and configuration refs:

```text
pipeline.trigger.type == "api"
and pipeline.config.repository.name == "jscraik/skills-sdk"
and pipeline.config.ref == "refs/heads/main"
and pipeline.config.file_path == ".circleci/config.yml"
and pipeline.git.branch == "main"
and pipeline.config.sha == pipeline.git.revision
and not job.ssh.enabled
```

Restrict writes to the publisher branch namespace to the publisher identity.
Install the dedicated GitHub App on Skills SDK only, with Contents and Pull
requests read/write permissions. Add these values to the restricted context
before using the updated publisher.

| Context variable | Value |
| --- | --- |
| `SDK_PUBLISHER_GITHUB_APP_ID` | Numeric GitHub App ID |
| `SDK_PUBLISHER_GITHUB_APP_INSTALLATION_ID` | Numeric ID of the Skills SDK installation |
| `SDK_PUBLISHER_GITHUB_APP_PRIVATE_KEY` | Full GitHub App private key in PEM format |

After admitting the request, the worker uses OpenSSL to sign an App assertion
and exchanges it for a fresh installation token scoped to Skills SDK and the
two write permissions. A failed exchange stops before signing the commit or
pushing. The worker requires the App settings even if the old
`SDK_PUBLISHER_GITHUB_TOKEN` context value is still present.

If the exchange fails, check that the App key belongs to the configured App
and that its installation still includes Skills SDK before retrying.

Supply the dedicated OpenSSH signing key as
`SDK_PUBLISHER_SIGNING_KEY`, with `SDK_PUBLISHER_SIGNING_NAME` and
`SDK_PUBLISHER_SIGNING_EMAIL` matching its registered GitHub signing identity.
The job must run without a passphrase prompt. Keep the App key and the commit
signing key in the restricted CircleCI context.

The worker applies the patch in a disposable checkout and validates the body
using the trusted template. It checks the base again before pushing, verifies
the new GitHub ref and signature, then writes and checks the protected Dots
create receipt before requesting a draft. The result records the draft and head
returned by GitHub. Verify rejected scope and receipt cases and one authorized
draft on CircleCI before enabling Cloud's end-to-end route.
