# Command-line interface

## Common tasks

Follow the [README quick start](../README.md#quick-start) to prepare a checkout
and run your first validation. From a prepared checkout, use this guide to
choose a command and find its inputs and expected results.

| To do this | Start here |
| --- | --- |
| Check a standalone skill or build its receipt | [`validate` and `build` commands](#existing-local-routes) |
| Understand a validation error or choose a source revision | [Exit codes](#distinguishing-usage-errors-from-typed-blockers) and [revision metadata](#revision-metadata-and-captured-content) |
| Inspect a plugin or compare it with saved validation evidence | [`validate-plugin`](#portable-plugin-inspection) |
| Check a managed plugin and its skills together | [`check-managed-plugin`](#check-managed-plugin) |
| Check a managed skill or plugin against a developer profile | [`check-developer-metadata`](#check-developer-metadata) |
| Prepare a standalone skill as a new plugin | [`normalize-plugin`](#explicit-standalone-skill-plugin-preparation) |
| Check quality with supplied evidence | [Local quality](#explicit-local-quality-workflow) or [whole-plugin quality](#whole-plugin-quality-composition) |
| Compare an existing installed copy | [`compare-copy` and maintenance](#existing-copy-maintenance-and-comparison) |
| Check PR-sweep evidence locally | [PR-sweep verification](#pr-sweep-verification) |

Use the [worked examples](#worked-examples) for complete plugin checks and
recovery paths. See the [workflow guide](workflow.md) for the evidence required
after a local check.

## Command reference

The CLI exposes these routes. Existing-copy maintenance and
`prepare-invocation` are the only routes below that permit a write to an
existing file, and each requires explicit `--apply`.
`normalize-plugin` is a separate create-only operation: it writes a new plugin
candidate at the caller's destination and refuses to replace an existing path.
The other routes below are read-only. The complete workflow for creation,
updates, external intake, registry delivery and host installation is still
in development.

```text
inventory   intake   check-local   check-quality   validate   build
review-content   eval   package   project   verify   tessl   advise-fm
compare-copy   maintain-entrypoint   prepare-invocation
validate-plugin   normalize-plugin   check-plugin-presentation
check-plugin-quality   check-developer-metadata   check-managed-plugin
```

A missing command, including `skills-sdk tessl` without a subcommand, is a
usage error: exit `2` with a diagnostic on stderr. Help requests still exit `0`.
The discovery-only routes `inventory`, `package`, `project`, `tessl prepare`
and `tessl verify` print a diagnostic and exit `3`.

Standalone `validate` and `build` limit capture to 16 MiB per file, 64 MiB
in total and 2,048 filesystem resources, including directories. When capture
detects an exceeded limit, including a file growing while being read,
`validate --json` includes a `package_resource_limit` finding in `findings`.
`build --json` returns a blocked receipt whose `blocker.code` is the code of the
first validation finding; an earlier finding can take precedence over the limit.
`SKILL.md` frontmatter rejects YAML aliases and merge keys
and is limited to 20,000 nodes and 128 composed nodes along any path, including
the root and scalar nodes. Unsupported or excessive frontmatter returns
`invalid_frontmatter`. The frontmatter rules
also apply to plugin children and to `maintain-entrypoint` validation.

### Distinguishing usage errors from typed blockers

Exit `2` alone does not show that a versioned result exists. Check stdout and
stderr separately. This example creates a disposable package named `demo-skill`
in a temporary directory outside the checkout, then runs the `validate` route
from the checkout root. The revision is a synthetic value with the required
shape; it does not identify real source history. The `pwd -P` step resolves
symlinked ancestors, such as the one in a default macOS `mktemp` path. The SDK
refuses to traverse them and reports `unreadable_package_root` and
`unreadable_skill_md` with exit `2` for an otherwise valid package. Passing the
physical path keeps that no-follow check in force:

```bash
DEMO="$(cd "$(mktemp -d)" && pwd -P)"
mkdir "$DEMO/demo-skill"
printf -- '---\nname: demo-skill\ndescription: Demonstrates validate exit codes.\n---\n\n# Demo skill\n' > "$DEMO/demo-skill/SKILL.md"
REV=0123456789abcdef0123456789abcdef01234567
export MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml"
mise exec -- uv run --frozen skills-sdk validate --json --robot
mise exec -- uv run --frozen skills-sdk validate "$DEMO/demo-skill" --source-revision abc123 --json --robot
mise exec -- uv run --frozen skills-sdk validate "$DEMO/demo-skill" --source-revision "$REV" --json --robot
```

- The first command omits the required `package_root`. `argparse` rejects it with
  exit `2`, empty stdout, and a usage text plus an `error:` line on stderr. No
  JSON exists, so a caller that parses stdout loses the diagnostic. Recover by
  correcting the invocation, using `--help` for the accepted arguments.
- The second command is well formed, so it reaches the validator. It exits `2`
  with empty stderr and a parseable `skill-package-validation/v1` result on
  stdout with `"status": "blocked"` and the finding `invalid_source_revision`
  for the short revision `abc123`.
  Valid JSON and exit `2` still mean the operation was rejected. Read the
  `findings` codes, fix the cause, and run again.
- The third command supplies the 40-character lowercase `$REV`. It exits `0`
  with `"status": "pass"` and no findings. Here `mutation_performed` is `false`.
  The pass shows only that the revision has a valid shape and the package is
  structurally valid. `$REV` is synthetic, not authenticated provenance.

Observed on disposable synthetic inputs, the package files kept identical
SHA-256 digests across all three runs. Argparse wording can change, and other
routes can format diagnostics differently, so branch on the exit status first.
Then parse stdout only when the invocation reached a service, and check its
`schema_version` and `status`. Never run skill or plugin content to diagnose a
result.

#### Build receipt examples

Reuse `$DEMO` and `$REV` from the example above. The commands below exercise
the successful build, revision blockers and a readable directory without an
entrypoint.

```bash
mkdir "$DEMO/missing-entrypoint"
mise exec -- uv run --frozen skills-sdk build "$DEMO/demo-skill" --source-revision "$REV" --json --robot
mise exec -- uv run --frozen skills-sdk build "$DEMO/demo-skill" --source-revision abc123 --json --robot
mise exec -- uv run --frozen skills-sdk build "$DEMO/demo-skill" --json --robot
mise exec -- uv run --frozen skills-sdk build "$DEMO/missing-entrypoint" --source-revision "$REV" --json --robot
```

| Input | Exit | What to read in the `package-receipt/v2` |
| --- | --- | --- |
| Valid skill and revision | 0 | `status: built`. The receipt and manifest agree on the candidate, `included_files` contains `SKILL.md`, and `package_digest` hashes the canonical manifest. |
| Short revision `abc123` or omitted `--source-revision` | 2 | `status: blocked`, `blocker.code: invalid_source_revision`, and `candidate: null`. |
| Readable empty directory and valid revision | 2 | `status: blocked`, `blocker.code: missing_skill_md`, and a candidate is present. `manifest` and `package_digest` are null. |

All four invocations return `mutation_performed: false`. Repeat the successful
command with the same package contents and revision to compare
`package_digest`. Receipt timestamps can differ. If you omit the required
package directory, the CLI returns exit 2 and a usage error on stderr before
producing a receipt.

Read `status` even when two builds return the same `receipt_id`. For
example, adding `--require-file absent.md` to a successful build of the
same candidate keeps the ID. If the file is missing, the build exits
with code 2 and reports `blocker.code: required_file_missing`. Both
`manifest` and `package_digest` are null. Keep the policy options with
each result so you can tell which requirements the build checked.

### Whole-plugin quality composition

For a local update, add `--baseline-root PRIOR_PLUGIN` to the command below.
Use `plugin-quality-request/v4` with the full prior `validate-plugin` JSON
captured with `--require-version --require-description` and its source revision
in `baseline`. Give every child update intent and its prior skill candidate
in `update_baseline`. Keep the current and prior trees in separate
directories throughout the check. Two paths to the same directory block
with `plugin_quality_baseline_mismatch`, even with different revision pins.
Missing or changed evidence blocks the update. Earlier versions reject this option.

The local archive-source repair accepts `plugin-quality-request/v3` with
`archive-source-snapshot/v1` and `local-check-request/v4` children through the
same `check-plugin-quality` entrypoint. It represents a user-supplied recovery
archive with unknown upstream release metadata. It does not retrieve, install
or execute that archive. Caller-supplied checks remain assertions; missing
admission, quality or presentation evidence still blocks. The new result is
`plugin-quality/v3`; malformed requests retain the generic blocked convention.
This local repair is not yet delivery or release acceptance evidence.

The local saved-release candidate also accepts an explicit
`plugin-quality-request/v2` file through this command. It carries one
`source_snapshot` and `local-check-request/v3` child requests with
`skill-package-intake-context/v2` provenance. Output is `plugin-quality/v2`;
the source must agree with a fresh whole-plugin capture before child checks.
An unconfirmed provenance or rights check still blocks intake. This is source
representation and local consistency, not remote authentication or release
permission. The older request family retains its repository-only semantics.
See [saved-release source contracts](api.md#saved-release-source-candidate) for
fields, limitations and the standalone CLI boundary.

Issue #92: PR #93 merged at `93526d6`:
`skills-sdk check-plugin-quality ./my-plugin --request ./request.json --assessments ./assessments.json --presentation-request ./presentation.json --json --robot`.
Keep all three inputs outside plugin source as bounded no-follow JSON. The
`--assessments` bundle may reach 32 MiB; the other inputs keep the shared 1 MiB limit. Exit `0`
means every child and the presentation check passed on unchanged source; `2`
returns a typed blocker. Malformed input can return a generic v1 blocker.
The route is read-only and its pass
is not release, execution or installation clearance. Raster inspection requires
the SDK `images` extra; an unavailable decoder blocks presentation. See the
[API profile](api.md#whole-plugin-quality-composition).

### Plugin presentation assessment

Accepted PR #60 provides the bounded S2 presentation assessment through
`skills-sdk check-plugin-presentation ./my-plugin --source-revision '<40-lowercase-hex>' --request ./request.json --json --robot`.
Keep the request outside plugin source. It must be regular no-follow JSON bounded
to one MiB; duplicate members, malformed input and symlinks block. Exit `0` means
offline assessment pass; `2` returns typed `plugin-presentation-check/v1` blockers.
Human output states the limitation; `--robot` is prompt-free, not authority.

The [API profile](api.md#plugin-presentation-assessment) defines image limits,
approval coverage and optional onboarding references. `skills-sdk[images]` adds
raster decoding; missing support blocks raster inspection while base help and
bounded SVG remain available. Retained approval is invalid after byte/mode drift.
Corrected inputs need fresh affected checks. A pass is not release, archive,
independent rights/visual review, installation or display clearance. Existing
`validate-plugin` and standalone commands retain their meanings.

See the [stale approval and renewal example](#worked-example-matching-request-stale-approval-and-renewal).

### Check managed plugin

Use the installed command to inspect one plugin and all its skills. Supply
the approved developer profile and categories from the brief. The command
records the full lowercase revision you supply without verifying its history.

```bash
skills-sdk check-managed-plugin ./my-plugin --source-revision "$SOURCE_REVISION" \
  --author "Example Publisher" --email "team@example.com" \
  --url "https://example.com" --category "Developer Tools" --json --robot
```

By default `--category` applies to the plugin and every skill. For different
categories, keep the plugin category and add `--skill-category` once per skill.
For a plugin containing `skills/build` and `skills/plan`, append
`--skill-category skills/build "Developer Tools" --skill-category skills/plan Productivity`.
Missing, extra or duplicate paths prevent a pass. Use direct skill directories.

The command inspects a private snapshot, rejects source drift and never
executes the candidate. It prints one [version 1 JSON report](api.md#managed-plugin-inspection)
on stdout by default. Check the candidate and `mode_manifest_sha256` against
the expected source before using the results. If a report would expose a
credential-like value or path, inspection returns
`invalid_profile_or_unsafe_capture` without that evidence.

| Result | What to record |
| --- | --- |
| Exit 0 with `status: pass` | All mechanical checks passed, including any requested copy comparison. |
| Exit 2 with `status: blocked` | Retain the findings. Check `error` and look for missing rows or skills. |
| Exit 2 without a report | Check the arguments. A usage error gives no candidate verdict. |

Read `mechanical` for rows 1–4 and 8–11 of the
[managed checklist](../gitbook/skills-sdk-sop-library/author/check-package.md#managed-plugin-checklist).
A pass requires row 4 to cover exactly the children in row 1. A blocked
report may show extra requested paths in row 4. A missing row is unassessed.
For `expected_category_required`, supply the omitted skill's approved category
and rerun. Use `reference_words` to review stated sizes. A null count means the
file could not be decoded as UTF-8. The `outstanding` items still need evidence
for icon approval, quality, disclosure, archive closure, rights and reading
notes. The report always leaves `staging_ready` false. Record the SOP status
separately. A candidate with any row still to run remains a draft.

Add `--delivered-root ./copy` to compare a separate directory, including
file contents, empty directories and permission modes. A difference in root
permissions sets `delivery.root_mode_changed` to true and blocks the report.
Inspection excludes root `.git` metadata in both trees. For
`delivered_copy_is_source`, supply the copy you
received. Missing, unexpected, changed or unreadable entries
block the report. A match cannot establish installation, discovery or activation.

### Check developer metadata

Run `check-developer-metadata` on a package directory when your release policy
requires specific author or publisher details. Supply the expected values from
the approved profile and the category chosen for the package:

```bash
mise exec -- uv run --frozen skills-sdk check-developer-metadata ./example-plugin \
  --format openai-plugin --author "Example Publisher" --email "team@example.com" \
  --url "https://example.com" --category "Developer Tools"
```

| Format | Fields checked |
| --- | --- |
| `skill` | `metadata.author`, `metadata.email`, `metadata.url` and `metadata.category` in `SKILL.md`. These are keys chosen for the local profile. |
| `agent-plugin` | `author.name`, `author.email` and `author.url` in root `plugin.json`. The portable format has no category field. |
| `openai-plugin` | The author fields, plus `developerName`, `websiteURL` and `category` in the effective OpenAI interface. |

For `openai-plugin`, a portable manifest supplies the author. Its
`extensions.com.openai.interface` supplies listing fields when the inline
extension exists. Otherwise the check uses the compatibility manifest at
`.codex-plugin/plugin.json`. A Codex-only package supplies both sets of fields
in that file. Select the expected category independently of the fields you are
checking. Check each managed bundled skill separately with `--format skill`
and its own approved category. Keep upstream attribution in adapted packages.

With `--format openai-plugin`, the check compares `--author` and `--url` with
both the manifest author and the listing developer. The `--email` option checks
the manifest author email. When stored names or websites differ between the
two roles, the shared profile cannot match both. The command exits `2`.
Record that result as blocked.

If the approved values differ between roles, compare each role's stored
fields against its own approved values and record the results separately.
Do this even if the command exits `0`. Both roles can store the same values
and match the shared profile even when one role has different approved
values. Include the approved category with the listing result and preserve
the original author fields in the manifest.

Exit `0` confirms the applicable fields match. Exit `2` reports missing or
mismatched fields, an invalid profile, or unreadable metadata. The check reads
up to one MiB per metadata file and makes no package changes. Run the normal
structural validation separately and verify saved listing fields on the host
when an authorised listing exists.

### Portable plugin inspection

Use `skills-sdk validate-plugin ./my-plugin --source-revision "<40-lowercase-hex>" --json --robot`
to inspect root `plugin.json` and bind the complete captured package. Add
`--require-version` and `--require-description` for those explicit SDK metadata
policies. Base-format optionality is preserved without those flags. Exit `0`
means structural pass, `2` means a typed blocked result. Both emit
`plugin-package-validation/v1`; human output labels the release limitation and
retains per-skill findings. No execution, admission, wrapping, publication or
installation occurs. MCP transport validity and artwork approval are not proved.
See [the API boundary](api.md#portable-plugin-validation) for capture limits and
[delivery state](projects/sdk-workflow/tasks.md) for subsequent workflow slices.
Portable plugin inspection was accepted in PR #52. Existing `validate` and `build` remain
standalone-skill commands; they do not auto-detect plugins.

Add `--verify-evidence FILE` to `validate-plugin` to verify a supplied envelope.
Keep the evidence file outside the plugin source root to avoid self-inclusion
and a changed candidate. Supply the same source revision and explicit
`--require-version` / `--require-description` flags used for the original capture; the CLI
compares the supplied envelope with a fresh capture of the actual plugin root
through `verify_plugin_package_validation`. Evidence must be a regular no-follow
JSON file of at most 16 MiB. Duplicate members, malformed JSON, invalid or stale
evidence, mismatches and unreadable source return typed blocked output with exit
`2`. A matching structural result uses the existing output and exit conventions,
and known special evidence files are rejected before opening the leaf. Post-open
type and drift checks remain; this is not an atomic filesystem snapshot.
Verification is not permission or release approval. Settings values are not echoed. Explicit
metadata-policy flags remain in blocked output, including evidence read, JSON
and mismatch failures. Corrected evidence retains the same requested policy.
The default validation route without this option is unchanged. Structural
verification does not establish matched evaluation, execution permission or
release readiness.

See the [evidence matching and drift example](#worked-example-evidence-match-reformat-source-drift-permission-drift-and-recovery).

### Explicit standalone-skill plugin preparation

Use `normalize-plugin` only when the caller explicitly wants to preserve a
standalone skill and create a separate managed-plugin candidate:

```bash
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk normalize-plugin ./skills/example ./example-plugin --context ./intake-context.json --plugin-name example-plugin --plugin-version 1.0.0 --plugin-description "A concise description of the plugin." --json --robot
```

The command requires a bounded, regular no-follow
`skill-package-intake-context/v1` JSON file (at most one MiB) whose provenance,
ownership, rights and continuity checks admit the source. Metadata is supplied
explicitly by the caller and validated against
`plugin-normalization-metadata/v1`. The command copies the standalone skill beneath
`skills/<skill-name>/`, writes a canonical root `plugin.json`, and freshly
validates the complete plugin. It never edits the input, follows unsafe paths,
or overwrites an existing destination. A partial write is reported with
`candidate_created` so the caller can inspect and correct the destination
before retrying. The destination parent must already exist; the example uses
the current directory as that parent.
The canonical manifest must fit one MiB after UTF-8 encoding and JSON escaping.
Unsupported or unsafe source capture returns
`standalone_source_capture_blocked`. The complete output must also fit capture
bounds after adding its manifest and wrapper; a pre-write capacity rejection
returns `standalone_source_capacity_exceeded` with `candidate_created: false`.
Destination symlink loops return typed `candidate_normalization_failed`
output, not a traceback. Directory-identity checks also reject source-contained
parents through different case spellings before creating output. An observed difference from admitted or
pre-copy source evidence returns `source_changed`. Correct the responsible source or metadata and
retry into a fresh destination, retaining previous failures. Changed candidates
require fresh intake and downstream evidence.

With `--json`, a completed service call emits `plugin-normalization/v1`.
Exit `0` means a separate candidate was prepared and whole-plugin structural
validation passed; exit `2` means a typed blocker. Malformed or unreadable
context and invalid metadata are rejected before a versioned receipt is created.
A prepared receipt
retains the standalone intake result and binds the sole plugin child to that
candidate. Caller-supplied provenance, ownership and rights assertions are not
independently authenticated. The receipt always sets `release_ready` to
`false`: preparation is not semantic accuracy, presentation or rights approval,
archive creation, publication, installation, or runtime verification. This
route does not update an existing plugin against a baseline; updates retain a
known baseline and require a separate update workflow.

See the [rights refusal and destination recovery example](#worked-example-rights-refusal-occupied-destination-and-recovery).

### Existing local routes

Use `mise exec -- uv run --frozen skills-sdk "<route>" --help` for a short route description. The
`intake`, `check-local`, `validate`, `build`, `review-content`, `eval scenario-quality`, `eval scorer-quality`,
`eval scorer-calibration`, `eval scenario-coverage`, and `eval selected-case`
are implemented local commands:

```bash
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk intake ./skills/example --context ./intake-context.json --json --robot
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk check-local ./skills/example --context ./intake-context.json --scenario-set active-v2 --json --robot
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk validate ./skills/example --source-revision "<40-lowercase-hex>" --json --robot
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk build ./skills/example --source-revision "<40-lowercase-hex>" --json --robot
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk review-content ./skills/example --source-revision "<40-lowercase-hex>" --assessment ./assessment.json --json --robot
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk eval scenario-quality ./skills/example --source-revision "<40-lowercase-hex>" --json --robot
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk eval scenario-quality ./skills/example --source-revision "<40-lowercase-hex>" --scenario-set active-v2 --contract-version v2 --json --robot
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk eval scorer-quality ./skills/example --source-revision "<40-lowercase-hex>" --json --robot
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk eval scorer-calibration ./skills/example --source-revision "<40-lowercase-hex>" --json --robot
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk eval selected-case ./skills/example --source-revision "<40-lowercase-hex>" --case happy-diff --mode release --host-input ./host-input.json --json --robot
```

### Revision metadata and captured content

`--source-revision` is caller-supplied metadata. The validator checks only its
shape: 40 lowercase hexadecimal characters. The SDK does not read Git history
and does not prove that the inspected bytes are the contents of that commit.
The candidate's `content_sha256` is the digest of the package bytes captured
from the directory. Editing a file changes `content_sha256`, while the same
`--source-revision` value is carried unchanged. A malformed revision such as
uppercase or short hexadecimal returns `invalid_source_revision` with exit `2`
and no candidate. Callers must establish provenance and source-to-revision
agreement independently. A structural pass is not semantic review, execution
approval or release authority. See [the API contract](api.md) for the
candidate model.

## Explicit local quality workflow

`skills-sdk check-quality '<package>' --request '<request.json>' --assessment '<assessment.json>' --json --robot`
composes the additive `local-check/v2` workflow. Its `local-check-request/v2`
input declares `create`, `update` or `external-check` intent, the exact candidate,
intake context, applicable file/reference policy, claim coverage plan and content
review lane. Update intent also requires a same-package baseline identity and
`--baseline-root '<baseline>'`; the service observes that source rather than
trusting the declaration. A no-op update is valid. These intents select checks,
not source authoring, copying or installation.

The ordered stages are baseline capture for updates, intake, selected-policy
validation, scenario coverage, scorer quality, held-out scorer artifact
assessment and content review. The first failed stage, non-admit intake,
incomplete coverage or changed candidate stops downstream work. An audit with
owned coverage gaps still blocks this composition. Final captures recheck both
the candidate and any update baseline. Correct the input and rerun for fresh
evidence; earlier stage receipts remain visible in a blocked result.

Exit `0` means `local_checks_passed`; exit `2` returns a versioned blocked
envelope, including unreadable, duplicate-member or symlinked JSON inputs.
Request reads have a one-MiB budget and assessment reads have an eight-MiB
budget. The CLI supports supplied content assessments only; an observed lane
requires the public API's explicitly supplied trusted callback, otherwise it
blocks. It never imports an arbitrary adapter from a file or module name.
`--robot` remains a non-interactive no-op.

`promotion_authorized` and `evaluation_executed` remain `false`. Scorer checks
assess supplied artifacts, not live judge execution or fresh calibration.
Supplied content review is not semantic review execution or accuracy proof.
The observed API lane retains its separate callback receipt; caller-owned
callback side effects cannot be claimed absent from its invocation receipt.
Security, executed evaluations, matched local/cloud improvement, registry
publication and runtime installation remain separate incomplete lanes.

## Optional Apple FM advisory

`skills-sdk advise-fm --request advisory-request.json --json` runs a separate
Apple on-device advisory on explicit candidate-bound source snapshots. It emits
an `fm-advisory/v1` JSON result; omit `--json` for a text summary.
`--timeout-seconds` accepts a value greater than zero and at most 30.

Exit `0` means a completed advisory or a skip for missing required context;
findings and no findings both use `0`. Exit `2` means invalid input, execution
failure, timeout or invalid model output. Exit `3` means an unsupported host,
missing FM executable or configured custom provider. These statuses never grant
or deny SDK acceptance. See the [FM advisory guide](fm-advisory.md) for request
construction, evidence boundaries and limits. Required context missing from the
request skips generation; no validation or release route calls FM automatically.

## Supplied content-review evidence

`mise exec -- uv run --frozen skills-sdk review-content '<package>' --source-revision '<revision>' --assessment '<assessment.json>' --json`
binds supplied reviewer metadata to the current candidate and its captured
source files. It reads a bounded regular assessment file without following
symlinks. Exit `0` means the supplied assessment is valid, complete for the
actual file inventory and contains only clear dispositions; exit `2` returns
a typed blocker for invalid inputs, stale evidence, findings or gaps.
This command does not perform semantic review, execute a judge, contact a
provider or authorise promotion. A passing result is not accuracy proof.

The `intake`, `validate`, and `build` routes accept repeatable
`--require-file references/README.md` and opt-in `--check-reference-content`.
Required paths must be unique portable package-relative paths. Textual references
must be nonempty UTF-8, ignoring a leading BOM; JSON and YAML must parse.
Textual references larger than eight MiB return `reference_content_limit`
before decoding or parsing. Binary resources are not text
requirements. These flags do not establish semantic accuracy or review execution.
YAML references also return `reference_content_limit` above 128 nested
collections or 100,000 incremental parser events. This is a work budget, not
a wall-clock timeout.
Neither policy is required by default. The existing `check-local/v1` composition
does not expose these flags; do not infer full package-quality coverage from it.

### Worked example: required reference recovery

From the SDK checkout root, first export
`MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml"`.
With those variables set, run `mise install python uv ruff vale` and then
`mise exec -- uv sync --frozen`, and only then run the example. The script creates a disposable synthetic package under the physical temporary
path, so it also works on macOS.
The revision is a concrete 40-character lowercase hexadecimal value. The script
never executes package content; `inventory` hashes the package files before and
after each validation call.

```bash
WORK="$(cd "$(mktemp -d)" && pwd -P)"
PKG="$WORK/sample-skill"
REV=0123456789abcdef0123456789abcdef01234567
mkdir -p "$PKG/references"
cat > "$PKG/SKILL.md" <<'EOF'
---
name: sample-skill
description: Use when checking a disposable example of required reference validation.
---

# Sample skill

Read `references/README.md` for the sample notes.
EOF
inventory() {
  (
    cd "$PKG" || exit 1
    find . -type f -exec shasum -a 256 {} + >"$WORK/inventory.raw" || exit 1
    [ -s "$WORK/inventory.raw" ] || exit 1
    sort "$WORK/inventory.raw" >"$WORK/inventory.sorted" || exit 1
    shasum -a 256 <"$WORK/inventory.sorted"
  )
}
run() {
  label="$1"; shift
  before="$(inventory)" || { echo "$label INVENTORY FAILED"; return 1; }
  mise exec -- uv run --frozen skills-sdk validate "$PKG" --source-revision "$REV" \
    --require-file references/README.md "$@" --json >"$WORK/$label.out" 2>"$WORK/$label.err"
  echo "$label exit=$?"
  after="$(inventory)" || { echo "$label INVENTORY FAILED"; return 1; }
  [ "$before" = "$after" ] && echo "$label input unchanged" || echo "$label INPUT CHANGED"
}
run missing
: > "$PKG/references/README.md"
run empty --check-reference-content
printf '# Sample notes\n\nThese notes are intentionally short.\n' > "$PKG/references/README.md"
run corrected --check-reference-content
```

The observed output of exactly these commands was:

```text
missing exit=2
missing input unchanged
empty exit=2
empty input unchanged
corrected exit=0
corrected input unchanged
```

Each `$WORK/<label>.err` file was empty. Each `$WORK/<label>.out` file holds one
`skill-package-validation/v1` result:

| Step | Exit | Status | Finding code | Meaning |
| --- | --- | --- | --- | --- |
| `missing` | `2` | `blocked` | `required_file_missing` | The selected policy requires `references/README.md`, and no readable regular file exists there. |
| `empty` | `2` | `blocked` | `empty_reference` | The file now exists, and `--check-reference-content` rejects it because a textual reference must contain content. The flag checks captured files under `references/` with a supported textual suffix (Markdown, `.txt`, `.json`, `.yaml`, `.yml`), so another malformed JSON or YAML reference would also block. Other suffixes, such as `.toml` or `.png`, are not content-checked. |
| `corrected` | `0` | `pass` | none | The same selected policy accepts the nonempty UTF-8 reference. |

Without `--check-reference-content`, the empty file would satisfy the
`--require-file` presence check. Creating the empty file and then the nonempty
file are the author's own repairs between calls. The unchanged inventory before
and after each call shows that the paths and bytes of regular files did not
change; it does not cover permissions, timestamps, symlinks or other metadata,
so a `chmod` alone leaves it unchanged. Each result also carries
`mutation_performed`. The inventory runs each stage
as its own checked step, writes to files under `$WORK` rather than a pipeline,
and sorts plain text lines, so it needs no `sort -z` option. If any stage fails
or finds no files, the script prints `INVENTORY FAILED` and never claims the
input is unchanged. Both flags are opt-in. A pass
shows that the required file exists and, with the content flag, that each
supported textual reference under `references/` is nonempty UTF-8 and, for JSON
and YAML, parses. It also means the ordinary `validate` checks
passed, including the package root, safe capture, frontmatter and identity, so
a valid `references/README.md` beside a `SKILL.md` without frontmatter still
returns exit `2` with `invalid_frontmatter`. A pass does not establish semantic
accuracy, review execution, publication or release clearance.

The CLI is non-interactive. See the [command reference](#command-reference)
for the operations that create or change files. For an invocation that reaches
a service, exit `0` means intake
normalized with an `admit` decision,
validation passed, a receipt was built, or a scenario/scorer assessment
passed. Exit `2` means a structured blocker, blocked receipt, or
normalized non-admit intake decision was returned. Intake decision blocker
codes remain visible in both JSON and human output. Malformed invocations are
rejected by `argparse` with exit `2` before a versioned result exists.
`intake` reads a `skill-package-intake-context/v1` JSON file and returns
`skill-package-intake/v1`; `validate` returns `skill-package-validation/v1`; a successful `build` returns
a candidate-bound `package-receipt/v2` whose digest covers the canonical
manifest, without writing into the package. The generic parser continues to
accept `package-receipt/v1` for compatibility. A blocked build may have
`candidate: null` when the source identity cannot be resolved.
`check-local` composes intake, package validation, an explicit ten-case v2
scenario set, scorer-quality declarations, and held-out scorer calibration in
that order. It stops at the first non-admit decision, blocked receipt, or
candidate-identity change. Its `local-check/v1` JSON envelope carries each
stage's existing versioned receipt, the candidate, and the blocked stage;
validate it with `SchemaRegistry().validate("local-check.v1", payload)`.
If safe descriptor-relative context reads are unavailable, it returns exit
`2` with a `blocked` envelope, `blocked_stage: context`, no stages, and the
same typed `unsupported_context_read` blocker used by `intake`. Exit `0` means only
`local_checks_passed`. `promotion_authorized` is always `false`: this command
does not execute scenarios or a judge, admit a package, publish to Tessl, or
install a runtime copy. Correct the input and rerun to obtain a fresh
candidate-bound result. The context must carry truthful source, owner, rights,
and check evidence; a synthetic context cannot prove real provenance.
Human output retains the blocked intake decision and blocker codes, or the
blocked check's finding codes and messages, as well as the stage status.
`--json` emits the versioned contract for individual routes. `--robot` is an accepted no-op that
reserves the prompt-free automation contract. Discovery-only reserved routes
(`inventory`, `package`, `project`, `tessl prepare`, `tessl verify`) parse and
then exit `3` with a `discovery-only:` stderr message. They do not perform the
named lifecycle work and must not be treated as success. The machine-readable
capability table lives in `skills_sdk.cli.routes.ROUTE_CAPABILITIES`; every
argparse route must appear there. Other routes remain stable discovery
boundaries while their deeper implementations are built in separate,
candidate-bound lanes:

- `inventory` is read-only source-inventory intent and currently discovery-only.
- `eval scenario-quality` performs read-only package-local definition checks.
  Its default v1 contract retains the 5/8/10 release-set policy. Explicit
  `--contract-version v2 --scenario-set <id>` selects exactly ten active cases
  without loading historical Markdown fixtures or executing cases.
- `eval scenario-coverage "<package>" --source-revision "<revision>"
  --scenario-set "<id>" --coverage-plan ./plan.json --json` audits declared
  claims against the checked ten-case active set. The bounded host-supplied
  plan is read without following symlinks. Malformed or stale plans block with
  exit `2`; a complete declared map exits `0`, including maps retaining owned
  gaps. Inspect `coverage_complete` and `open_gap_ids`; exit `0` is not release
  clearance, semantic accuracy, case execution, or proof of a complete claim
  inventory. The versioned result is `scenario-coverage/v1`.
- `eval scorer-quality` checks the candidate's `references/evals.yaml`
  `scorer_quality` declaration, including six probe types, judge parameters,
  rationale-audit samples, segmentation, and strict field types. It emits a
  `scorer-quality/v1` receipt; declared probes are not executed calibration.
- `eval scorer-calibration` checks the candidate's held-out
  `references/scorer-calibration/manifest.json`, JSONL examples, and matching
  raw scorer artifacts. It enforces threshold consistency, minimum positive
  and negative coverage, false-positive and false-negative limits, and scorer
  identity agreement with the valid declaration. It emits a
  `scorer-calibration/v1` receipt. The SDK reads supplied artifacts but neither
  runs a judge nor proves their external provenance.
- `eval observed-calibration` invokes numeric judge callbacks for every held-out
  probe and declared trial. The CLI requires `--adapter-mode supplied-offline`:
  its text outputs and numeric verdicts are supplied fixtures, not fresh model
  results. Use `skills-sdk eval observed-calibration ./skills/example
  --source-revision "<40-lowercase-hex>" --host-input ./calibration.json
  --adapter-mode supplied-offline --json --robot`. The bounded no-follow input
  has exactly `plan` and `executions` members. Each execution has `case_id`,
  `mode`, `request`, `input_payload`, `safety_evidence`, `provider`, and `judge`.
  The provider has `descriptor`, `output_text`, and `evidence_refs`; the judge
  has `identity`, `parameters`, and a `verdict` containing `evidence` and `score`.
  The plan freezes candidate, scorer, judge, parameters, policy, assertion digest,
  and ordered probe IDs, output digests and expected labels. Labels remain in
  the harness, outside the delegate input. The `observed-calibration/v1` result
  records invocation count and ordered outcomes; incomplete, drifted or unsafe
  batches block. Exit codes are `0` for pass and `2` for blocked. Neither outcome
  proves external authenticity or authorises promotion. See the maintained
  [installed calibration proof](../tests/installed_observed_calibration_smoke.py)
  for a complete synthetic input and accepted/rejected/recovery example.
  In the accepted PR #55 lifetime repair, repeated trials allocate fresh controlled
  provider/judge instances after plan validation. No extra JSON fields are
  required; this does not clone live adapters or turn fixture scores into
  external model evidence.
- `eval selected-case` loads one declared case for the requested mode, runs a
  caller-supplied bounded text adapter, validates separately supplied semantic
  assertion evidence against the candidate, case, provider, and output digest,
  and emits an `evaluation-receipt/v2`. The host-input JSON contains
  `request`, `input_payload`, `safety_evidence`, optional `adapter`, and optional
  `assertion_evidence` members. `assertion_evidence` is a
  `selected-case-judge-evidence/v1` artifact that binds the complete semantic
  assertion contract, candidate, scenario set, case, provider output, judge
  adapter, and judge-result digest. Its `evidence_refs` must include the
  host-supplied `judge-results/<judge_result_sha256>` path; the SDK does not
  create that artifact. Omitting the adapter or assertion evidence
  produces a typed blocker. This route does not discover provider executables,
  read credentials, select a model or profile, or establish live-model truth.
  Semantic signals must carry portable evidence references; the command does
  not infer them from keywords. Deterministic `contains`, `not_contains`, and
  `must_not` assertions are evaluated against the private supplied output.
  This JSON CLI route is controlled supplied-output proof. Host-injected
  provider-then-judge execution uses the Python
  `execute_selected_case_with_judge` API; JSON input does not import arbitrary
  provider or judge executables.
  `safety_evidence` is `pre-execution-safety-evidence/v1`: actual built package,
  supplied safety-review receipt, completed SDK static screening, and the six
  explicit capability-review outcomes. The safety receipt must retain the
  canonical screening and checklist digests. Before adapter access, the SDK
  recaptures the source and requires the supplied screening to match it. Missing,
  contradictory, future, stale, or incomplete evidence blocks execution; receipt
  IDs alone do not clear this gate. Review freshness defaults to one hour.
  Static indicators and supplied review metadata do not establish scanner
  execution, reviewer authenticity, or comprehensive security clearance.
- `package` names a reserved local contract lane and does not execute.
- `project` names runtime projection intent; parsing it does not prove
  installed behavior.
- `tessl prepare` and `tessl verify` name preparation and verification only;
  neither publishes or changes registry state.

The intended managed installation source is an exact SDK-checked plugin version
through a verified registry route, initially Jamie's private Tessl `jscraik`
workspace, not Foundry or Agent-Skills files. The
[registry-independent target](workflow.md#registry-transition) does not add a
replacement-registry endpoint flag or turn the existing `tessl` discovery routes
into generic registry clients. No current CLI route publishes, reads back, or
installs such a version. Only
Jamie chooses a public release. Origin-verified OpenAI-provided plugins and
OpenAI system skills keep their provider-managed loading and installation
routes. That route exemption does not waive applicable SDK checks or evidence
when those packages separately enter an SDK workflow.

Run `bash scripts/validate-repository.sh` for the repository's complete local
schema, lint, test, build, and diff checks. Do not pass credentials or machine
paths through portable receipt contracts; host paths belong only in explicit
local adapter arguments.

## Matched evaluation

These bounded S4 commands were accepted in PR #53. They use supplied evidence or
explicit supplied-offline callbacks, not discovered live model adapters.
Use the [API contract](api.md#matched-whole-plugin-evaluation) for the
full-plugin, ten-case, child calibration, safety and budget requirements.

```bash
skills-sdk eval matched-assessment --input ./assessment.json --json --robot
skills-sdk eval matched-handoff --input ./handoff.json --json --robot
skills-sdk eval matched-calibration --input ./calibration.json --adapter-mode supplied-offline --json --robot
skills-sdk eval matched-local --input ./local.json --adapter-mode supplied-offline --json --robot
skills-sdk eval matched-cloud --input ./cloud.json --adapter-mode supplied-offline --json --robot
skills-sdk eval matched-regression --input ./regression.json --adapter-mode supplied-offline --json --robot
skills-sdk eval matched-cloud-regression --input ./cloud-regression.json --adapter-mode supplied-offline --json --robot
```

Use the pinned `mise exec -- uv run --frozen skills-sdk` command prefix when
working from this repository. Input JSON is external host input, not a plugin
manifest; keep it outside the plugin source tree. The shared reader applies
no-follow input checks with a 16 MiB matched-input limit and rejects duplicate
members or malformed JSON. The larger matched allowance holds repeated complete
plugin and calibration evidence; existing intake and calibration limits are unchanged.

All five supplied-offline execution routes honour the provider descriptor's
`complete` or `stream` mode. Stream fixtures deliver the supplied `output_text`
as bounded Unicode-safe chunks followed by terminal evidence; they do not
accept arbitrary event scripts or contact a provider. Existing provider-call
byte, event, timeout and cleanup limits still apply. Invalid modes return a
typed blocked receipt; corrected inputs can be retried without changing source.
For local, cloud and regression lanes, every descriptor must match the plan's
explicit `generator_mode`; mixing complete and stream variants cannot produce
a completed matched comparison. Supplied calibration retains its separate
contract and does not gain a matched-lane mode field.

- `matched-assessment` requires exactly `plan`, `lane`, `baseline` and
  `candidate`; it assesses supplied paired judgments without execution.
- `matched-handoff` requires exactly `local` and `cloud_plan`; readiness binds
  a qualified local candidate to the cloud baseline without authorising spend.
- `matched-calibration` requires exactly `plan`, `rubric` and `executions`;
  the ordered probe callbacks return supplied dimensional judgments.
  The PR #55 lifetime repair allocates a fresh controlled pair for each
  declared trial, with unchanged JSON input shape and receipt schemas.
- `matched-local` requires exactly `plan`, `calibrations` and `executions`.
  `calibrations` contains both child-target bundles; `executions` contains
  exactly ten baseline/candidate pairs with explicit private plugin context
  and safety inputs.
- `matched-cloud` replaces `plan` with `handoff` while retaining both bundles
  and the complete execution batch.
- Both regression routes require `initial`, `assignments`, `plan`,
  `calibrations` and `executions`. Assignments identify failed-case owners;
  a complete rerun and unchanged source are required for closure. All candidate
  contexts must use the same absolute plugin root; distinct copies block even
  with matching initial captures. Equivalent relative paths remain accepted.
  Baseline calibration commitments remain frozen; candidate calibration can be
  rebound after a correction. A different passing baseline bundle still blocks
  recovery because it changes the retained experiment controls.

### Explicit profile inputs

PR #56 accepted these supplied-offline inputs. They do not discover a live
provider or establish external settings application, model quality or authority.

The local, cloud and regression execution inputs may additionally contain
`profiles`, with exactly `generator` and `judge`. Both select the same logical
lane name: `oss-local.config.toml` or `oss-cloud.config.toml`. Without this
member, the field sets above remain unchanged. `matched-calibration` accepts
`profiles` together with `profile_plan`, the matched plan defining the selected
lane's identities and settings. Its separate `plan` still owns held-out probes
and calibration policy. Profile wrapping preserves fresh capabilities for every
probe and trial; reused capabilities and mismatched fixture settings block.

Each role contains exactly `name`, `profile_toml`, `provider_toml`,
`catalogue_json`, `defaults_toml` and `configuration_sha256`. These are explicit
text contents, not file paths. `profile_toml` is required; the three dependency
texts may be `null` only when no unresolved input needs them. The adapter does
not read a profile's catalogue path, resolve credential environment variables,
discover home settings or execute disabled MCP commands.

Build the model identity with `describe_codex_profile` before freezing the
matched plan. Use `compile_codex_profile(plan, source, role)` from
`skills_sdk.providers.codex_profiles` to obtain the expected configuration
digest. The CLI rejects a fixture digest mismatch before allocating callbacks.
Profile provenance is part of the plan's adapter identity, so changing supplied
bytes requires a new plan and affected downstream evidence, not merely a new
fixture digest. The accepted-local-candidate cloud baseline remains governed by
the existing handoff checks.

Controlled local CLI tests cover complete and stream modes: a wrong expected
configuration blocks with zero callbacks, then corrected inputs complete ten
cases with profile-bound evidence. Controlled cloud refinement preserves the
accepted local candidate as its baseline. Installed-wheel local, calibration
and cloud commands reject stale profiles and accept corrected inputs.
Supplied output text and judge results remain controlled fixtures, not evidence
that Codex or an external model used these settings.

Matched plans require distinct complete baseline and candidate identities.
An identical A/A input returns a typed blocker; corrected distinct inputs can
be retried. The same package identifier with a different source revision or
content digest remains valid.
Selected references must be eligible Markdown files, not hidden evaluation
inputs or duplicate automatically included child `SKILL.md` entrypoints.

Exit `0` means assessed, ready, passing calibration, completed execution or
closed regression as appropriate; exit `2` means blocked or open. JSON emits
the corresponding versioned contract, not hidden source documents. Text output
includes available top-level and cloud-execution blockers, and input-blocked
cloud-regression feedback codes and reasons. Full nested rerun evidence remains
available in JSON. The lane summary is currently a derived API property and is
not emitted as a JSON field.
Offline callbacks do not prove externally generated answers or judge scores,
live-model improvement, authenticated review, publication or promotion.
Reported-cost limits block before callbacks because cost observations are not
available; elapsed deadlines prevent later callbacks but are not hard cancellation.

## Existing-copy maintenance and comparison

The explicit `compare-copy` and `maintain-entrypoint` routes are documented in
[Runtime copy integration](runtime-copy-integration.md). Comparison is read-only.
Entrypoint maintenance requires `--apply` for a digest-bound change to an
existing host file; it is not the reserved `project` package-installation route.

## Invocation preparation

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:fa06413e44b584ddc6698746f6a3ad148a0092fa5b883f25805d089941808afd -->

A skill declares how it is invoked once, as `metadata.invocation` in `SKILL.md`:
`implicit` (the default when the field is absent) or `explicit`. Metadata values
are strings. `skills-sdk prepare-invocation SKILL_ROOT` reports the files it
would change and exits `0`; with `--apply` it writes the Claude setting
(`disable-model-invocation: true` in `SKILL.md` frontmatter, absent for
`implicit`) and the Codex setting (`policy.allow_implicit_invocation` in
`agents/openai.yaml`). Other policy fields and the rest of `SKILL.md` are kept;
YAML comments in `agents/openai.yaml` are not. It never creates
`agents/openai.yaml` for an implicit skill that has none.

Every blocker exits `2` with a located code. These are the codes a caller can
receive, each naming the file it concerns:

- `invocation_field_invalid`: `metadata.invocation` is not `implicit` or
  `explicit`, or `metadata` is not a mapping. An absent field is `implicit`.
- `skill_frontmatter_invalid`: `SKILL.md` cannot be read or its frontmatter is
  unreadable or not closed.
- `skill_frontmatter_unsupported`: the frontmatter has a shape the edit cannot
  make without changing another field.
- `invocation_claude_invalid`: `disable-model-invocation` is not a boolean.
- `invocation_settings_invalid`: `agents/openai.yaml` is unreadable, malformed,
  has duplicate keys or YAML aliases, or its policy is not a mapping or its
  setting not a boolean.
- `invocation_path_unsafe`: a symbolic link or a wrong kind of file at a path it
  would write. This and the codes above block before any write.
- `invocation_source_changed`: `SKILL.md` or a file it would replace changed
  after planning. No file is written when the change is seen before the first
  write.
- `invocation_write_failed`: a write failed before any file was replaced.
- `invocation_write_partial`: a change was seen, or a write failed, after the
  first file was replaced. The output lists the files already written.

A very small window between the final check and the replacement remains,
because the operating system offers no conditional replace. `validate`
and `build` never call this command.
Managed checklist row 10 (`scripts/check_managed_plugin.py`) compares each host
setting with the field. Agreement of the files is not evidence that Claude or
Codex honours them.

<!-- /coderabbit-ai-generated:v1 -->

## PR-sweep verification

The implemented `verify` subcommands inspect supplied local evidence without
contacting GitHub, resolving threads, changing a checkout, or authorizing a merge:

```bash
skills-sdk verify recurring-findings ./recurring-ledger.json --json --robot
skills-sdk verify pr-sweep-dirty-closeout --repo-root ./primary-checkout --ledger ./dirty-ledger.json --json --robot
skills-sdk verify pr-sweep-dirty-closeout --repo-root ./primary-checkout --require-clean --json --robot
```

The recurring-finding command checks the ledger schema, normalized-invariant
fingerprints, duplicate identities and occurrences, and the three-occurrence
guardrail rule. The dirty-closeout command requires the explicit worktree top
level, copies it to a private temporary snapshot, and reads `git status` there
without optional Git locks after rejecting executable clean-filter attributes.
The result describes the copied state. It does not lock the primary checkout
or provide an atomic assertion about concurrent edits during or after copying;
run validation again after those edits finish.
A complete ledger permits non-destructive accounting only;
`--require-clean` still fails if any staged, unstaged, or untracked path exists.
Both commands return `pr-sweep-validation/v1`: exit `0` for `pass` and `2` for
`fail` or `blocked`. Host paths are input arguments; the result contains only
repository-relative dirty paths. The skill's hosted checks, review, receipt,
authorization, and merge gates remain separate.

### Worked example: account for dirty files without waiving a clean checkout

This example builds two synthetic repositories in a new temporary directory.
The first is unborn (it has no commit) and holds one staged file and one
untracked file whose name contains a space. A separate ledger sits outside both
repositories. From the SDK checkout root, the proof runs the checkout-scoped
`verify pr-sweep-dirty-closeout` route four times and checks the raw exit code,
stdout and stderr of each call. It recognizes the two expected refusals, so the
proof exits `0` when it observes exactly the SDK exits `2`, `0`, `2`, `0`. A
proof exit `0` does not mean that every SDK call passed. Any setup error,
malformed output (including a missing findings list or a finding without exactly
nonempty string `code` and `message`), wrong schema, kind, status, finding or
path category, or changed file stops the proof with `1`, including under
`PYTHONOPTIMIZE=1`.

```bash
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" python3 - <<'PY'
import json, stat, subprocess, sys, tempfile
from pathlib import Path

def stop(why):
    print(f"proof failed: {why}", file=sys.stderr)
    sys.exit(1)

def run(args, cwd):
    try:
        return subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as error:
        stop(f"cannot run {args[0]}: {type(error).__name__}")

sdk = Path.cwd().resolve()
if not (sdk / ".mise.toml").is_file():
    stop("run from the SDK checkout root")
work = Path(tempfile.mkdtemp(prefix="dirty-closeout.")).resolve()
dirty, fresh, ledger = work / "dirty", work / "fresh", work / "ledger.json"
for root in (dirty, fresh):
    root.mkdir()
    if run(["git", "init", "-q"], root).returncode != 0:
        stop("git init failed")
private = "PRIVATE-FIXTURE-CONTENT"
(dirty / "staged.txt").write_text(private + "\n")
(dirty / "needs review.txt").write_text(private + "\n")
if run(["git", "add", "staged.txt"], dirty).returncode != 0:
    stop("git add failed")
entries = [{"path": "staged.txt"}, {"path": "needs review.txt"}]
ledger.write_text(json.dumps({"dirty_worktree_ledger": entries, "note": private}))

def snapshot(root):
    files = {}
    for path in [ledger, *sorted(root.rglob("*"))]:
        parts = path.relative_to(work).parts
        if parts[1:2] == (".git",) and parts[2:] != ("index",):
            continue
        info = path.lstat()
        if stat.S_ISREG(info.st_mode):
            files[parts] = (path.read_bytes(), stat.S_IMODE(info.st_mode))
    return files

base = ["mise", "exec", "--", "uv", "run", "--frozen", "skills-sdk", "verify", "pr-sweep-dirty-closeout"]
both = ["needs review.txt", "staged.txt"]
empty = {"staged_paths": [], "unstaged_paths": [], "untracked_paths": [], "dirty_paths": []}
state = {"staged_paths": ["staged.txt"], "unstaged_paths": [], "untracked_paths": ["needs review.txt"], "dirty_paths": both}
cases = [
    ("missing ledger", dirty, [], 2, "fail", ["dirty_worktree_ledger_required"], state, [], both),
    ("complete ledger", dirty, ["--ledger", str(ledger)], 0, "pass", [], state, both, []),
    ("ledger and --require-clean", dirty, ["--ledger", str(ledger), "--require-clean"], 2, "fail", ["primary_worktree_dirty"], state, both, []),
    ("fresh repository and --require-clean", fresh, ["--require-clean"], 0, "pass", [], empty, [], []),
]
for name, root, extra, code, status, findings, dirty_state, ledgered, unledgered in cases:
    before = snapshot(root)
    done = run(base + ["--repo-root", str(root), *extra, "--json", "--robot"], sdk)
    if snapshot(root) != before:
        stop(f"{name}: fixture, index or ledger changed")
    if done.returncode != code or done.stderr != "":
        stop(f"{name}: exit {done.returncode} or stderr not as expected")
    try:
        result = json.loads(done.stdout)
    except ValueError:
        stop(f"{name}: stdout is not JSON")
    if not isinstance(result, dict):
        stop(f"{name}: result is not an object")
    found = result.get("findings")
    if not isinstance(found, list):
        stop(f"{name}: findings is not a list")
    for item in found:
        if not (isinstance(item, dict) and set(item) == {"code", "message"}
                and all(isinstance(item[key], str) and item[key] for key in item)):
            stop(f"{name}: finding is not an object with nonempty string code and message")
    codes = [item["code"] for item in found]
    expected = {"schema_version": "pr-sweep-validation/v1", "kind": "dirty_closeout", "status": status,
                "findings": findings, "dirty_state": dirty_state, "ledgered_paths": ledgered, "unledgered_paths": unledgered}
    if dict(result, findings=codes) != expected:
        stop(f"{name}: result differs from the expected contract")
    if any(text in done.stdout for text in (str(work), str(sdk), private)):
        stop(f"{name}: result leaks a host path or file content")
    print(f"{name}: SDK exit {done.returncode}, {status}, findings {findings}")
print("proof ok: four expected outcomes observed")
PY
```

The proof compared the regular-file content and mode of every fixture file,
the Git index file and the ledger immediately before and after each SDK call,
and found them unchanged. It checks those properties only: it does not claim
atomicity, or that timestamps, ignored files or other Git metadata were
preserved. Creating the fixtures, staging one file and writing the ledger were
deliberate setup steps, not SDK behavior; the SDK route only reads the checkout.

The complete ledger gives a `pass` that accounts for the dirty paths, which are
still dirty. The same ledger with `--require-clean` fails with
`primary_worktree_dirty`. Only the separate fresh repository passes that gate,
and it does not clean the first one. An accounting `pass` is not cleanliness,
hosted CI or review evidence, a readiness receipt, permission to move a branch,
merge authority, or completion of a larger SDK workflow. The SDK does not
contact GitHub, and a ledger entry cannot make a dirty file of unknown ownership
legitimate. The example leaves its temporary directory in place; remove it when
finished.

### Worked example: a recurring-findings threshold is not merge readiness

A schema-valid ledger can still contradict itself. For each finding class the
validator ties `merge_eligible` to the occurrence count and
guardrail status. Below three occurrences it must be `true`, whatever the
guardrail. At three or more with a `blocked` guardrail it must be `false`. At
three or more with a `validated` guardrail it must be `true`. This example
writes four synthetic ledgers into a new temporary directory and, from the SDK
checkout root, calls the checkout-scoped `verify recurring-findings` route once
for each. Prepare the pinned tools and
locked environment first with the setup commands in
[`CONTRIBUTING.md`](../CONTRIBUTING.md). The proof exits `0` when it
observes exactly the SDK exits `0`, `2`, `0`, `0`. Any setup error, wrong exit
code, non-empty stderr, malformed output (including a missing findings list or a
finding without exactly nonempty string `code` and `message`), wrong schema,
kind, status, finding message or result shape, or changed ledger stops the proof
with `1`, including under `PYTHONOPTIMIZE=1`.

```bash
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- python - <<'PY'
import hashlib, json, stat, subprocess, sys, tempfile
from pathlib import Path

def stop(why):
    print(f"proof failed: {why}", file=sys.stderr)
    sys.exit(1)

sdk = Path.cwd().resolve()
if not (sdk / ".mise.toml").is_file():
    stop("run from the SDK checkout root")
work = Path(tempfile.mkdtemp(prefix="recurring-threshold.")).resolve()
invariant = "synthetic invariant"
blocked = {"status": "blocked", "owner": "synthetic-owner", "blocker_ref": "synthetic:blocker",
           "expires_at": "2030-01-01T00:00:00Z", "next_review_at": "2029-12-01T00:00:00Z"}
validated = {"status": "validated", "artifact_ref": "synthetic:artifact",
             "validation_commands": [{"command": "synthetic declaration, not executed", "status": "pass"}]}

def ledger(count, guardrail, eligible):
    occurrences = [{"repository": "example/synthetic", "pull_request": n, "evidence_ref": f"synthetic:occurrence-{n}"}
                   for n in range(1, count + 1)]
    return {"schema_version": 1, "classes": [{
        "finding_class_id": "finding_synthetic_threshold",
        "fingerprint_sha256": hashlib.sha256(invariant.encode()).hexdigest(),
        "normalized_invariant": invariant, "root_cause": "synthetic", "occurrences": occurrences,
        "guardrail": guardrail, "merge_eligible": eligible}]}

wrong = [{"code": "ledger_invariant", "message": "merge_eligible must be false: finding_synthetic_threshold"}]
cases = [
    ("two occurrences, blocked, eligible true", ledger(2, blocked, True), 0, "pass", []),
    ("three occurrences, blocked, eligible true", ledger(3, blocked, True), 2, "fail", wrong),
    ("three occurrences, blocked, eligible false", ledger(3, blocked, False), 0, "pass", []),
    ("three occurrences, declared validated, eligible true", ledger(3, validated, True), 0, "pass", []),
]
for number, (name, content, code, status, findings) in enumerate(cases):
    path = work / f"ledger-{number}.json"
    path.write_text(json.dumps(content))
    before = (path.read_bytes(), stat.S_IMODE(path.lstat().st_mode))
    command = ["mise", "exec", "--", "uv", "run", "--frozen", "skills-sdk", "verify", "recurring-findings",
               str(path), "--json", "--robot"]
    try:
        done = subprocess.run(command, cwd=sdk, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as error:
        stop(f"{name}: cannot run the SDK: {type(error).__name__}")
    if (path.read_bytes(), stat.S_IMODE(path.lstat().st_mode)) != before:
        stop(f"{name}: ledger bytes or mode changed")
    if done.returncode != code or done.stderr != "":
        stop(f"{name}: exit {done.returncode} or stderr not as expected")
    try:
        result = json.loads(done.stdout)
    except ValueError:
        stop(f"{name}: stdout is not JSON")
    if not isinstance(result, dict):
        stop(f"{name}: result is not an object")
    found = result.get("findings")
    if not isinstance(found, list):
        stop(f"{name}: findings is not a list")
    for item in found:
        if not (isinstance(item, dict) and set(item) == {"code", "message"}
                and all(isinstance(item[key], str) and item[key] for key in item)):
            stop(f"{name}: finding is not an object with nonempty string code and message")
    expected = {"schema_version": "pr-sweep-validation/v1", "kind": "recurring_findings", "status": status,
                "findings": findings, "dirty_state": None, "ledgered_paths": [], "unledgered_paths": []}
    if result != expected:
        stop(f"{name}: result differs from the expected contract")
    print(f"{name}: SDK exit {done.returncode}, {status}, findings {[item['code'] for item in found]}")
print("proof ok: four expected outcomes observed")
PY
```

The proof compared the bytes and permission mode of the ledger it passed to each
call immediately before and after that call, and found them unchanged. It
checks those properties only: it does not claim atomicity, or that timestamps or
other filesystem metadata were preserved. Writing the ledgers was a deliberate
setup step, not SDK behavior. The verifier itself reads only the synthetic
ledgers: it performs no Git or hosted review access and executes no candidate
package. The launcher is different: it runs the SDK and its dependencies, and
when the pinned tools or locked environment are missing it can prepare the
environment and download them. The example's temporary directory stays in place;
remove it when finished.

Every reference, owner and declaration in these ledgers is synthetic, and this
verifier neither executes nor fetches any of them. The three-occurrence ledger
that declares `merge_eligible` true fails with `ledger_invariant` because the
guardrail is blocked. Correcting the field to false makes the ledger consistent
and passes, yet the finding class is still declared ineligible: a pass proves
only that the supplied declarations agree with each other. The declared
validated record is likewise only a declaration: its command was not executed,
no evidence was fetched, and it does not establish hosted CI, review, freshness,
readiness or merge authority.

## Worked examples

### Worked example: matching request, stale approval and renewal

This example uses only synthetic data. The revision is a fixture value; its
shape does not show where the source came from. The approval booleans, evidence
references and evidence digests are fixture assertions written by the example
itself. They are not authenticated approvals, independent artwork, rights or
copy review, or release permission. Run every command from the SDK checkout
root in one Bash session, because the helpers use Bash `local` and array
slicing, with the plugin and the requests in separate physical
temporary paths. The first command stops the session if the workspace cannot be
created. The example sets the modes it relies on, so it behaves the same under a
`022` or `002` umask without changing the umask. Create a plugin whose root
manifest shares one small static square SVG between `logo` and `composerIcon`
and carries a private-copy marker that no output may echo:

```bash
WORK="$(mktemp -d)" && WORK="$(cd "$WORK" && pwd -P)" && [ -n "$WORK" ] \
  || { echo "workspace setup failed; stop" >&2; return 1 2>/dev/null || exit 1; }
PLUGIN="$WORK/plugin"; REQS="$WORK/requests"; OUT="$WORK/out"; SNAP="$WORK/snap"
mkdir -p "$PLUGIN/assets" "$REQS" "$OUT" "$SNAP"
chmod 0755 "$PLUGIN" "$PLUGIN/assets" "$REQS"
cat > "$PLUGIN/plugin.json" <<'JSON'
{
  "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
  "name": "demo-presentation",
  "extensions": {
    "com.openai": {
      "interface": {
        "logo": "./assets/icon.svg",
        "composerIcon": "./assets/icon.svg",
        "shortDescription": "PRIVATE-COPY-MARKER synthetic copy"
      }
    }
  }
}
JSON
printf '%s\n' '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48"><rect width="48" height="48"/></svg>' > "$PLUGIN/assets/icon.svg"
chmod 0644 "$PLUGIN/plugin.json" "$PLUGIN/assets/icon.svg"
REV="0123456789abcdef0123456789abcdef01234567"
MARKER="PRIVATE-COPY-MARKER"
```

Define the helpers. `bind` reads a passing `validate-plugin` capture, the public
observation of the candidate, mode manifest, selected-settings digest and image
digest, and writes a synthetic request bound to it. The helper never invents a
binding hash. `measure` prints each regular file's relative path, SHA-256 digest
and permission bits, and fails when a supplied path is missing, empty, unreadable
or not a regular file. `run` keeps stdout, stderr and the exit code apart and
fails on an unexpected exit code and records the raw CLI exit code in `RAW`. It also
runs `leak` on every captured stdout and stderr file, so a capture that contains
the marker fails before any request is bound. `leak` names the file and never
prints its content. `show` checks the schema version
`plugin-presentation-check/v1`, the status, the exact finding codes, all six
authority and display flags (`mutation_performed`, `execution_authorized`,
`release_ready`, `archive_verified`, `host_display_observed`,
`publication_verified`) being `false`, and that the private-copy marker is absent
from stdout and stderr. `assess` measures the plugin and the supplied request
before and after one assessment and fails on any difference, measurement failure
or rejected result, even when the CLI exit code was the expected one. When every
check holds, `assess` returns the raw CLI exit code, so a verified blocked
assessment returns `2`. Any helper failure returns `1`. A helper returning `1`
does not stop Bash by itself, and the example does not rely on `set -e`. Each
top-level call below ends with an explicit guard that prints the failed step and
stops the session with `return 1`, or `exit 1` when `return` is not allowed. Only
the verified `2` from `assess stale-v1` continues:

```bash
sdk() { MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk "$@"; }
measure() {
  python3 - "$WORK" "$@" <<'PY'
import hashlib, os, stat, sys
work, rows = sys.argv[1], []
def unreadable(error):
    sys.exit("cannot traverse: %s" % error.filename)
for root in sys.argv[2:]:
    if not os.path.lexists(root):
        sys.exit("missing input: " + root)
    if os.path.isdir(root):
        paths = [os.path.join(b, n) for b, _, fs in os.walk(root, onerror=unreadable) for n in fs]
    else:
        paths = [root]
    if not paths:
        sys.exit("empty input: " + root)
    for path in paths:
        mode = os.lstat(path).st_mode
        if not stat.S_ISREG(mode):
            sys.exit("not a regular file: " + path)
        with open(path, "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        rows.append("%s %s %s" % (os.path.relpath(path, work), digest, oct(stat.S_IMODE(mode))))
print("\n".join(sorted(rows)))
PY
}
leak() {  # leak FILE...: fail, naming the file but not echoing it, when the marker appears
  python3 - "$MARKER" "$@" <<'PY'
import sys
marker = sys.argv[1].encode()
for path in sys.argv[2:]:
    with open(path, "rb") as handle:
        if marker in handle.read():
            sys.exit("synthetic private copy found in " + path)
PY
}
run() {  # run NAME EXPECTED_EXIT STDOUT_FILE ARGS...
  local name="$1" want="$2" dest="$3" got; shift 3
  sdk "$@" > "$dest" 2> "$OUT/$name.err"; got=$?
  echo "$name: exit=$got expected=$want stderr_bytes=$(wc -c < "$OUT/$name.err")"
  RAW="$got"
  [ "$got" -eq "$want" ] || { echo "UNEXPECTED EXIT: $name" >&2; return 1; }
  leak "$dest" "$OUT/$name.err" || { echo "PRIVATE COPY FOUND: $name" >&2; return 1; }
}
bind() {  # bind CAPTURE_FILE REQUEST_FILE: write a synthetic request bound to the capture
  python3 - "$1" "$2" <<'PY'
import json, sys
capture = json.load(open(sys.argv[1]))
if capture["schema_version"] != "plugin-package-validation/v1" or capture["status"] != "pass":
    sys.exit("capture is not a passing plugin-package-validation/v1 result")
image = [f for f in capture["files"] if f["path"] == "assets/icon.svg"]
if len(image) != 1:
    sys.exit("expected exactly one captured assets/icon.svg")
candidate = capture["candidate"]
request = {
    "schema_version": "plugin-presentation-request/v1",
    "candidate": candidate,
    "mode_manifest_sha256": capture["mode_manifest_sha256"],
    "image_approvals": [{
        "candidate": candidate, "image_path": "assets/icon.svg", "image_sha256": image[0]["sha256"],
        "kind": "icon", "professional": True, "rights_confirmed": True, "recognisable": True,
        "small_size": True, "light_dark": True, "distinctive": True,
        "evidence_ref": "synthetic:icon", "evidence_sha256": "a" * 64,
    }],
    "copy_approval": {
        "candidate": candidate, "openai_settings_sha256": capture["manifest"]["openai_settings_sha256"],
        "accurate": True, "evidence_ref": "synthetic:copy", "evidence_sha256": "b" * 64,
    },
}
json.dump(request, open(sys.argv[2], "w"))
PY
}
show() {  # show NAME EXPECTED_STATUS [EXPECTED_FINDING_CODE]
  python3 - "$OUT/$1.json" "$OUT/$1.err" "$MARKER" "${@:2}" <<'PY'
import json, sys
path, err_path, marker = sys.argv[1:4]
raw = open(path).read()
r = json.loads(raw)
codes = [f["code"] for f in r["findings"]]
flags = ("mutation_performed", "execution_authorized", "release_ready",
         "archive_verified", "host_display_observed", "publication_verified")
print(r["schema_version"], r["status"], codes, {k: r[k] for k in flags})
if r["schema_version"] != "plugin-presentation-check/v1":
    sys.exit("unexpected schema_version: %r" % r["schema_version"])
if r["status"] != sys.argv[4]:
    sys.exit("unexpected status: %r, expected %r" % (r["status"], sys.argv[4]))
if codes != sys.argv[5:6]:
    sys.exit("unexpected findings: %r, expected %r" % (codes, sys.argv[5:6]))
if any(r[k] is not False for k in flags):
    sys.exit("authority flag is not false: %r" % {k: r[k] for k in flags})
if marker in raw or marker in open(err_path).read():
    sys.exit("synthetic private copy was echoed")
PY
}
assess() {  # assess NAME EXPECTED_EXIT REQUEST_FILE
  measure "$PLUGIN" "$3" > "$SNAP/$1.before" || { echo "measurement failed: $1" >&2; return 1; }
  run "$1" "$2" "$OUT/$1.json" check-plugin-presentation "$PLUGIN" --source-revision "$REV" --request "$3" --json --robot || return 1
  measure "$PLUGIN" "$3" > "$SNAP/$1.after" || { echo "measurement failed: $1" >&2; return 1; }
  cmp -s "$SNAP/$1.before" "$SNAP/$1.after" && echo "inputs unchanged: $1" || { echo "INPUTS CHANGED: $1" >&2; return 1; }
  if [ "$2" -eq 0 ]; then show "$1" pass; else show "$1" blocked plugin_presentation_binding_mismatch; fi \
    || { echo "RESULT REJECTED: $1" >&2; return 1; }; return "$RAW"
}
```

Capture the plugin once, bind a request to that capture and keep the request
outside the plugin. Assess it. Expect exit `0`, status `pass` and no findings:

```bash
run capture-v1 0 "$OUT/capture-v1.json" validate-plugin "$PLUGIN" --source-revision "$REV" --json --robot \
  && bind "$OUT/capture-v1.json" "$REQS/request-v1.json" && chmod 0644 "$REQS/request-v1.json" \
  || { echo "capture-v1 failed; stop" >&2; return 1 2>/dev/null || exit 1; }
assess match-v1 0 "$REQS/request-v1.json" \
  || { echo "match-v1 failed; stop" >&2; return 1 2>/dev/null || exit 1; }
```

Make one valid SVG content edit, adding a fill, without changing `REV`. The
`diff` is the control: exactly the SVG changes. The plugin is still valid, but
the retained request binds the old candidate. Expect exit `2`, status `blocked`
and exactly the finding `plugin_presentation_binding_mismatch`. This is the
expected rejection, not an ordinary pass command. `assess` returns `2` here
after it verifies that result, an intentional negative CLI result that is not a
pass and does not count as a full SDK pass. After that verified
expected `2`, continue recovery in the same Bash session. A return of `1` means
the proof itself failed: the guard stops the session before recovery, so
investigate before proceeding. Never carry on after a failed measurement,
malformed output or wrong reason. Keep the old request. The `diff` exits `1` when
the SVG changed, which is the expected result here, and `0` or `2` stops. Both
expected-nonzero commands run in an `if` condition and keep their status, so the
example also runs under `bash -e` without `set +e`; the explicit checks inside
the helpers still run:

```bash
measure "$PLUGIN" > "$SNAP/source.v1" \
  || { echo "measurement failed; stop" >&2; return 1 2>/dev/null || exit 1; }
sed -i.bak 's|<rect width="48" height="48"/>|<rect width="48" height="48" fill="#336699"/>|' "$PLUGIN/assets/icon.svg" \
  && rm "$PLUGIN/assets/icon.svg.bak" && chmod 0644 "$PLUGIN/assets/icon.svg" \
  || { echo "edit failed; stop" >&2; return 1 2>/dev/null || exit 1; }
measure "$PLUGIN" > "$SNAP/source.v2" \
  || { echo "measurement failed; stop" >&2; return 1 2>/dev/null || exit 1; }
if diff "$SNAP/source.v1" "$SNAP/source.v2"; then DIFF_STATUS=0; else DIFF_STATUS=$?; fi
[ "$DIFF_STATUS" -eq 1 ] || { echo "source did not change as expected; stop" >&2; return 1 2>/dev/null || exit 1; }
if assess stale-v1 2 "$REQS/request-v1.json"; then STALE_STATUS=0; else STALE_STATUS=$?; fi
[ "$STALE_STATUS" -eq 2 ] || { echo "stale-v1 proof failed; stop" >&2; return 1 2>/dev/null || exit 1; }
```

Recovery needs a new request bound to fresh observations of the edited plugin,
written beside the old one. In real use the applicable review of the changed
artwork must happen first; replacing hashes alone would renew nothing. Here the
fresh approvals are synthetic. Assess the new request. Expect exit `0` and
`pass`. The final `measure` shows the old request retained with its original
digest:

```bash
run capture-v2 0 "$OUT/capture-v2.json" validate-plugin "$PLUGIN" --source-revision "$REV" --json --robot \
  && bind "$OUT/capture-v2.json" "$REQS/request-v2.json" && chmod 0644 "$REQS/request-v2.json" \
  || { echo "capture-v2 failed; stop" >&2; return 1 2>/dev/null || exit 1; }
assess renewed-v2 0 "$REQS/request-v2.json" \
  || { echo "renewed-v2 failed; stop" >&2; return 1 2>/dev/null || exit 1; }
measure "$REQS/request-v1.json" "$REQS/request-v2.json" \
  || { echo "measurement failed; stop" >&2; return 1 2>/dev/null || exit 1; }
```

Each `assess` compares regular-file paths, SHA-256 content digests and permission
bits of the plugin and of the supplied request before and after the call. Those
are the only preserved properties claimed: not symlinks, directory modes,
timestamps or other metadata. Writing the fixture, the capture outputs, the
requests and the SVG edit are intentional actions, not assessment effects. A line
starting `INPUTS CHANGED` or `measurement failed` means the preservation claim is
not established.

The bounded SVG check covers geometry only. It is not rendering, and it is not
independent visual, rights or copy review. No plugin content is executed, and
every pass keeps the display, archive, release and publication flags `false`.

### Worked example: evidence match, reformat, source drift, permission drift and recovery

This example uses only synthetic data. The revision is a fixture value; its
shape does not show where the source came from. Run every command from the SDK
checkout root in one shell session, with the plugin and evidence in separate
physical temporary paths. The first command stops the session if the workspace cannot be created. The
example sets the modes it relies on, so it behaves
the same under a `022` or `002` umask without changing the umask. Create one
valid root manifest and one child skill:

```bash
WORK="$(mktemp -d)" && WORK="$(cd "$WORK" && pwd -P)" && [ -n "$WORK" ] \
  || { echo "workspace setup failed; stop" >&2; return 1 2>/dev/null || exit 1; }
PLUGIN="$WORK/plugin"; EV="$WORK/evidence"; OUT="$WORK/out"; SNAP="$WORK/snap"
mkdir -p "$PLUGIN/skills/demo-skill" "$EV" "$OUT" "$SNAP"
chmod 0755 "$PLUGIN" "$PLUGIN/skills" "$PLUGIN/skills/demo-skill" "$EV"
cat > "$PLUGIN/plugin.json" <<'EOF'
{
  "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
  "name": "demo-plugin",
  "version": "1.0.0",
  "description": "Synthetic plugin for evidence drift."
}
EOF
printf '%s\n' '---' 'name: demo-skill' 'description: Synthetic skill used to demonstrate evidence drift.' '---' '' '# Demo skill' '' 'Reply with a short greeting.' > "$PLUGIN/skills/demo-skill/SKILL.md"
chmod 0644 "$PLUGIN/plugin.json" "$PLUGIN/skills/demo-skill/SKILL.md"
REV="0123456789abcdef0123456789abcdef01234567"
FLAGS=(--source-revision "$REV" --require-version --require-description)
```

Define the helpers. `measure` prints each regular file's relative path, SHA-256
digest and permission bits, and fails when any supplied path is missing, empty,
unreadable or not a regular file, so one valid input cannot hide another. `run` keeps stdout, stderr and the exit code apart and fails when
the exit code is not the expected one. `show` parses a result and checks the schema version, the expected status and
exact finding codes, that the authority flags are `false` and that the requested
policy was retained, so a different valid blocker such as `plugin_evidence_invalid`
cannot stand in for the one expected. `check`
measures the plugin files and the supplied evidence before and after one
verification and fails on any difference, measurement failure or rejected result, even when the
CLI exit code was the expected one:

```bash
sdk() { MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk "$@"; }
measure() {
  python3 - "$WORK" "$@" <<'EOF'
import hashlib, os, stat, sys
work, rows = sys.argv[1], []
def unreadable(error):
    sys.exit("cannot traverse: %s" % error.filename)
for root in sys.argv[2:]:
    if not os.path.lexists(root):
        sys.exit("missing input: " + root)
    if os.path.isdir(root):
        paths = [os.path.join(b, n) for b, _, fs in os.walk(root, onerror=unreadable) for n in fs]
    else:
        paths = [root]
    if not paths:
        sys.exit("empty input: " + root)
    for path in paths:
        mode = os.lstat(path).st_mode
        if not stat.S_ISREG(mode):
            sys.exit("not a regular file: " + path)
        with open(path, "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        rows.append("%s %s %s" % (os.path.relpath(path, work), digest, oct(stat.S_IMODE(mode))))
print("\n".join(sorted(rows)))
EOF
}
run() {  # run NAME EXPECTED_EXIT STDOUT_FILE ARGS...
  local name="$1" want="$2" dest="$3" got; shift 3
  sdk "$@" > "$dest" 2> "$OUT/$name.err"; got=$?
  echo "$name: exit=$got expected=$want stderr_bytes=$(wc -c < "$OUT/$name.err")"
  [ "$got" -eq "$want" ] || { echo "UNEXPECTED EXIT: $name" >&2; return 1; }
}
show() {  # show RESULT_FILE EXPECTED_STATUS [EXPECTED_FINDING_CODE]
  python3 - "$@" <<'EOF'
import json, sys
r = json.load(open(sys.argv[1]))
codes = [f["code"] for f in r["findings"]]
print(r["schema_version"], r["status"], codes, {k: r[k] for k in ("mutation_performed", "execution_authorized", "release_ready")}, r["policy"])
flags = ("mutation_performed", "execution_authorized", "release_ready")
if r["schema_version"] != "plugin-package-validation/v1":
    sys.exit("unexpected schema_version: %r" % r["schema_version"])
if r["status"] != sys.argv[2]:
    sys.exit("unexpected status: %r, expected %r" % (r["status"], sys.argv[2]))
if codes != sys.argv[3:4]:
    sys.exit("unexpected findings: %r, expected %r" % (codes, sys.argv[3:4]))
if any(r[k] is not False for k in flags):
    sys.exit("authority flag is not false: %r" % {k: r[k] for k in flags})
if r["policy"] != {"require_version": True, "require_description": True}:
    sys.exit("unexpected policy: %r" % r["policy"])
EOF
}
check() {  # check NAME EXPECTED_EXIT EVIDENCE_FILE
  measure "$PLUGIN" "$3" > "$SNAP/$1.before" || { echo "measurement failed: $1" >&2; return 1; }
  run "$1" "$2" "$OUT/$1.json" validate-plugin "$PLUGIN" "${FLAGS[@]}" --json --robot --verify-evidence "$3"; local rc=$?
  measure "$PLUGIN" "$3" > "$SNAP/$1.after" || { echo "measurement failed: $1" >&2; return 1; }
  cmp -s "$SNAP/$1.before" "$SNAP/$1.after" && echo "inputs unchanged: $1" || { echo "INPUTS CHANGED: $1" >&2; return 1; }
  if [ "$2" -eq 0 ]; then show "$OUT/$1.json" pass; else show "$OUT/$1.json" blocked plugin_evidence_mismatch; fi || { echo "RESULT REJECTED: $1" >&2; return 1; }; return $rc
}
```

Capture once into the evidence directory. Expect exit `0` and a passing
`plugin-package-validation/v1` result with no findings. Then verify the unchanged
plugin against it with the same revision and policy. Expect exit `0` and the
same passing result:

```bash
run capture 0 "$EV/plugin-validation.json" validate-plugin "$PLUGIN" "${FLAGS[@]}" --json --robot && chmod 0644 "$EV/plugin-validation.json" && show "$EV/plugin-validation.json" pass
check verify-unchanged 0 "$EV/plugin-validation.json"
```

Reformat only the evidence, keeping its parsed value. The bytes differ, the
parsed value does not, and verification still exits `0` because the parsed
result, not the byte sequence, is compared:

```bash
python3 - "$EV/plugin-validation.json" <<'EOF'
import json, sys
path = sys.argv[1]
raw = open(path, "rb").read()
value = json.loads(raw)
open(path, "w").write(json.dumps(value, indent=2, sort_keys=True) + "\n")
if open(path, "rb").read() == raw or json.load(open(path)) != value:
    sys.exit("reformat did not change bytes while keeping the parsed value")
print("evidence reformatted; parsed value unchanged")
EOF
chmod 0644 "$EV/plugin-validation.json"
check verify-reformatted 0 "$EV/plugin-validation.json"
```

Make one valid, same-length source edit ("short" becomes "brief") without
changing `REV`. The `diff` is the control: exactly the edited file changes and
its neighbour `plugin.json` does not. The plugin is still structurally valid,
but verification against the retained evidence is blocked. Expect exit `2`, status
`blocked` and exactly the finding `plugin_evidence_mismatch`. This is the expected rejection, not an
ordinary pass command. Keep the old evidence file:

```bash
measure "$PLUGIN" > "$SNAP/source.v1"
sed -i.bak 's/short greeting/brief greeting/' "$PLUGIN/skills/demo-skill/SKILL.md" && rm "$PLUGIN/skills/demo-skill/SKILL.md.bak"
chmod 0644 "$PLUGIN/skills/demo-skill/SKILL.md"
measure "$PLUGIN" > "$SNAP/source.v2"; diff "$SNAP/source.v1" "$SNAP/source.v2"
check verify-stale 2 "$EV/plugin-validation.json"
```

Recover by capturing the edited plugin into a new evidence file, leaving the old
one in place. Verification of the new file exits `0`:

```bash
run recapture 0 "$EV/after-edit.json" validate-plugin "$PLUGIN" "${FLAGS[@]}" --json --robot && chmod 0644 "$EV/after-edit.json" && show "$EV/after-edit.json" pass
check verify-recaptured 0 "$EV/after-edit.json"
```

Permission-only drift works the same way. Change only the mode of the captured
regular file, which the evidence records. The control `diff` shows the mode
column of that one file changing and the content digest staying the same.
Expect exit `2` and `plugin_evidence_mismatch`, then recover with another new
capture:

```bash
measure "$PLUGIN" > "$SNAP/mode.before"
chmod 0755 "$PLUGIN/skills/demo-skill/SKILL.md"
measure "$PLUGIN" > "$SNAP/mode.after"; diff "$SNAP/mode.before" "$SNAP/mode.after"
check verify-mode-drift 2 "$EV/after-edit.json"
run recapture-mode 0 "$EV/after-mode.json" validate-plugin "$PLUGIN" "${FLAGS[@]}" --json --robot && chmod 0644 "$EV/after-mode.json" && show "$EV/after-mode.json" pass
check verify-mode-recaptured 0 "$EV/after-mode.json"
```

Each `check` compares regular-file paths, SHA-256 content digests and permission
bits of the plugin and of the supplied evidence file before and after the call.
Those are the only preserved properties claimed: not symlinks, directory modes,
timestamps or other metadata. Writing the fixture, reformatting the evidence,
editing the skill, changing its mode and the capture outputs are intentional
actions, not verification effects. A line starting `INPUTS CHANGED` or
`measurement failed` means the preservation claim is not established. Every
result keeps the mutation, execution and release flags `false` and the requested
policy.

Verification is a structural comparison of fresh observations with the parsed
evidence. It is not an atomic snapshot, external provenance, independent review,
skill execution, publication, installation or release permission. A
finding `plugin_evidence_invalid` instead means the file is malformed or breaks
the evidence contract. After a source change, capture again into a new file and
verify that file; keep the same revision and policy flags in both commands.

This check is structural. It does not authenticate caller-supplied provenance,
establish that the skills are accurate or useful, execute the plugin, or grant
release, publication or installation authority. Skill bodies stay flexible and
the plugin remains the unit of ownership; see [the API boundary](api.md#portable-plugin-validation).

### Worked example: rights refusal, occupied destination and recovery

This example uses only synthetic data. The repository name, revision, owner and
rights decision are fixture assertions, not authenticated evidence. Run every
command from the SDK checkout root, in one shell session, and keep the fixture
outside the source tree. The example sets the permissions it relies on, so it
behaves the same under a `022` or `002` umask without changing the umask.
Set up a physical temporary directory, one standalone skill and an intake context
whose rights decision is still unconfirmed:

```bash
WORK="$(cd "$(mktemp -d)" && pwd -P)"
mkdir -p "$WORK/source/demo-skill" "$WORK/output" "$WORK/snap"
chmod 0755 "$WORK/output"
printf '%s\n' '---' 'name: demo-skill' 'description: Synthetic skill used to demonstrate plugin preparation.' '---' '' '# Demo skill' '' 'Reply with a short greeting.' > "$WORK/source/demo-skill/SKILL.md"
cat > "$WORK/intake-context.json" <<'EOF'
{
  "schema_version": "skill-package-intake-context/v1",
  "source_repository": "example/synthetic-skills",
  "source_revision": "0123456789abcdef0123456789abcdef01234567",
  "source_path": "demo-skill",
  "source_kind": "local",
  "owner": {
    "owner": "synthetic-owner",
    "maintainer": "synthetic-owner",
    "ownership_state": "canonical",
    "rights": {"basis": "authored", "license": "Apache-2.0", "evidence_ref": "SKILL.md"}
  },
  "checks": {"identity": true, "provenance": true, "rights": false, "owner_unchanged": true}
}
EOF
prepare() {
  MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk normalize-plugin "$WORK/source/demo-skill" "$WORK/output/$1" --context "$WORK/intake-context.json" --plugin-name demo-plugin --plugin-version 1.0.0 --plugin-description "Synthetic plugin candidate." --json --robot
}
measure() {
  python3 - "$1" <<'EOF'
import hashlib, os, stat, sys
root, rows = sys.argv[1], []
if not os.path.isdir(root):
    sys.exit("not a directory: " + root)
for base, dirs, files in os.walk(root):
    for name in dirs + files:
        path = os.path.join(base, name)
        mode = os.lstat(path).st_mode
        if stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode):
            sys.exit("not a regular file: " + path)
        with open(path, "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        rows.append("%s %s %s" % (os.path.relpath(path, root), digest, oct(stat.S_IMODE(mode))))
if not rows:
    sys.exit("no files under: " + root)
print("\n".join(sorted(rows)))
EOF
}
snap() { measure "$1" > "$WORK/snap/$2" || { echo "measurement failed: $2" >&2; return 1; }; }
same() { snap "$1" "$3" && cmp -s "$WORK/snap/$2" "$WORK/snap/$3" && echo "unchanged: $3" || { echo "CHANGED or unmeasured: $3" >&2; return 1; }; }
snap "$WORK/source" source.before
```

`measure` records each regular file's relative path, SHA-256 content digest and
permission bits. It fails, and prints no rows, when the directory is missing,
empty or holds a non-regular file. `same` compares a fresh measurement with an
earlier one and returns non-zero on any difference or measurement failure.

First run with the unconfirmed rights decision. Expect exit `2`, blocker
`rights_unconfirmed`, `candidate_created: false` and no `demo-plugin` directory:

```bash
prepare demo-plugin; echo "exit=$?"; ls "$WORK/output"; same "$WORK/source" source.before source.refused
```

Correct only the fixture rights decision, then occupy the intended destination
with a sentinel file and record its baseline before the next call:

```bash
python3 -c 'import json,sys;p=sys.argv[1];d=json.load(open(p));d["checks"]["rights"]=True;open(p,"w").write(json.dumps(d,indent=2)+"\n")' "$WORK/intake-context.json"
mkdir "$WORK/output/demo-plugin" && printf 'keep me\n' > "$WORK/output/demo-plugin/sentinel.txt"
snap "$WORK/output/demo-plugin" sentinel.before
```

Run the same command again. Expect exit `2`, blocker `candidate_destination_exists`
and `candidate_created: false`. The command does not replace or delete the
sentinel; compare it and the source with their earlier measurements:

```bash
prepare demo-plugin; echo "exit=$?"; same "$WORK/output/demo-plugin" sentinel.before sentinel.refused; same "$WORK/source" source.before source.occupied
```

Recover by choosing a fresh destination beneath the existing caller-owned
`$WORK/output` parent. Never delete the occupied directory to recover. Expect exit
`0`, `status: prepared`, `candidate_created: true`, `release_ready: false` and
`source_mutated: false`. The candidate has a root `plugin.json` and a copied
`skills/demo-skill/SKILL.md`, and `source_intake.candidate` binds the standalone
revision and content digest:

```bash
prepare fresh; echo "exit=$?"; measure "$WORK/output/fresh"; same "$WORK/output/demo-plugin" sentinel.before sentinel.recovered; same "$WORK/source" source.before source.recovered
```

Each `same` line compares regular-file paths, content digests and permission
bits against the baseline taken before the call. The comparison covers those
properties only: not symlinks, timestamps, other metadata or provenance. Writing
the fixture, changing the rights decision and creating `fresh` are intentional
edits, not source mutation. A line starting `CHANGED or unmeasured` means the
preservation claim is not established. The prepared receipt shows structural
validation only. It does not authenticate the caller's provenance or rights
assertions, replace semantic review, approve icons, or authorize release,
publication or installation, and no package content is executed. This route
creates a new candidate; it does not update an existing plugin.

## Prompt translations

Run the checkout-scoped commands below from the repository checkout root so
`$PWD/.mise.toml` and relative paths resolve to this checkout.

| User phrase | Canonical action |
| --- | --- |
| “Validate this skill” | Run `MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk validate "<package-root>" --source-revision "<40-lowercase-hex>" --json --robot`; for an invocation that reaches the validator, treat exit `0` as a passing result and exit `2` as a typed blocker. Argparse also uses exit `2` for malformed invocations before a versioned result exists. |
| “Build this package” | Run `MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen skills-sdk build "<package-root>" --source-revision "<40-lowercase-hex>" --json --robot`; a successful build returns a candidate-bound receipt. A blocked result may lack candidate identity when it cannot be resolved. Neither result is an archive or publication. Argparse rejects malformed invocations before a versioned receipt exists. |
| “Make it available” | First name the target lane. Local `validate` or `build` proves only a candidate contract. The intended path checks the exact plugin version, publishes through a verified registry adapter (initially private Tessl `jscraik`), and installs through a selected host adapter. These external operations are not implemented by the current CLI; a future registry default needs separate transition proof. Only Jamie may select public release. |
| “Check the schemas” | Run `MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen python scripts/generate_schemas.py --check` for generated-schema drift. For hand-maintained resources, also run `MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen pytest tests/test_core_contracts.py tests/test_package_lifecycle.py tests/test_package_receipts.py`. This focused test route loads the hand-maintained schemas through `SchemaRegistry` and exercises their Draft 2020-12 and payload contracts. Record `pass` only when both commands exit `0` and all tests pass; record `fail` for schema drift or a failed assertion, and `blocked` if either command cannot run or complete, with the concrete reason and nearest meaningful fallback. |
| “Is it verified?” | Identify the evidence lane and candidate identity, then inspect that lane's result; a local receipt alone does not prove runtime, provider, registry, or hosted state. |
| “Move this workflow into the SDK” | Move the portable lifecycle behavior, contracts, schemas, tests, documentation, and evidence production together; do not leave a wrapper or required checkout dependency on Agent-Skills. |
| “Put this skill in the Foundry” | Hold the candidate and provenance for SDK processing without treating custody as clearance, installation, distribution, or permanent post-processing ownership. |
| “Retire Agent-Skills” | Require the documented clean-room SDK and Foundry independence evidence plus replacement-or-retirement coverage; documentary ownership alone is not a retirement pass. |
