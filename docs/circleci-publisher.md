# CircleCI Cloud publisher

Cloud can submit a staged patch through a dedicated CircleCI webhook after it
has been provisioned and verified. Maintainers can also use the pipeline API.
CircleCI returns the draft PR URL and exact head SHA in `publisher-result.json`.
Keep the signed local PR workflow available during rollout.

## Submit a change

1. Start from current `main` and stage the intended files. Run the applicable
   [contributor checks](../CONTRIBUTING.md#before-commit-and-pr).
2. Build the request below with the exact base SHA and the filled
   [PR template](../.github/PULL_REQUEST_TEMPLATE.md).
3. For Cloud submission, POST `request.json` as the JSON body to the configured
   Skills SDK webhook. Keep the webhook URL and its secret out of chat, logs,
   and Git. For maintainer API submission, use the
   [Gist procedure](#submit-through-the-pipeline-api).
4. Read `publisher-result.json` from the `cloud-publisher` job using the
   credential-free path verified during [webhook setup](#bind-the-cloud-webhook).
   Compare its `head_sha` with the GitHub draft head before reporting the
   result. The draft follows the usual PR checks and review process.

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
For any unsupported request, use the
[maintainer handoff](../CONTRIBUTING.md#pull-request-receipts).
Keep all security restrictions in force. Never split a request to bypass
an admission check.

The publisher reserves `.tmp` for publisher evidence and rejects new or modified
symlink and submodule entries. Submit only content that can appear in a public
PR. Keep credentials and private source out of the request.

## Submit through the pipeline API

Create a single-file GitHub Gist under `jscraik` with the JSON in
`request.json`. Record the Gist ID, full revision, and SHA-256 of the exact file
bytes. An unlisted Gist is readable by anyone with the link.

Trigger the Skills SDK GitHub App pipeline through the
[CircleCI pipeline API](https://circleci.com/docs/guides/orchestrate/triggers-overview/#trigger-a-pipeline-using-the-api).
Use `main` for both config and checkout refs. Set `publisher_request_ref` to
the Gist ID, revision and SHA-256 joined with colons.

## Check an interrupted publication

After an ambiguous webhook response, check the CircleCI workflow and the
deterministic GitHub branch before retrying.

Each equivalent request maps to the same `codex/cloud-` branch. If a job stops
after reporting that branch, read the branch and any draft on GitHub before
resubmitting. The publisher stops on an existing branch. A failed receipt can
leave a signed branch without a draft. Preserve it for inspection. If `main`
advanced, prepare a fresh patch against the new base.

## Take a draft through review

The trusted CircleCI job issues a **create** receipt only. If the draft needs
changes, hand it to a maintainer with the
[update tooling](../CONTRIBUTING.md#pull-request-receipts). A second submission
cannot update the existing branch. Keep the draft open if the maintainer cannot
update the protected branch or verify the new head.

1. Compare the saved description, branch and signed head with the request
   and publisher result. Investigate any mismatch before requesting review.
2. Follow the [receipt procedure](../CONTRIBUTING.md#pull-request-receipts)
   before refreshing the description. After a new commit, check the signature
   again and refresh evidence for the new head.
3. Before merging, check the [merge requirements](../CONTRIBUTING.md#before-merge),
   including independent review, hosted checks, resolved findings and a passing
   update receipt. Confirm the reviewed head still matches GitHub.
4. After merge, verify the merge result on `main`. Record the PR number and
   final branch head. Use that head for cleanup, even when GitHub created a
   different merge commit.

## Retire a merged branch

From a full checkout with current `main` history, preview one or more exact
targets. Replace the example with the branch and head from the merged PR.

```sh
python3 -I -B scripts/publisher_cleanup.py codex/cloud-e4c95b3bdc8d2156925a77d6df201397@0fadf65870c89eee5537c61a94f89edd3d6202ba
```

The preview reads public GitHub data without publisher credentials. It prints
a JSON report and exits non-zero if any target is blocked. Preserve branches
without a unique merged publisher PR into `main`, with a changed head or with
an open dependent PR. Investigate incomplete responses before retrying.

Once this workflow is on trusted `main`, use the maintainer pipeline API with
`publisher_cleanup_target` set to **one** reviewed `branch@sha` value. Leave
`publisher_request_ref` empty and `publisher_preflight` false. A dedicated cleanup
request on trusted main runs the preview without repeating SDK validation.
Inspect `publisher-cleanup.json` from `preview-cleanup`.
For a rehearsal, leave `approve-cleanup` unapproved and cancel the workflow.

Only approve after checking the exact head, merge, recovery copy and absence
of active publisher work. The restricted job repeats the checks, requires
current `main`, and uses the publisher App to delete only the expected head.
The Git lease protects the head against concurrent updates. Open PR checks
are point-in-time observations. Read the final artifact and GitHub ref before
retrying any interruption. Recovery requires the publisher identity and the
saved commit. Stop further retirements by withholding approval.

## Provision the publisher

The job takes configuration and tooling from the same commit on
`jscraik/skills-sdk` `main`. The API submission route reads the pinned Gist
revision from GitHub without a token.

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

### Bind the Cloud webhook

Use the dedicated [CircleCI custom webhook](https://circleci.com/docs/guides/orchestrate/custom-webhooks/)
for the Skills SDK pipeline. Its trigger ID is
`c7678a58-95d7-4d5f-893e-f25d5187357b`. Both config and checkout refs use
`main`. Set `SDK_PUBLISHER_WEBHOOK_TRIGGER_ID` in the restricted context to
that ID. The job rejects an absent or different ID before request admission.
The webhook runs only the publisher workflow. Apart from dedicated cleanup
requests, other triggers retain normal validation, including draft PR checks.

To admit the webhook in the restricted context, replace only the first
condition in the expression above with the following expression. Substitute
the actual trigger ID for `APPROVED_WEBHOOK_ID`.

```text
(pipeline.trigger.type == "api"
 or (pipeline.trigger.type == "webhook" and pipeline.trigger.id == "APPROVED_WEBHOOK_ID"))
```

Keep the project restriction and the remaining expression conditions. Verify
that an unapproved trigger fails and that the dedicated trigger accepts a
docs-only request and returns an exact-head draft. From a fresh Cloud task
without CircleCI or GitHub credentials, use the rehearsal run to find the
`cloud-publisher` job, download `publisher-result.json`, and confirm its PR URL
and head SHA match the public GitHub draft. Record the CircleCI workflow
URL alongside the PR URL and head SHA to locate the exact publisher job.

In `skills-sdk-cloud`, set `SDK_PUBLISHER_WEBHOOK_URL` to the dedicated
trigger's credential-free HTTPS URL. Omit userinfo, the query string and
the fragment. Bind `SDK_PUBLISHER_WEBHOOK_SECRET` as an HTTP secret scoped
to the approved CircleCI host.

After republishing, start a fresh task from the published revision. Check
that both exact bindings are available and that the URL matches the approved
host and trigger. Report those checks as booleans. Submit only after all
checks pass. Construct the secret query in process through the Cloud proxy
and disable redirects.
If the webhook is replaced, update the trigger ID in the repository config,
context expression, and context variable before enabling the new trigger.
The webhook route needs no CircleCI personal API token or Gist credential in
Cloud. To disable this route, remove the webhook clause from the context
expression and remove both webhook bindings from Cloud.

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
the new GitHub ref and signature, then repeats the in-memory create
receipt check before requesting a draft. Before and after a create-only push,
the signed head must have the requested parent, branch, exact staged tree,
paths and a clean checkout. No caller can supply a receipt or checkout path.
The job uses system Git with a repository-scoped HTTP header and redirects
disabled for authenticated pushes. Python calls GitHub directly. The
preflight checks the checkout and system tools without installing packages.
The result records the draft and head
returned by GitHub. Verify rejected scope and receipt cases and one authorized
draft on CircleCI before enabling Cloud's end-to-end route.
