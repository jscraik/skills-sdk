# Python API

The public API is the typed contract layer under `skills_sdk`. The top-level
package exports the inventory, risk, evaluation, and provider execution
contracts listed in its `__all__`. Import family-specific contracts such as
`PackageCandidateIdentity`, `PackageManifest`, `PackageReceipt`,
`PackageReceiptV2`, and
`PackageHardeningReceipt` from
`skills_sdk.models` or the corresponding submodule.

## Keep validation and build attempts

Import `assess_skill_package` and `require_assessed_build` from
`skills_sdk.packaging`. Call `assess_skill_package(root, source_revision=revision,
operation="build", policy=policy)` to validate once and keep the
result with its v2 receipt. Use `operation="validate"` for validation alone.
Store the returned `SkillPackageAssessment` by `assessment_id`. The SDK
does not write history into the package.

Before handing off a build, load the current assessment ID and candidate
from the trusted job record. Call `require_assessed_build(result,
expected_id=current_id, candidate=current_candidate, policy=policy)`.
It returns the matching successful receipt or raises `ValueError`.
Never take the expected ID from untrusted evidence. A digest checks
consistency. It cannot authenticate the issuer or authorise installation.
See [assessment identity](compatibility.md#assessment-identity).

## Common tasks

| To do this | Use | Go deeper |
| --- | --- | --- |
| Validate a standalone skill | `validate_skill_package` | [Quick example](#validate-a-skill) and [validation policy](#contract-families) |
| Build a candidate-bound receipt | `build_skill_package` | [Package and receipt contracts](#contract-families) |
| Record repository-backed intake | `intake_skill_package` | [Intake example and inputs](#repository-backed-intake) |
| Inspect a complete plugin | `validate_plugin_package` | [Plugin validation](#portable-plugin-validation) |
| Prepare a standalone skill as a plugin | `normalize_standalone_skill_package` | [Plugin preparation example](#explicit-standalone-skill-plugin-preparation) |
| Check serialized evidence | `SchemaRegistry.validate` | [Packaged schemas and semantic checks](#schema-validation) |

For supplied evidence and evaluation, see [plugin presentation](#plugin-presentation-assessment),
[whole-plugin quality](#whole-plugin-quality-composition), and
[matched evaluation](#matched-whole-plugin-evaluation). See also the
[optional Apple FM advisory](fm-advisory.md). The [compatibility reference](compatibility.md) covers versioning, and the
[delivery ledger](projects/sdk-workflow/tasks.md#accepted-delivery-ledger)
tracks accepted revisions and outstanding work.

### Validate a skill

Set up the [pinned environment](../README.md#quick-start) and run this example
from the checkout root with the tracked fixture unchanged:

```bash
SDK_SOURCE_REVISION="$(git rev-parse HEAD)" &&
  export SDK_SOURCE_REVISION &&
  MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen python - <<'PYTHON'
import os
from pathlib import Path

from skills_sdk.validation import validate_skill_package

result = validate_skill_package(
    Path("tests/fixtures/synthetic-skill"),
    source_revision=os.environ["SDK_SOURCE_REVISION"],
)
for finding in result.findings:
    print(finding.code, finding.message)
if result.status != "pass":
    raise SystemExit(2)
print(result.status)
PYTHON
```

Expect `pass` for the fixture. The call reads package structure and returns
candidate evidence without executing the skill or changing source files.

## Plugin presentation assessment

Accepted PR #60 adds the bounded S2 presentation assessment
`check_plugin_presentation(plugin_root, *, source_revision, request)` in
`skills_sdk.validation`, returning `PluginPresentationCheck`. Supply a `Path`
and dictionary or canonical `PluginPresentationRequest`. Four additive families
carry assertions and results: `plugin-image-approval/v1`,
`plugin-presentation-copy-approval/v1`, `plugin-presentation-request/v1` and
`plugin-presentation-check/v1`. Models/schemas check supplied consistency;
only the service freshly captures actual complete-plugin bytes and modes.

Requests bind candidate, modes, exactly one approval per unique referenced image
and copy approval for the selected settings digest. Approvals retain public-safe
evidence references/digests and supplied rights/professional-quality assertions.
The fixed `openai-icons-2026-10-08/v1` profile requires `interface.logo` and
`composerIcon`; dark variants and up to twenty unique raster screenshots are
optional. References use explicit `./` paths to captured ordinary files.
Optional `onboardingSkill` names a validated direct child skill's `SKILL.md`.

Images are nonempty and at most five MiB. Icons are square and at least 48 by 48;
raster dimensions cannot exceed 4096. Screenshots may be non-square. PNG, JPEG
and WebP match their extension and decode completely as static images. The
optional `skills-sdk[images]` extra installs `pyvips[binary]>=3.2.0,<4`. The repository
locks pyvips to 3.2.0 and pyvips-binary to 8.18.8. Missing decoding support returns
`image_decoder_unavailable`. Bounded static SVG geometry is not rendering or
full SVG conformance; active/linked content and SVG screenshots block. Base
help does not import pyvips. Icons additionally require supplied recognisability,
small-size, light/dark and distinctiveness assertions; screenshots omit these.

The service is read-only and checks source stability after inspection. Valid
byte or mode drift rejects retained approvals; corrected source or renewed
candidate-bound approval recovers. Raw settings and private copy are not echoed.
Rights, visual judgement and copy accuracy remain supplied claims, not independent
review. Mutation, execution, release, archive, publication and host-display
authority remain false. A pass neither normalises standalone input nor prepares
a release archive. Delivery state is in the [task record](projects/sdk-workflow/tasks.md).

## Whole-plugin quality composition

Issue #92: PR #93 merged at `93526d6`; the asynchronous
`await check_plugin_quality(plugin_root, request, *, assessments=None, presentation_request=None, baseline_root=None)`
in `skills_sdk.evaluation` resolves to `PluginQualityResult`; calling it without
`await` returns a coroutine, not a receipt. Omitting assessments uses an empty
mapping and retains first-stop child semantics. If the earlier child gates pass,
missing supplied content review produces `plugin_quality_child_blocked`.
With passing children, an omitted presentation
request produces `plugin_quality_presentation_missing`. Two additive families carry the contract:
`plugin-quality-request/v1` and `plugin-quality/v1`.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:7b84db9a742b0e104be1cb9e99b677f814a5917c578088e742cd1937dfa30c3e -->

For local in-place updates, pass a separate prior plugin directory as
`baseline_root` and a `PluginQualityRequestV4` with its strict validation
in `baseline`. The current and prior plugins must share a package ID and
the same ordered skill paths. Each local v2 child request binds its own
update baseline and supplied assessment. The service checks both roots
before and after the child and presentation checks. It scans the prior tree
before the final current-root capture. The checks are separate scans, so a
change to the prior tree after its final scan may go undetected. Keep both
trees stable throughout the check. A passing `PluginQualityResultV4` retains
`baseline_final_capture`. It grants no release authority. Changes to skill
membership remain unsupported.

<!-- /coderabbit-ai-generated:v1 -->

Each supplied-only workflow runs sequentially in one worker, keeping filesystem
scans and child composition off the caller's event loop. Cancellation releases
the caller, but cannot forcibly stop the bounded read-only worker. It may finish
its checks; cancellation grants no mutation, provider or release authority.
Across event loops and callers, at most two plugin-quality operations are
admitted per process. Excess calls return `plugin_quality_capacity_exceeded`
without retaining input or submitting work; retry after an admitted operation
finishes. Cancellation keeps a running worker's slot occupied until it finishes.
This bound does not govern work in other processes or memory callers retain.

Whole-plugin envelopes check every retained JSON key and string with the SDK's
existing public-text redaction checks. This includes request intake and policy
paths, coverage identifiers and prose, capture findings, scenario case identifiers,
scorer and calibration metadata, and presentation evidence. Invalid requests
return `plugin_quality_request_invalid` without retaining that text in JSON.
This is semantic model/service validation, beyond the structural JSON Schema;
it detects supported credential and machine-path patterns, not every secret.

Raw API requests and presentation requests each have a 1 MiB compact UTF-8 JSON
budget, checked before recursive normalisation or downstream services. This
matches the CLI's input-file ceiling; whitespace in CLI files still counts
towards its file limit. Supplied result envelopes have a 64 MiB compact JSON
budget. These composition limits reject oversized inputs, including otherwise
valid standalone receipts, without changing those standalone contracts. The
budget walker charges container sizes and visits strings in bounded chunks;
it rejects noncanonical values and nesting beyond 64 levels without serialising
the entire envelope. Unsafe or oversized captured evidence returns an empty
`plugin_quality_input_invalid` blocker rather than retaining rejected text.

The request binds the root candidate identity, mode manifest and one explicit
`LocalCheckRequestV2` per direct child skill, sorted and unique, all at the root
source revision. Child-path uniqueness and ordering are semantic constraints
enforced by the SDK models and `SchemaRegistry`, beyond structural JSON Schema.
Schema-only validation does not prove these constraints.
Captured manifest descriptions and versions, retained child identity versions,
and presentation image or copy evidence references must pass the composition's
existing public-text checks for credential-shaped text and machine paths.
Unsafe retained metadata returns `plugin_quality_input_invalid` without retaining
the evidence. These pattern checks do not guarantee detection of every secret;
standalone plugin and presentation contracts remain unchanged. Raw or copied
request and result envelopes reject child counts above 128 before recursive
normalisation; structural field limits remain in place too.
The service freshly captures the root, composes
`check_local_quality` for each child in order, then `check_plugin_presentation`,
and recaptures the root before success. It stops at the first blocker and retains
the partial evidence. Changed bytes, modes, settings or images, missing or
unrequested assessments, and a missing presentation request block.

Versions 1–3 support creation and external checks. Version 4 requires update
intent. All versions require supplied content review and reject `mcp.json`. Other ordinary plugin
files are captured in the root candidate, retaining paths, content digests,
byte sizes and modes rather than raw file contents, but
receive no quality assessment beyond the presentation images that settings
reference. Directories are checked only transiently during each capture; an
empty directory's presence or mode is not retained candidate identity.
`assessments` must be a concrete `dict`, not another `Mapping`, keyed by requested
child path. Its combined supplied evidence is bounded by
`PLUGIN_QUALITY_ASSESSMENT_BUNDLE_MAX_BYTES` (32 MiB of compact UTF-8 JSON for the
whole mapping, including paths and separators, checked before any child runs); an
oversized, cyclic or non-dict bundle returns `plugin_quality_assessments_invalid`.
CLI request, assessment and presentation files require an object root. Other
roots and empty inputs return `plugin_quality_input_invalid` with exit status 2
before JSON decoding or service execution. Leading JSON whitespace is accepted;
valid objects retain nested arrays and ordinary grammar/duplicate-member checks.
This avoids decoding an already invalid root, not the bounded input-text read or
every allocation within an admitted object. Direct API blocker codes are unchanged.
CLI JSON decoding also checks nesting at 64 levels and a 4,194,304-node
structural budget before materialisation. This retains admission of the tested
four-child compact assessment bundle below 32 MiB; long strings use constant
scanner state. These resource checks do not replace complete JSON grammar,
duplicate-member rejection or the per-assessment eight-MiB contract.
The service also checks the complete normalized mapping of valid assessments,
including model defaults, before child execution. Malformed individual evidence
still stops at its existing child review stage rather than escaping as an exception.
The same budget is reapplied to the normalized assessments retained in a supplied
`plugin-quality/v1` result, so a forged envelope cannot exceed what the service
admits. Whitespace-padded `package_id`, `source_revision` and digest strings are
rejected before normalization in both requests and results. A
`plugin_quality_source_changed` result may retain an unresolved blocked recapture
or one that differs in content or modes, but a resolved recapture must keep the
selected `package_id` and `source_revision`.
Its retained passed presentation must remain consistent with the initial capture's
settings and image bytes even when the final capture changes.
A successful run recaptures the root several times through the accepted validation
and presentation services to bind source stability and image bytes. For a
maximum-size plugin that is a proportionate input cost, not a measured latency or
memory figure. Sharing one capture needs a snapshot API in those services and is
follow-up scope.
`mutation_performed`, `evaluation_executed`, `execution_authorized` and
`release_ready` are always `false`. A pass is local composition evidence only: it
is not independent artwork approval, release clearance, installation or
runtime proof. Models and schemas check supplied consistency; only the service
recaptures source and derives presentation image references from the captured
settings. The model retains no raw settings, so it cannot prove that a supplied
image set equals the declared references; it checks retained image paths, digests
and sizes against the initial capture. The packaged success schema requires every
evidence member and at least one child; blocker codes, retained stages and the
cross-object comparisons stay model and registry checks.

## Portable plugin validation

The additive `validate_plugin_package` service in `skills_sdk.validation` captures
a root-manifest plugin without executing it or changing its source. Supply a
`Path`, a forty-character source revision and optional `PluginValidationPolicy`
from `skills_sdk.models`. The policy can require nonempty version and description
metadata; neither is a mandatory base-format field. This inspection capability
was accepted in PR #52 and is recorded in the
[task record](projects/sdk-workflow/tasks.md).

The `plugin-package-validation/v1` result retains a `PortablePluginManifest`
projection, all captured file hashes/sizes/ordinary permissions, a separate mode
digest, and each immediate `skills/<name>/SKILL.md` subtree's existing
`SkillPackageValidation`. Invalid child findings remain visible and block the
plugin; deeper nested skills are resources, not automatically discovered skills.
Discovery requires the literal filename `SKILL.md`; lookalikes such as
`SKILL-md` and `SKILLXmd` do not create children or duplicate a discovered child.
An exact entrypoint that is a directory blocks. Retained child file roles must
match their captured relative paths, preserving the standalone role semantics.
Existing standalone APIs do not auto-detect or wrap plugins.

Root `plugin.json` supplies the canonical name and declares
`https://agent-plugins.org/schemas/1.0.0/plugin.schema.json`. Names need not match
the source directory. To preserve the frozen SDK identifier grammar, every
plugin candidate uses `plugin-` followed by the SHA-256 of its exact UTF-8
manifest name as `package_id`. The original name is retained separately.
Byte-content identity covers sorted paths and hashes, including unused overlays,
shared assets and integration files. Permission changes affect
`mode_manifest_sha256`, not the historical content digest; compare both evidence
lanes when consuming a capture.

Unknown root fields and non-object `extensions` produce warning findings and
are ignored. The unknown-field diagnostic lists all unknown keys in sorted,
JSON-escaped form, including misspellings, without their values. It uses one
aggregated warning within the existing metadata parsing budget rather than one
finding per key. Other known fields with wrong types block. The result records which
OpenAI settings object is selected and its canonical JSON digest: an inline
`extensions.com.openai` object replaces the complete compatibility overlay;
otherwise `.codex-plugin/plugin.json`, if present, supplies the object. It never
overrides root identity or component discovery. Settings values are not echoed
or interpreted as permission, artwork or host-compatibility approval.

Capture rejects symbolic links, unsafe resources and special files. It permits
at most 1,024 files, 2,048 total entries, 64 nested directories, 16 MiB per file
and 64 MiB total file bytes; metadata JSON is limited to one MiB, 32 nested
containers and 65,536 inspected values. At most 128 direct skills are assessed.
Parsing uses captured bytes; a second whole capture rejects observed content,
permission or directory changes. These are bounded observations, not a promise
of a filesystem-wide atomic snapshot or protection after validation returns.

`pass` establishes this structural capture only. MCP configuration bytes are
bound but transport validity is explicitly unassessed. Icon decoding/approval,
rights/admission, security, evaluation, wrapping, archive emission, export,
publication and installation remain separate gates. `mutation_performed`,
`execution_authorized` and `release_ready` remain false. Validate the envelope
through `SchemaRegistry().validate("plugin-package-validation.v1", payload)`;
semantic binding checks supplement JSON Schema. This is not a generic receipt
accepted by `parse_receipt`.
The hash-only envelope model and SchemaRegistry check supplied consistency;
they do not prove that selected-settings digests or projected metadata were
derived from actual source bytes. They cannot authenticate source provenance or
reconstruct unavailable bytes. Raw settings are never echoed.

The accepted portable-plugin route includes
`verify_plugin_package_validation(plugin_root, validation, *, source_revision, policy=None)`
in `skills_sdk.validation`. It normalises the supplied full envelope and compares
it with fresh no-follow `validate_plugin_package` capture using the caller's
revision and policy. Invalid, mismatched, stale or unreadable source/evidence
returns a typed blocked result; corrected evidence can recover. Neither a
match nor verification grants execution, permissions or release authority.
Keep any serialised evidence file outside the plugin root; including it changes
the captured candidate. Supply the original capture's explicit policy.
Blocked results retain a valid caller policy even when evidence or the revision
is invalid. Invalid caller policies return `plugin_input_invalid` before source
capture; they cannot override policy through the supplied envelope.
Child candidate IDs remain bound to their directory names even when malformed
skill metadata blocks identity discovery. Invalid directory names retain the
standalone validator's deterministic fallback ID; supplied IDs cannot replace it.
Nested child file sizes must be integers without string or boolean coercion;
this plugin-envelope boundary does not change standalone manifest parsing.
Retained paths must preserve component-kind blockers they prove: a root `skills`
file or descendants beneath file-only `mcp.json` or skill-entrypoint locations.
Empty directory kinds are not retained and still require fresh source assessment.
Raw and copied envelope identities, child names, file hashes and finding codes reject padding
before shared models can trim it. Already-normalised shared objects expose only
their canonical values, not their original input history. Versions and descriptions
retain their existing whitespace semantics. A captured settings overlay must be
selected or superseded by inline settings. Retained MCP files require the explicit
unassessed warning; blocked children and missing required version or description
metadata retain their specific blocker findings even when other blockers exist.
Capture rejects known non-regular files from no-follow metadata before opening
them. Post-open checks remain necessary for races; capture is not an atomic snapshot.
This verifier was accepted in PR #52. Its structural source comparison does not
establish the separate matched evaluation or release gates described below.

The [plugin-first, registry-independent target](workflow.md#managed-release-format)
does not change the implemented APIs below. Standalone-skill validation remains
supported; its evidence is not automatically whole-plugin clearance. Registry
preparation remains local contract composition, not a Tessl transport or a
generic registry client. New plugin and import/export boundaries require the
[explicit compatibility proof](compatibility.md#plugin-first-and-registry-independent-migration-target)
before they are documented as available here.

## Contract families

### Native calibration recovery candidate

The local recovery candidate adds `NativeCalibrationPlan` and
`NativeCalibrationReceipt` in `skills_sdk.models`, plus
`execute_native_calibration` in `skills_sdk.evaluation`. These separate
`native-calibration-plan/v1` and `native-calibration/v1` families preserve the
existing numeric-temperature calibration API. The native plan binds the
candidate, assertions, held-out outputs, requested CLI controls and rubric
digest to the judge identity. Its temperature remains explicitly unavailable.

`CodexCalibrationJudgeAdapter` in `skills_sdk.providers.codex_judge` wraps the
current `CodexJudgeAdapter`. It joins the actual numeric observation to retained
selected-case evidence and delegates cleanup. The delegate still requires its
host result-retention callback. Batch safety admission and candidate/settings
checks precede dispatch; incomplete or failed observations remain blocked.
Policy failures retain completed observations without authorising promotion.

The packaged calibration schemas support structural checks through
`SchemaRegistry` and semantic model validation. Native judge parameters retain
their provider-owned schema boundary. This local candidate does not add live
generator, native matched, whole-plugin quality, authenticated scanner or host
containment proof. Controlled executable results do not establish model quality
or a release decision. Delivery and hosted acceptance remain pending.

**Supplied content review:** `assess_content_review` from `skills_sdk.validation`
checks a `ContentReviewAssessment` against the safely captured current package.
Import that model and `ContentReviewResult` from `skills_sdk.models`. The supplied
review covers description and progressive disclosure in `SKILL.md`, plus every
actual file under `references/`. Each disposition is `clear`, `finding`, or an
owned `gap`. Completed dispositions require declared, digest-bound source
evidence for their own path; evidence for another file cannot satisfy that
disposition. Missing coverage, stale candidate identity, wrong source digests,
malformed assessment, findings and gaps block. Binary references are included
in the review inventory without being interpreted as text.

This service verifies supplied reviewer metadata and source binding. It does
not independently establish accuracy, relevance, freshness, or an exhaustive
gap inventory; `semantic_review_executed` and `promotion_authorized` remain
false. It performs no reviewer or provider call. Source evidence digests are
not proof that an external reviewer actually assessed those bytes. Actual
review adapter execution uses the separate `execute_content_review` API from
`skills_sdk.evaluation`. Supply a trusted caller-owned `OfflineContentReviewAdapter`
with a secret-free local reviewer identity and an asynchronous `review` method.
The adapter receives a `ContentReviewInput` containing candidate identity and
private immutable source bytes. Treat those bytes as untrusted data, not host
instructions. The SDK verifies the returned assessment and detects candidate
drift, invalid results, reviewer mismatch and callback failure. The callback has
a thirty-second deadline enforced by the parent outside the callback's event
loop. A separate thirty-second startup deadline covers child imports and
adapter metadata. An eight-MiB source limit applies after safe capture and
before invocation. Caller cancellation stops the SDK-owned worker and propagates
cancellation to the caller. Cleanup allows at most 250 milliseconds of process
joins before returning; it does not wait for cooperative callback cancellation.

`ContentReviewExecutionResult` records the observed callback invocation and
returned assessment digest. It does not establish general semantic accuracy,
authenticate an external reviewer, or grant promotion. The host owns adapter
trust, sandboxing and side effects. Execution uses Python's `spawn` context,
not `fork`: supply an importable, safely pickleable adapter and protect script
entrypoints with `if __name__ == "__main__"`. Adapter transfer occurs before
the startup timer and is trusted caller code, not a bounded untrusted ingress
operation. Daemon process contexts cannot spawn this worker. Unsupported
transfer or daemon contexts return `unsupported_content_review_isolation`
without invoking the callback. Adapter state changes remain in the child, not
the caller's object. Worker termination does not undo filesystem or other
external side effects and does not guarantee callback `finally` blocks run.
This is deadline isolation, not a security sandbox. The input limit is not a
preallocation memory budget. The SDK
does not load arbitrary plugins, retrieve credentials, or select a paid
provider. The `review-content` CLI only checks supplied evidence; it does not
dynamically invoke this adapter.

**Declared scenario coverage:** `assess_scenario_coverage` from
`skills_sdk.evaluation` audits a `ScenarioCoveragePlan` against the package's
checked ten-case active set. Import the plan and `ScenarioCoverageResult` from
`skills_sdk.models`. A plan binds the exact candidate and scenario-set id,
declares `claims` with `id` and `statement`, maps each claim exactly once to
`case_ids` or `gap_ids`, and declares each gap's `id`, `reason` and `owner`.
Unknown cases, unmapped claims, duplicate ids, stale candidates, or unowned gaps
block. An audit may pass with named gaps while `coverage_complete` remains false.
Neither result authorises promotion or proves that a mapped case actually tests
its claim. This checks the supplied inventory; it does not discover every claim,
review semantic quality, execute cases, or calibrate a judge.

`SkillValidationPolicy` from `skills_sdk.validation` selects optional package
requirements. `required_files=("references/README.md",)` requires those exact
portable relative paths to be readable regular files in the captured manifest.
`check_reference_content=True` checks UTF-8 and nonempty content for Markdown,
text, JSON and YAML references, plus JSON/YAML syntax. Binary references remain
valid resources. These checks reuse the bytes that bind the candidate; they
do not follow symlinks or reread files outside the package. Recognized Markdown
suffixes are `.md`, `.markdown`, `.mdown`, `.mkd`, `.mkdn`, `.mdwn`, `.mdtxt` and
`.mdtext`; suffix matching is case-insensitive. A leading UTF-8 BOM is ignored
when checking textual content. Each textual reference is limited to eight MiB
before decoding or parsing; larger inputs return `reference_content_limit`.
This bounds the syntax parser input, not total host memory usage. Standalone
package capture has separate limits described below.
JSON rejects non-standard constants such as `NaN` and `Infinity`. YAML syntax
validation accepts application-defined tags and multiple documents without
constructing tagged objects; it does not establish application validity or safety.
Incremental YAML parsing stops above 128 nested collections or 100,000 parser
events and returns `reference_content_limit`. These work budgets are not a
wall-clock deadline or a total host memory guarantee.

Apply the policy to `validate_skill_package`, `build_skill_package`, or
`intake_skill_package`. Optional policy defaults are unchanged. Invalid applicable-file policy
returns `invalid_validation_policy`; missing required files and invalid textual
references return finding-specific blockers. These are deterministic checks,
not proof of accuracy, relevance, link freshness, semantic description quality,
or completed reviewer execution.

Standalone validation and build capture at most 16 MiB per file, 64 MiB in
total and 2,048 filesystem resources, including directories. A limit exceeded
during capture adds a `package_resource_limit` validation finding. A blocked
build returns only the first validation finding as its receipt blocker, so an
earlier finding can take precedence. Frontmatter rejects YAML
aliases and merge keys and is limited to 20,000 nodes and 128 composed nodes
along any path, including the root and scalar nodes. Unsupported or excessive
frontmatter returns `invalid_frontmatter`. These
limits apply with the default policy as well. A package accepted before these
limits may now be blocked; the validation and build receipt schemas are unchanged.
For an incomplete blocked capture, the existing candidate digest can describe
only the captured subset; it does not establish a complete package identity.
The frontmatter rules are shared with plugin-child validation and entrypoint
maintenance. Complete-plugin capture has its own separate resource limits.
Standalone captures and manifests also reject names that cannot retain one
identity on supported restore hosts: Unicode-normalisation or case-folding
aliases, colliding parent directories, Windows reserved devices, trailing dots
or spaces, and rewritten path characters. Standalone source validation reports
these names through `invalid_package_path`; manifest validation rejects the same
unsafe state at its model and `SchemaRegistry` boundaries.

- **Archive verification:** import `verify_package_archive` from
  `skills_sdk.packaging`, and `PackageArchiveVerificationPolicy` and
  `PackageArchiveVerificationReceipt` from `skills_sdk.models`.
  `verify_package_archive(path, expected_archive_sha256=..., expected_package_receipt=...)`
  reads a bounded ZIP snapshot without extraction or mutation and returns
  `package-archive-verification/v1` with `pass` or a typed `blocked` result.
  A pass binds observed payload sizes and digests to the manifest and candidate;
  optional expectations compare the archive digest and a built package receipt v2.
  Entry names must satisfy the same portable-restore identity rules as manifests;
  aliases return `archive_path_collision`, while reserved or rewritten components
  return `archive_path_invalid` before manifest or payload proof is emitted.
  Only stored and DEFLATE entries are supported. Unsupported compression and
  malformed ZIP streams return `archive_invalid_zip` before unsafe expansion.
  Use `SchemaRegistry().validate("package-archive-verification.v1", payload)`
  for structural and semantic validation. This additive result intentionally
  remains outside `parse_receipt`, which returns `unsupported_receipt_family`;
  it does not establish provider, runtime, or publication evidence.

- **Inventory:** `PackageInventory`, `PackageInventoryRecord`,
  `PackageInventoryV2`, `PackageInventoryRecordV2`, `ValueDecision`,
  `ValueDecisionV2`, source provenance, rights, ownership, disposition, and
  mantra assessment.
- **Intake and package identity:** `PackageCandidateIdentity`, `SkillIdentity`,
  `PluginIdentity`, `PackageSource`, `PackageOwner`, `IntakeDecision`, and
  `NormalizedPackage`. Use `intake_skill_package` with a
  `SkillPackageIntakeContext` to structurally validate and normalize a local
  standalone-skill directory. The service derives candidate-bound provenance
  from the validated bytes and preserves the caller's explicit identity,
  provenance, rights, and owner-continuity checks in a
  `SkillPackageIntakeReceipt`. It does not copy source, execute package code,
  access a network, establish ownership or rights truth, or admit a package to
  Foundry. Archive intake remains a separate composition boundary.
- **Explicit standalone-to-plugin preparation:**
  `normalize_standalone_skill_package`, `PluginNormalizationMetadata` and
  `PluginNormalizationReceipt` copy one admitted standalone skill into a new
  plugin candidate, generate caller-supplied root `plugin.json` metadata, then
  freshly validate the whole plugin and bind its one child to the original
  intake identity. Source is not rewritten and an existing destination is never
  replaced. The receipt requires `admit`
  caller-supplied provenance, rights, ownership and continuity checks; those
  assertions are not independently authenticated. This route does not normalize
  updates against an existing plugin baseline, combine multiple skills, assess
  visual approval, build an archive, publish, install or clear release:
  `release_ready` is always `false`. Validate its serialized receipt with
  `SchemaRegistry().validate("plugin-normalization.v1", payload)`.
- **Packaging:** `PackageManifest`, `PackageManifestFile`, `PackageReceipt`,
  `PackageReceiptV2`,
  `PackageHardeningPolicy`, and `PackageHardeningReceipt` with typed blockers,
  explicit warnings, and immutable candidate binding. Use
  `build_skill_package` before `harden_skill_package`; hardening consumes the
  receipt and does not rescan the source filesystem. Builders emit
  `PackageReceiptV2`, which binds `package_digest` to the canonical manifest;
  manifest roles must match their canonical paths, and built v2 receipts require
  literal `SKILL.md` plus provenance sources present in the manifest. Registered
  model validation enforces these cross-field relationships;
  `PackageReceipt` preserves the historical `package-receipt/v1` contract for
  compatible readers.

  When `build_skill_package` resolves a candidate, it derives `receipt_id`
  from the package ID and the first 16 characters of `content_sha256`.
  The ID omits the source revision, validation policy and outcome. Do not
  use it as a unique key for build attempts. Retain the policy alongside
  each receipt. Before accepting a build, check that the policy meets your
  requirements, `status` is `built` and the full candidate matches the
  expected package ID, revision and content digest. Validate the v2 receipt
  to check the manifest and its digest.
- **Evaluation:** `ScenarioSet`, `ScenarioCase`, `ScorerProfile`,
  `ScenarioObservation`, `ScenarioCaseResult`, and `EvaluationReceipt`. Use
  `evaluate_scenario_set` to score externally produced observations with a
  deterministic scorer. The service never executes a prompt, provider, or
  package. Unsupported oracles, incomplete calibration, and mismatched
  candidate identities return typed blockers rather than guessed outcomes.
  The additive v2 family (`ScenarioSetV2`, `ScenarioCaseV2`,
  `ScenarioObservationV2`, `ScenarioCaseResultV2`, and `EvaluationReceiptV2`)
  binds observations and receipts to a hardened, secret-free
  `ProviderIdentityV2` and lets
  `evaluate_scenario_set_v2` decide `exact_match` from expected and observed
  SHA-256 digests only. The v1 symbols and `evaluate_scenario_set` retain their
  historical behavior. `ProviderIdentity` preserves the
  `provider-identity/v1` wire contract; provider-bearing evaluation-v2
  payloads require `provider-identity/v2` and do not reinterpret v1 identities.
  `assess_scenario_quality` is a separate pre-execution service over one
  package-local `references/evals.yaml`; it returns `ScenarioQualityReceipt`
  with the applied release thresholds bound in `effective_policy`, and never
  supplies observations or claims that a scenario ran. See
  [scenario definition quality](scenario-quality.md) for its input and policy.
  Explicit `contract_version="v2"` returns `ScenarioQualityReceiptV2` with
  a required ten-case active release set; the default v1 result is unchanged.
  `assess_scorer_quality` and `assess_scorer_calibration` are separate,
  candidate-bound read-only services. Their `ScorerQualityReceipt` and
  `ScorerCalibrationReceipt` check, respectively, strict scorer declarations
  and supplied held-out examples plus raw scorer artifacts. Calibration
  verifies scorer identity, thresholds, declared judge-parameter agreement,
  coverage, and false positives while retaining the applied policy, judge
  parameters, confusion matrix, and rates. Quality receipts retain valid
  declared judge parameters when supplied.
  Neither service runs a judge, turns declared probe IDs into execution evidence, or
  expands the active scenario set.
- **Observed calibration:** `execute_scorer_calibration(plan, executions)` accepts
  an `ObservedCalibrationPlan` and ordered `CalibrationProbeExecution` host
  capabilities. It composes the existing guarded selected-case executor rather
  than importing a provider transport or accepting completed probe claims.
  Every probe runs for the declared trial count, bounded to 128 invocations.
  The first trial uses `provider` and `judge`; subsequent trials require an
  explicit `trial_adapters` tuple of `CalibrationTrialAdapters(provider, judge)`.
  All provider and judge objects must be distinct across the entire batch,
  including across roles. Missing, malformed or aliased schedules block before
  adapter metadata access. The SDK does not clone or reopen host capabilities.
  PR #55 accepted this lifetime repair; controlled proof is not live calibration quality.
  Judges return `CalibrationJudgeVerdict` with bound assertion evidence and an
  actual callback-returned numeric score. The harness retains held-out labels;
  delegates receive only ordinary `SelectedCaseJudgeInput`. Identity/settings
  are checked around the callback; full-batch request and safety preflight
  precedes dispatch. `ObservedCalibrationReceipt` retains a first-stop ordered
  result prefix, invocation count, confusion-policy outcome and typed blockers.
  Callbacks may be controlled offline fixtures: `evidence_scope` is
  `observed_adapter_callbacks`, while `external_authenticity_verified`,
  `mutation_performed` and `promotion_authorized` remain literal `false`.
  Adapter invocation is not proof of externally generated scores or trusted
  ground-truth labels. Calibration probes do not enlarge the ten active cases.
- **Risk and security:** `RiskClassification`, `RiskSensor`,
  `SecurityScreeningResult`, and redacted `SecurityFinding` metadata.
- **Registry preparation:** `RegistryIdentity`, `RegistryPreparationRequest`,
  and `RegistryPreparationReceipt`. Use `prepare_private_registry_candidate` with
  a built `PackageReceiptV2` and its matching `PackageHardeningReceipt` to
  create a deterministic local preparation receipt. The prepared result binds
  the candidate, registry namespace, package/version, manifest digest,
  hardening-receipt digest, and portable evidence paths. Blocked inputs retain
  typed blockers and cannot claim prepared digests. Path-shaped hardening
  evidence remains in blocker `evidence_refs`; other accepted hardening
  evidence is retained only through `source_evidence_sha256` rather than being
  exposed or reinterpreted as a path. Credential-shaped evidence is likewise
  digest-bound and never copied into the receipt. Hardening warnings use the
  same projection: the complete warning is digest-bound, safe portable evidence
  references remain readable, and raw warning IDs/messages are not copied.
  This service performs no registry I/O or publication.
  Credential- or machine-path-shaped request evidence is rejected. Unsafe
  source blocker code/message text is replaced by a generic typed blocker and
  bound through `source_blocker_sha256`; safe source metadata and portable
  references remain readable.
- **Package safety evidence:** `PackageSafetyEvidenceReceipt`,
  `PackageSafetyEvidenceReference`, `PackageSafetyFinding`, and
  `PackageSafetyBlocker`. The receipt binds one exact candidate and the
  canonical manifest `package_digest` from its upstream `PackageReceiptV2` to
  a caller-supplied reviewer adapter and one of four states. The manifest
  digest and the candidate's source `content_sha256` identify different
  artifacts and are intentionally not required to be equal:
  `not_reviewed`, `reviewed_no_issue`, `issue_found`, or
  `metadata_insufficient`. A reviewed-no-issue state requires digest-bound
  evidence and forbids findings; issue-found requires evidence, a warning or
  blocker finding, and typed blockers. Metadata-insufficient requires a typed
  blocker but cannot claim an observed issue. There is no generic `safe`
  field. Draft 2020-12 validates the structural state, shape, uniqueness, and
  public-text constraints it can express. Cross-object evidence membership,
  blocker-reference membership, and primary-blocker equality remain explicit
  semantic invariants identified by schema metadata and enforced by
  `SchemaRegistry.validate`. The contract validates supplied metadata and never
  performs a review, rights decision, admission, provider call, installation,
  runtime action, or publication. A raw safety payload cannot dereference its
  opaque `input_receipt_id`; when a caller has the upstream
  `PackageReceiptV2`, call
  `SchemaRegistry.validate_package_safety_evidence_against_package_receipt`
  to require matching receipt ID, candidate, and canonical manifest digest.
  A raw upstream mapping is first validated through the `package-receipt/v2`
  JSON boundary before that binding is applied.
- **Pre-execution safety:** `PreExecutionSafetyEvidence` and
  `CapabilitySafetyReview` retain actual upstream, review, screening and checklist
  artifacts. `skills_sdk.validation.screen_package_security` uses the existing
  safe package capture to inspect manifested bytes without running the package,
  scanner subprocesses, network requests or credentials. Indicators select
  relevant reviews; they are not proof of exploitability. If recapture exceeds
  a package resource limit, screening returns `package_resource_limit` rather
  than asserting that the source changed. The canonical
  `sdk-capability-checklist/v1` covers content/injection, secrets/privacy,
  filesystem/subprocess, network/external writes, dependencies/binaries and
  tools/privileges. Content and privacy always require review. Script presence
  cannot downgrade filesystem and dependency review to non-applicable; other
  observed capabilities select their corresponding checks. Every non-applicable
  entry still needs a rationale and retained review evidence.
  `skills_sdk.evaluation.assess_pre_execution_safety` assesses bindings and
  freshness; supplying `package_root` also requires actual recapture agreement.
  Its `None` result means that these checks passed, not general security
  approval. Host clocks and freshness budgets are not supplied artifact fields.
  The default maximum review age is one hour, and an explicit host budget must
  be an integer between one second and one day. Reviews cannot predate their
  upstream build or be in the future.
  Both selected-case execution APIs require `SelectedCaseExecutionInput`, which
  wraps the provider input payload and safety evidence without sending safety
  metadata to the provider. Bare payloads block before adapter access. Both APIs
  enforce recapture before provider/judge properties, calls or cleanup. Omitting
  it returns a candidate-bound evaluation blocker. The low-level provider-call
  primitive is transport orchestration, not skill-workflow admission. Supplied
  reviewer claims, external scanner execution, general semantic accuracy and
  complete plugin-bundle security remain separate evidence lanes.
- **Provider execution envelopes:** `ProviderExecutionRequest` records a
  candidate-, scenario-, provider-, safety-receipt-, and input-digest-bound
  request prepared for an external adapter. `ProviderExecutionResult` records
  that adapter's externally observed `completed`, `failed`, `blocked`, or
  `indeterminate` result with output or evidence digests and typed blockers or
  errors. The SDK locally validates this evidence envelope; it does not prove
  that the external provider actually produced the reported outcome.
  Both contracts require `ProviderIdentityV2`, reject raw payload and
  credential fields, and carry literal-false execution/privacy/cost claims.
  A prepared request must bind supplied `reviewed_no_issue` package-safety
  evidence; other safety states cannot authorize preparation. A bound result
  cannot start before its request was prepared. These cross-envelope relations
  require the supplied receipt or request and are enforced by the named
  `SchemaRegistry` binding methods rather than standalone Draft validation.
  Optional usage metadata is an adapter-reported unit count, not billing or
  cost evidence. The SDK validates these envelopes but does not authorize or
  perform provider execution, contact a network, read credentials, evaluate an
  output, or establish provider truth. Replay provenance is optional, but when
  non-null it binds both the prior result ID and the SHA-256 of that prior
  result's complete canonical JSON envelope (UTF-8, keys sorted, compact
  separators). A result cannot reference itself as its replay source.
- **Offline provider-call orchestration:**
  `skills_sdk.providers.execute_provider_call` accepts one revalidated prepared
  `ProviderExecutionRequest`, its private digest-bound JSON input, and one
  injected `TextProviderAdapter`. The adapter descriptor selects complete or
  pull-driven stream mode and is restricted to injected, offline
  `response_generation`; provider identity must match the request. The SDK
  reads only the method selected by the descriptor. Each stream pull returns
  either one `ProviderAdapterChunk` or `ProviderAdapterTerminal`, or a
  `ProviderAdapterBatch` tuple. Batches must contain one to eight events by
  default (never exceeding the configured buffer limit); the SDK checks an
  exact tuple and its length before iterating it, and does not copy the batch.
  A zero buffer limit permits direct events only. A terminal event must be last
  in its batch. Complete, stream-terminal, and typed-failure metadata permits at
  most 256 evidence references, limits each metadata string to 4,096 UTF-8
  bytes, and limits the complete canonical JSON metadata payload to 65,536
  bytes before receipt validation. Oversized metadata is rejected, never
  truncated. The SDK applies the documented input, metadata, nesting, output,
  chunk, event, deadline, and cleanup limits with zero retries. A successful
  `ProviderCallOutcome` keeps complete text private and exposes only a
  `provider-call-result/v1` public result containing digests, counts, redacted
  terminal evidence, adapter-reported usage and cost observations, and its
  request-bound `ProviderExecutionResult`. Known failures become typed terminal
  outcomes; invalid caller or adapter contracts raise `ContractError`.
  Cancellation remains cancellation after a bounded cleanup wait. The default
  scheduler tracks work separately for each call and rejects late output after
  expiry. If cancelled work is still draining, resource cleanup waits for that
  work before calling the adapter hook. The receipt wait remains bounded and
  reports `cleanup_succeeded=false` with `cleanup_failed` when teardown has not
  finished; `cleanup_attempted=true` includes this scheduled teardown attempt.
  Deferred teardown can finish later while the event loop remains running.
  These limits bound receipt return, not termination of arbitrary adapter code.
  Hooks must yield to the event loop; cancellation-resistant hooks may retain
  resources until they finish. Injected clocks own their scheduling guarantees.
  This service does
  not discover adapters, read credentials, contact a network, evaluate output,
  or establish external provider truth.
- **Optional Codex CLI judge (delivery candidate):** Import `CodexJudgeAdapter`
  and `CodexJudgeSettings` from `skills_sdk.providers.codex_judge`. Supply a
  trusted executable, isolated temporary-work parent, frozen rubric, explicit
  model/CLI version and every ambient MCP server name to disable. The host must
  authorise invocation; constructing an adapter grants no authority or budget.
  The host must authorise the actual data and provider destination. Task,
  response, rubric and assertion operands are private prompt fields sent intact
  to that authorised judge, including text that resembles a path or credential.
  Public-metadata redaction protects identities, diagnostics and evidence
  references; it is not prompt sanitisation or permission to send real secrets.
  `assess(task, response, assertions)` returns a numeric observation and digests;
  its rationale and canonical result bytes are private provider output, omitted
  from the observation representation and unsuitable for public logging.
  `judge(inputs)` implements the existing selected-case judge protocol and
  emits `SelectedCaseJudgeEvidence` bound to the candidate, output and assertion
  contract. For `judge`, pass an async `retain_result(ref, bytes)` callback
  that stores the supplied canonical verdict bytes under the supplied portable
  reference and returns `None`. Evidence is emitted only after that callback
  succeeds; the trusted host owns actual retention and access control. The
  callback may be an async function or an object with async `__call__`. It
  must use non-blocking storage awaits and propagate cancellation;
  synchronous callbacks are rejected. Blocking code inside trusted async host
  code is outside the adapter isolation guarantee. Direct
  `assess` also returns those bytes as private `result_json` for host retention.
  The public judge identity binds both native settings and a digest of the
  exact frozen rubric. Identical verdict bytes may share a result reference,
  but different rubrics produce different judge identities. The authorised
  host must retain its rubric privately to reproduce a judgment.
  One adapter supports one active assessment; overlapping calls are rejected.
  Requested shell/web/apps/plugins restrictions, read-only sandbox and ephemeral
  operation are passed as CLI arguments. MCP overrides are limited to 64 unique
  names of at most 64 ASCII characters each, before argument construction.
  Input/output limits are enforced by the adapter. Subprocess-wait deadlines
  are cooperative async limits. Supported scratch storage requires a responsive
  local filesystem: allocation, schema writing and removal run synchronously
  on the caller's event-loop thread. A stalled filesystem can block that loop
  and overrun both native and enclosing orchestration timers. This adapter has
  no hard end-to-end wall-clock bound under filesystem stalls; stronger
  filesystem isolation requires external supervision and is not implemented here.
  Direct `assess` shares one requested native execution
  budget between its version probe and execution. The probe is capped at ten
  seconds and the remaining budget; execution receives only what remains.
  Each subprocess creation await and its pipe exchange share one absolute
  deadline. Expiry before a process handle is returned relies on Python's
  native transport cancellation and direct-child cleanup; it does not establish
  ownership or containment of arbitrary pre-handle descendants. Async timers
  cannot pre-empt synchronous OS spawning or an unresponsive native cleanup.
  An SDK-owned isolated Python supervisor anchors each POSIX process group.
  Its target inherits the data pipes, but not the private control/status
  descriptors. The parent closes control to request teardown; only the live
  supervisor signals its own group, with target creation and stop serialized.
  The parent never signals a saved numeric PID or process-group identifier.
  Bounded versioned status frames distinguish target completion, startup
  failure and supervisor stop. Unexpected supervisor exit or missing stop
  evidence produces a typed blocker. This manages trusted executable lifetimes;
  it is not hardened containment against deliberate group escape, credential
  changes or external interference with the supervisor.
  Each owned process has a separate cleanup bound of five seconds, which may
  extend wall time beyond the execution budget. `cleanup()` closes the adapter,
  cancels active work and waits up to six seconds for owned teardown; it does
  not report success while that work remains active. Cancelling the cleanup
  waiter does not cancel resource teardown again. Caller cancellation remains
  cancellation when teardown fails, with a safe cleanup-code note; the cleanup
  hook reports the typed teardown blocker. Selected-case orchestration
  applies its 30-second overall judge timer, including startup, and one-second
  cleanup timer when the event loop can run. It may cancel an invocation before
  a larger native timeout. This adapter does not extend those shared engine
  budgets or make them pre-empt synchronous filesystem work.
  Configuration, global instructions, hooks, rules and authentication
  remain inherited. Tool-event rejection is retrospective and cannot prevent
  an available tool from acting; the host must verify isolation for its data.
  The adapter supports POSIX process-group cleanup, not Windows. If the
  operating system denies group termination, a process may remain alive.
  A typed cleanup blocker does not prove reaping or containment; the host must
  handle that condition within its own process-management authority. Typed
  failures preserve the first termination cause and retain later cleanup
  failures as typed details; cancellation retains a safe cleanup-code note. Failed,
  incomplete, malformed, tool-bearing and foreign-assertion output cannot
  become evidence. Unknown event types, duplicate JSON members, invalid verdict
  fields and post-completion events produce typed `ContractError` blockers
  without raw output disclosure. Additional ordinary event metadata is allowed.
  Nonzero exits retain only safe category, exit-code, byte-count and digest
  diagnostics in `last_failure`; successful observations are not backend
  identity or sampling attestation. No live provider acceptance is claimed by
  the controlled subprocess tests, including CLI/backend output-schema
  compatibility. A backend schema rejection remains a typed process failure,
  with an `output_schema_rejected` diagnostic when recognised, not evidence.
  `CodexNativeJudgeParameters` is available from `skills_sdk.models` with
  generated schema `codex-native-judge-parameters.v1`. These frozen requested
  settings have structural JSON Schema checks plus integration-model semantic
  checks for portable identities and unique simple ASCII MCP names. Consumers load
  the packaged resource with Draft 2020-12 and `FormatChecker`, then call
  `CodexNativeJudgeParameters.model_validate` for semantic acceptance. This
  provider-specific family is deliberately absent from portable core's
  `SchemaRegistry`; the adapter validates its own settings in the integration layer.
  They explicitly record unavailable temperature control; they cannot
  satisfy existing temperature-bound calibration. No native calibration,
  matched-family or whole-plugin quality integration is included.
- **Selected-case behavioral orchestration:**
  `load_selected_case` validates one case from package-local
  `references/evals.yaml`, including exact mode eligibility, and projects its
  existing acceptance declarations into a candidate-bound `ScenarioSetV2`.
  Use a positive assertion for each mandatory result. For example, this
  fragment rejects a title without the required action even if the judge
  accepts the answer.

  ```yaml
  expected_outcome: text
  acceptance:
    - {type: contains, value: review note}
    - {type: contains, value: restore index}
    - {type: not_contains, value: placeholder}
    - {type: expected_signal, value: Explain why restoring the index fixes the regression.}
  ```

  Each phrase proves presence only. Review semantic quality separately.
  Blank text fails even with optimistic semantic evidence. A completed
  answer missing any required signal fails. Missing judge evidence blocks
  assessment. The loader rejects contradictory literal checks and structured
  output contracts. Structural scenario quality alone cannot grant execution.

  With only `not_contains: placeholder` (the third assertion above), loading
  fails unless the case declares `expected_outcome: diagnostic` for a narrow
  exclusion or `expected_outcome: silence` for exactly zero characters.
  Both controls accept only exclusion assertions. Use a positive check for
  an explicit refusal or a reasoned no-change response. Verify actual file
  state, absence of writes and external artefacts independently against the
  same candidate. A control pass establishes only the declared observation.

  It rejects prompts above the provider input limit. When execution starts, the
  package definition must match its source: `execute_selected_case` reloads it
  and rejects a definition that no longer matches that source.
  `execute_selected_case` composes the existing `execute_provider_call` and
  `evaluate_scenario_set_v2` services for one injected adapter. Semantic
  assertion signals must be supplied through a `SelectedCaseJudgeEvidence`
  artifact bound to the candidate, scenario set, case, provider output digest,
  and a digest of the complete semantic assertion contract. The artifact also
  identifies the judge adapter and its result digest. The host must include the
  portable `judge-results/<judge_result_sha256>` path in `evidence_refs`; the
  SDK does not invent an artifact path. The service never derives
  semantic proof from keyword matches or an unreferenced boolean. Deterministic text
  absence or presence checks remain SDK-owned. Missing adapters, missing judge
  evidence, unavailable output, or identity mismatches return blocked
  evaluation receipts. `SuppliedTextProviderAdapter` is a no-I/O adapter for
  controlled host or test evidence. These APIs prove portable orchestration,
  not live-provider authorization, execution provenance, or model quality.
  `execute_selected_case_with_judge` is an additive Python API for a host that
  supplies both adapters. It validates the selected case and prepared request,
  calls the provider once, then passes that actual private output and the
  complete semantic assertions to a `SelectedCaseJudgeAdapter`. The SDK binds
  returned judge evidence to the output digest and judge identity before its
  deterministic scorer runs. Missing capabilities, unavailable output, failed
  cleanup, judge failure, malformed evidence, and identity mismatches block.
  Judge and cleanup deadlines bound receipt return on a persistent event loop,
  not termination of arbitrary host code: a hook that suppresses cancellation
  may continue after a timeout and overlap cleanup. Hosts must make judge hooks
  cancellation-cooperative or isolate untrusted execution outside this process;
  `asyncio.run` may wait for an uncooperative hook during loop shutdown.
  The host owns credentials, transport, and judge-result persistence; the SDK
  does not verify content behind a logical evidence reference. A supplied-text
  provider remains controlled offline proof even through this API.
- **Runtime-lock planning:** `RuntimeLock` (`runtime-lock/v1`) describes
  candidate-bound intended state for a logical user or project target. Each
  entry binds package and candidate identity, version, package digest, registry
  identity, package and preparation receipt IDs, and an ordered digest inventory
  of portable relative files. Runtime file inventories reject Unicode-normalisation
  and case-folding aliases, colliding parent directories, reserved devices, and
  host-rewritten components before a lock or plan is accepted. `InstallPlan`
  (`install-plan/v1`) describes a
  deterministic `install`, `update`, or `no_change` transition, or a typed
  blocked result. The planner rejects a registry receipt whose
  `input_receipt_id` does not identify the exact package receipt, carries the
  current lock digest as its rollback identity, and always reports
  `mutation_performed: false`. These contracts do not prove an apply attempt,
  rollback, journal, race-safe host mutation, discovery, activation, or runtime
  outcome. A future host adapter must emit those evidence families separately
  without putting absolute paths, credentials, raw logs, or environment state
  into portable core contracts.
- **Runtime execution evidence:** `InstallationResult`, `RollbackJournal`,
  `RollbackOutcome`, `DiscoveryObservation`, `ActivationObservation`, and
  `RuntimeOutcomeReceipt` are additive, adapter-supplied v1 families. They bind
  the exact candidate, package digest, plan, logical target, adapter identity,
  timestamps, and digest-only evidence while keeping installation, rollback,
  discovery, activation, and runtime outcome distinct. Explicit
  `validate_against_*` methods prove cross-receipt equality; standalone Draft
  validation remains structural for those cross-object relations. The SDK does
  not resolve host paths, copy files, invoke a runtime, activate a skill, or
  claim evaluation quality, safety, cost, persistence, or usability.
  Every receipt-shaped runtime observation requires its literal `lane` field;
  omission fails through Pydantic, `SchemaRegistry`, and generic receipt
  parsing rather than reaching an untyped mapping lookup.
  Optional provider-result and evaluation-receipt references are not proof by
  presence alone: callers must use `validate_against_provider_result` and
  `validate_against_evaluation_receipt` to verify the referenced ID, canonical
  digest, and candidate identity.
  `InstallationResult.operation` preserves the planned `install`, `update`, or
  `no_change` transition in the standalone observation. Pydantic and
  `SchemaRegistry` enforce its lock-digest and mutation semantics; Draft
  2020-12 enforces the operation-to-mutation rule, while equality between lock
  digest fields remains a semantic check.

## Matched whole-plugin evaluation

Accepted in PR #53, this bounded S4 implementation does not establish complete
workflow parity or live-provider quality. It provides the public evaluation APIs
`assess_matched_pair`, `execute_matched_calibration`, `execute_matched_lane`,
`prepare_matched_cloud_handoff`, `execute_matched_cloud`,
`execute_matched_regression` and `execute_matched_cloud_regression`.

`MatchedComparisonPlan` requires a `MatchedPluginScope` containing two passing
complete `PluginPackageValidation` captures, including file-mode digests.
Their complete candidate identities must differ; an identical baseline and
candidate is not an improvement comparison. A shared package identifier with
a different revision or content digest remains admissible.
The bounded slice supports one through nine child skills with the same logical
child paths in both variants. It requires exactly ten ordered unique active
cases, per-skill driver coverage for every child, and a cross-skill case when
there is more than one child. Existing `ScenarioCoveragePlan` claims and
mappings must preserve the same objective without open gaps. This verifies
mapping consistency, not the truth or completeness of supplied claims.

Each case has child-bound scorers, selected skill paths and optional shared
reference paths retained by both captures. Both plan admission and runtime
context require eligible Markdown paths and reject hidden evaluation,
scorer, rubric, calibration and held-out paths. References cannot duplicate
the selected children's automatically included `SKILL.md` entrypoints; ordinary
captured files such as root `README.md` remain eligible. Captures retain hashes
and sizes, not source text or encoding proof. Structural plan admission does
not establish readability: source-backed context preparation requires every
selected document to decode as UTF-8 before provider or judge access, otherwise
execution returns a typed blocker. Unselected binary resources remain valid
captured resources. The ten singleton `ScenarioSetV2`
values on each side use `release=False`; together they form the managed active
set, rather than ten independent release sets. Plugin identity properties derive
from complete captures, not caller-supplied parent aliases.
`MatchedVariantCalibrationBundle` binds the plugin candidate and modes to exact
child/assertion/scorer targets. Every target retains observed dimensional
calibration with at least six held-out probes and the shared judge, settings
and rubric. Probes and repeated trials do not enlarge the ten active cases.

Host adapters remain private `MatchedCaseExecution` / `MatchedVariantExecution`
capabilities. Providers implement `MatchedCompleteProviderAdapter` or
`MatchedStreamingProviderAdapter`, including frozen `parameters`; judges
implement `DimensionalJudgeAdapter`, including their own frozen `parameters`.
The first trial uses the variant's provider and judge; `additional_trials`
contains exactly one fresh `MatchedTrialAdapters(provider, judge)` pair for
each later trial. Admission rejects reused adapter instances anywhere in the
lane before host property access. Each invoked adapter receives the existing
bounded single-call cleanup; later unused capabilities remain caller-owned.
Hosts must supply fresh capabilities again for a separate lane execution.
Distinct instances do not prove that a host has avoided aliasing an external
session behind different wrappers; that remains the host's responsibility.
Each `MatchedLaneSpec` requires `generator_mode`, either `complete` or `stream`.
Every variant and trial descriptor must match that frozen mode; mismatch blocks
before that provider callback, without a completed comparison. The mode is part
of the plan digest and retained trial request commitments. Streaming remains
bounded by the provider lifecycle, with source, settings and elapsed-budget
checks at every pull and iterator cleanup on success or rejection.
`PluginExecutionContext` and
`prepare_matched_plugin_context(definition, context)` bind the selected driver,
selected child documents and permitted references to fresh whole-plugin source.
Hidden evaluation, scorer, calibration and rubric documents are excluded from
the generator context. Context paths and source bytes remain private inputs;
portable receipts retain identities and digests instead of source text.

### Check a changed reference layout

Use shared `reference_paths` for controlled matched scoring. Both captures
must contain each selected path. The bytes may differ. Declaring a renamed
guide shared fails even if the other version has an equivalent guide.

For a rename, split or consolidation, keep two separate delivery checks.
Use the verified driver and `PluginExecutionContext` for each version.
Pin each whole-plugin identity independently and retain both returned
probes privately before inspecting the observed generator inputs.

```python
from dataclasses import replace
from skills_sdk.evaluation import prepare_plugin_delivery_probe

before = prepare_plugin_delivery_probe(
    old_case,
    replace(old_context, reference_paths=("references/documentation-quality.md",)),
    variant="baseline",
    expected_candidate=old_identity,
)
after = prepare_plugin_delivery_probe(
    new_case,
    replace(new_context, reference_paths=("references/runbook-review.md",)),
    variant="candidate",
    expected_candidate=new_identity,
)
before.verify_input("baseline", observed_old_payload)
after.verify_input("candidate", observed_new_payload)
```

Supply sorted, unique Markdown paths within the capture. Include every
required part. Recreate the probe and compare it with the retained one
after source or criteria changes. Each probe binds the variant, candidate,
case, checks, ordered document hashes and complete generator input digest.
An input mismatch raises `ContractError`. Only compare against a trusted
probe. The SDK cannot authenticate a caller's observation.

Report these as separate input checks. They establish neither host routing
nor behavioural lift. Record missing host observations as unverified.
Keep models, budgets, cases, trials and scoring fixed for any separate
matched run. If omitting the changed guidance would invalidate the task,
report that the managed route cannot answer that comparison.

### Explicit Codex profiles

`skills_sdk.providers.codex_profiles` exposes `CodexProfileSource`,
`describe_codex_profile`, `compile_codex_profile`, `CodexProfileInvocation`,
`CodexProfiledCompleteAdapter`, `CodexProfiledStreamingAdapter` and
`CodexProfiledJudgeAdapter`. These are an outer, supplied-offline adapter seam;
the portable core does not import Codex or discover host configuration.
PR #56 accepted this seam, not live-provider execution or real-provider settings application.

`CodexProfileSource` holds a logical name and explicit immutable bytes:
`profile_bytes`, optional `provider_bytes`, `catalogue_bytes` and
`defaults_bytes`. Use only `oss-local.config.toml` or `oss-cloud.config.toml` as
the logical name. Unresolved dependencies or effective options block without
ambient fallback. Source and invocation representations omit private byte and
configuration bodies; callers must still keep those bodies out of public logs.

Call `describe_codex_profile(source, model_revision=...)` before constructing
the lane. The returned `ProviderIdentityV2` uses an explicit
`provider/native-model` identity, preserving native model tags without loosening
the frozen URI restriction. Adapter ID `codex-profile-offline-v1` and its digest
bind the logical name, profile bytes, dependencies, supplied defaults and binding
contract version. The model revision is a caller claim, not authenticated model
version evidence. Changed inputs require rebinding the plan and its affected
calibration and execution evidence.

`compile_codex_profile(plan, source, role)` returns an immutable private driver
invocation for `generator` or `judge`. Declared profile settings override selected
catalogue defaults, which override explicit caller defaults. Every required
option must resolve. Temperature and trial count come from the corresponding
frozen lane role. Catalogue paths and disabled MCP launch commands are not
forwarded; the selected model record is supplied directly and optional
integrations remain disabled. This is the bounded SDK adapter contract, not a
claim of complete Codex-version configuration compatibility.

Supply a fresh driver for each adapter and trial. Driver `complete` and `stream`
methods receive `(invocation, request, payload)`; driver `judge` receives
`(invocation, inputs)`. Cleanup retains the existing lifecycle. The adapter
compiles once, then compares immutable source, plan, lane, role and invocation
snapshots around callbacks and stream pulls, rejecting drift without accepting
the returned output. It does not reparse or rehash profile dependencies on each
pull. The adapter passes compiled settings to
the driver; separate proof is needed that a real external implementation applies
them. These APIs do not authorise provider calls, spending or credential access.
Closed option values and malformed provider ports reject at input admission.
Advertised reasoning levels constrain the resolved effort when supplied;
absent capability metadata leaves external effort support unverified.
Permission-profile names remain symbolic driver inputs; resolving host policy
and proving its application remain the driver's responsibility.

Focused tests cover controlled driver delivery, role-specific parameters,
streaming, rejection, recovery and public provider-call cleanup. Controlled local
CLI tests retain fresh profile-bound calibration and ten-case execution in both
modes. The calibration CLI rejects stale configuration, missing profile plans
and mismatched judge settings, then accepts corrected inputs without exposing
held-out labels to the judge. Controlled cloud CLI and installed-wheel local,
calibration and cloud checks prove stale-profile rejection and corrected-input
recovery. These are offline fixtures, not external model-quality evidence.
The existing matched services still own source safety, budget, calibration,
whole-plugin scope and local-to-cloud handoff admission.

Admission requires selected-child safety plus complete
`PluginPreExecutionSafetyEvidence`. `screen_plugin_security` applies bounded
static signatures across captured files; `assess_plugin_pre_execution_safety`
joins fresh source, screening, applicable supplied checklist evidence and
freshness. These are supplied assessments and static screening, not authenticated
independent security review or proof that executable resources are harmless.

Each lane requires explicit `MatchedRunBudget` and `MatchedSelectionPolicy`.
Provider and judge allowances are at most 128 each; elapsed time is checked
before and after callbacks. Expiry stops later admission but cannot cancel a
running callback. A requested reported-cost bound blocks before callbacks
because adapters provide no cost observations; it is not an enforced spend cap.
`MatchedExecutionReceipt.summary` recomputes equal-case-weight descriptive
selection from a completed lane. Minimum repeated-trial coverage, qualifying
confidence, trial-range stability, directional case count and mean threshold
control `candidate`, `baseline`, `unchanged` or `inconclusive`. The summary is a
derived API property, not a serialised receipt field or a statistical guarantee.
Plans whose lane trial count cannot meet the selection policy are rejected
before callbacks. Each case, variant and trial gets a distinct request and
idempotency identity derived from the frozen plan digest and lane. Execution
receipts retain those actual requests and reject swapped or reused trial
identities. Repeating the identical frozen experiment reproduces those identities;
this separates trials within one experiment but does not bypass transport-side
caching or establish authentication across separate runs.

A cloud handoff requires a qualifying local candidate and no unresolved
regressions. Its complete capture becomes the cloud baseline while case scope,
coverage, assertions, input commitments, rubric and selection policy remain
bound. Failed cases require explicit owners and a full ten-case controlled
rerun; closure requires retained passing rerun evidence and unchanged captured
fixture source. All rerun candidate contexts must name the same absolute plugin
root, so the retained before/after capture covers every executed candidate case.
Different source copies block before provider or judge access even when their
initial captures agree; equivalent relative and absolute paths remain accepted.
Baseline calibration commitments also remain frozen across recovery. Corrected
candidate calibration may be rebound, but substituting another passing baseline
bundle changes the experiment controls and blocks both execution and retained
receipt validation. Declaring an owner alone cannot close a regression.

The additive wire families are `matched-comparison-plan/v1`,
`matched-pair-assessment/v1`, `matched-calibration/v1`,
`matched-variant-calibration/v1`, `matched-execution/v1`,
`matched-cloud-handoff/v1`, `matched-cloud-execution/v1`,
`matched-regression/v1`, `matched-cloud-regression/v1` and
`plugin-pre-execution-safety-evidence/v1`. Their corresponding dotted resource
names are available through `SchemaRegistry`; semantic checks supplement JSON
Schema. Callback observations may be supplied offline. They prove neither
external authenticity, live-model quality, promotion authority nor provider
spending. See [CLI input boundaries](cli.md#matched-evaluation) and
[compatibility limits](compatibility.md#matched-evaluation-integration).

## Read-only intake

### Shared Stage 1 intake

`skills_sdk.intake.stage_one_intake(request, verifier=verifier)` is the
read-only Python entry point for the
[Stage 1 algorithm](projects/sdk-workflow/stages/s1/ALGORITHM.md).
Use `StageOneRequest` and the verifier and handoff types in
`skills_sdk.intake.stage_one_contracts`. Repository-backed standalone skills
and skill-only plugins support create, update and external checks.
Plugin updates require a `StageOneBaseline` and a `PluginQualityRequestV4`
with the same ordered child paths. Saved releases and recovery archives
remain outside this route.

Give the request a local root, candidate pin, repository-backed context,
intent and supplied review inputs for the selected quality route. For any
update, provide the known baseline directory and candidate pin. For a plugin,
also pin the mode digest and the ordered child path, candidate and context
records. Child repository paths are relative to the same repository and
revision as the plugin root. The quality request must bind the same subjects,
intent and, for standalone skills, the same capture policy.

Configure `StageOneEvidenceVerifier` in the calling workflow. Its `open_view`
method receives the observed selection and the requested owner and rights
descriptor for each subject. It authenticates the supplied evidence and returns
the effective owner records, scoped attestations, per-file rights,
delegations and applicable ownership decisions. Paths in rights claims are
relative to the captured root. Include a root claim for every captured
non-child file and a child claim for every file in that child's subtree.
`confirm` checks the same selection and evidence version immediately before a
ready result. Return `None` when the evidence service is unavailable. Stage 1
derives the downstream admission flags from the verified view and fails the
attempt if its evidence cannot be confirmed.

The entry point returns `blocked` with its first stopped gate,
`needs_owner_decision` with the pending subjects, or `ready` with the
confirmed evidence version and consumer inputs. For a
`StageOneSkillHandoff`, pass its `root`, `request`, `baseline_root` and
`assessment` to `check_local_quality`. For a `StageOnePluginHandoff`, pass
`handoff.root` and `handoff.request` to `check_plugin_quality` with
`assessments=dict(handoff.assessment_items)`,
`presentation_request=handoff.presentation_request` and
`baseline_root=handoff.baseline_root`. Updates require this prior root
for baseline revalidation. Both consumers retain their own recapture and
quality gates. Freshness describes the instant the verifier confirms the
view. The handoff grants no release authority.

Stage 1 uses in-process request and result types. It adds no persisted
receipt family, JSON Schema resource or CLI route.

#### Bound the caller's wait

Use `skills_sdk.intake.StageOneCaller` from an async calling workflow that
needs a deadline. Reuse one caller for the workflow so its worker limit
applies across attempts. Each `await caller.run(request, verifier=verifier,
timeout_seconds=seconds, cancel=cancel_signal)` uses one monotonic budget.
`timeout_seconds` must be positive and finite. Implement
`StageOneDeadlineVerifier` from `skills_sdk.intake.stage_one_caller` to accept
the remaining `timeout_seconds` on both evidence requests and enforce it in
the adapter.

A result observed before the deadline is the existing Stage 1 result.
Otherwise the caller returns `StageOneAttemptStopped` with `timed_out`,
`cancelled`, or `capacity_exceeded` when all workers are occupied. For explicit
cancellation, create a fresh `asyncio.Future[None]` on the calling event loop
and pass it as `cancel`. Complete it with `set_result(None)` or call its
`cancel()` method to signal cancellation. Once done, the signal stays set and
takes precedence over a result the caller has yet to receive. Native task
cancellation propagates `asyncio.CancelledError`.

Stopped attempts carry no handoff. Late results are discarded, and a worker
keeps its slot until it exits. A rejected submission cannot run on retry
even when the executor queued work before a thread failed to start.
Start a new attempt for a fresh capture and
evidence view. Call `close()` when finished to close submissions while active
workers finish. A deadline bounds the caller's wait. A blocked synchronous
dependency can keep running, including during interpreter shutdown.

### Check the same skill across sources

Use `validate_skill_package` for a folder. For a standalone package ZIP,
pass the built v2 receipt as `expected_package_receipt` to
`verify_package_archive`. This checks the bytes against the expected
manifest and revision. Without that receipt the verifier can establish
internal consistency only. It does not run authoring checks on the ZIP.

For a restored plugin, give `intake_skill_package` the selected child folder
and its repository, saved-release or recovery context. Compare the resulting
candidate with the corresponding child of the plugin. The whole plugin has
its own candidate and permissions digest. Use `check_plugin_quality` to check
the complete tree, including shared resources. A restore conflict stops
quality with `plugin_quality_root_mismatch` before child checks. Correct the
paths and refresh the request and its evidence.

When passing a successful quality capture to `screen_plugin_security` and
`assess_plugin_pre_execution_safety`, supply the same operator policy to
both calls. Quality requires `PluginValidationPolicy(require_version=True,
require_description=True)`. A different policy can invalidate a comparison
even when the source bytes are unchanged.

### Local recovery archive candidate

The local repair adds explicit archive-source families for user-supplied recovery
inputs whose upstream release identity is unknown. `ArchiveSourceSnapshot` binds
the supplied archive SHA-256, plugin version, whole-plugin candidate and modes;
`acquisition` is `user-supplied-recovery` and `upstream_release` is null. Its
canonical `binding_sha256` checks descriptor consistency, not archive origin or
issuer authority. The caller retains acquisition paths and owner decisions in
private task evidence, outside portable receipts. No repository, HTTPS locator
or remote release identifier is fabricated.

`ArchiveSourceProvenance` binds the selected child to that snapshot.
`SkillPackageIntakeContextV3` and `skill-package-intake/v3` use it through the
existing `intake_skill_package` service. `PluginQualityRequestV3` uses
`local-check-request/v4` children and the existing `check-plugin-quality` CLI;
results are `plugin-quality/v3` with `local-check/v4` children. Source is freshly
recaptured; whole-plugin version, modes, selected child and snapshot agreement
remain mandatory. Supplied false admission checks still stop the workflow.

These are local repair contracts pending full validation and delivery. They do
not establish that an attached archive came from a saved platform release.
Archive digest consistency does not verify the original ZIP against its source
tree; the acquisition boundary must retain that mapping. A caller cannot make
an unknown issuer authentic by recomputing a binding digest. Owner assertions,
trusted safety ingress, semantic review, evaluation, publication and installed
runtime proof remain separate. Existing repository and saved-release versions
retain their original restrictions.

### Saved-release source candidate

The local saved-release implementation uses explicit new families rather than
relaxing repository-backed intake. `SavedReleaseSnapshot` records a canonical
HTTPS locator, source and release IDs, version, archive SHA-256, whole-plugin
candidate and mode digest. Its `binding_sha256` is the canonical JSON digest of
all its other fields, including `schema_version`. This detects inconsistent
changes to a supplied descriptor; anyone can recompute it. It authenticates
neither an issuer nor current remote state. A snapshot revision may identify a
documented saved source state; it must not be described as an authoring Git
commit unless that provenance was independently established.

`SavedReleaseProvenance` adds the selected child path and candidate.
`SkillPackageIntakeContextV2` uses `source`, `owner` and `checks`, with no
`source_repository` field. `intake_skill_package` accepts this explicit context
version and returns `skill-package-intake/v2` with a
`saved-release-package-source/v1` and `normalized-package/v2`. It freshly
captures the child and rejects a changed candidate. A normalized source can
still have a blocked admission decision; supplied false checks remain false.

For whole-plugin quality, `PluginQualityRequestV2` adds `source_snapshot` and
uses `LocalCheckRequestV3` children containing the new intake context. The
existing `check_plugin_quality` service and `check-plugin-quality` CLI dispatch
on `plugin-quality-request/v2` and retain `plugin-quality/v2` output, with
`local-check/v3` child results. Root identity, modes, manifest version and every
selected child must agree before child checks. Existing validation, admission,
scenario, scorer, content and presentation gates still apply. Unparseable input
retains the existing generic blocked-output convention.

These are local implementation candidates, not accepted release or live-provider
proof. `SchemaRegistry.validate` applies model semantics to the new resources;
plain JSON Schema cannot compare fingerprints and candidate bindings. Neither
representation nor successful quality composition grants execution, publication,
rights, authenticated-review or installation authority. The original intake v1,
local-quality v2 and plugin-quality v1 contracts remain unchanged and reject
these new versioned shapes. The standalone `intake` and `check-local` CLI routes
continue to require their original v1 context; use the versioned quality route
or the public intake API for saved-source inspection.

### Repository-backed intake

`source_repository` accepts a credential-free `owner/repository` slug, not a
URL or a local checkout path. Raw intake checks must be actual booleans.
Existing `IntakeChecks` instances are accepted using their current boolean
values; any coercion performed before intake cannot be recovered. Pass raw
data to `SkillPackageIntakeContext.model_validate` to enforce this boundary
before coercion. Shared package models retain their existing behavior.

Intake owner, maintainer, and license fields require public strings without
machine paths or credential-shaped text. This screening also applies to
serialized receipts and typed inputs; it does not establish that arbitrary
text contains no private information. Ordinary names, SPDX expressions, and
credential-free public license URLs remain accepted. The generated intake
schema rejects inconsistent admission checks and package types. Candidate
bindings, content digests, and evidence-derived decisions still require
`SchemaRegistry.validate`, as identified by its semantic-validation metadata.

Run this example from the repository root with the pinned environment:

```bash
MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen python - <<'PY'
from pathlib import Path

from pydantic import ValidationError

from skills_sdk.intake import intake_skill_package
from skills_sdk.models import SkillPackageIntakeContext

# Synthetic fixture assertions: replace these with the caller's real evidence.
payload = {
    "source_repository": "jscraik/skills-sdk",
    "source_revision": "1" * 40,
    "source_path": "tests/fixtures/synthetic-skill",
    "source_kind": "git",
    "owner": {
        "owner": "sdk-tests",
        "maintainer": "sdk-tests",
        "ownership_state": "canonical",
        "rights": {
            "basis": "authored",
            "license": "Apache-2.0",
            "evidence_ref": "tests/fixtures/synthetic-skill/SKILL.md",
        },
    },
    "checks": {
        "identity": True,
        "provenance": True,
        "rights": True,
        "owner_unchanged": True,
    },
}
context = SkillPackageIntakeContext.model_validate(payload)
for package_root in (Path(context.source_path), Path("pyproject.toml")):
    receipt = intake_skill_package(package_root, context)
    if receipt.status == "normalized":
        print("normalized:", receipt.candidate.package_id)
        print("decision:", receipt.decision.decision.value)
    else:
        print("blocked:", receipt.blocker.code)
        for finding in receipt.validation.findings:
            print(finding.code, finding.evidence_refs)

# Invalid context fails before the service runs; it produces no receipt.
try:
    SkillPackageIntakeContext.model_validate({**payload, "source_revision": "invalid"})
except ValidationError:
    print("invalid context: ValidationError")
PY
```

The fixture directory produces `normalized`; the regular file
`pyproject.toml` produces a typed package-root blocker. Invalid context raises
`pydantic.ValidationError` before package inspection. A normalized receipt
can still contain a `block` or `needs_owner_decision` decision when supplied
checks are false: normalization does not establish admission or rights truth.
Inspect both status and decision. The synthetic revision above demonstrates
the contract's format; production callers must supply the actual source revision.

The service is always read-only, so it needs no dry-run flag or filesystem
rollback. It does not copy, execute, install, or publish the package. Validate
serialized intake receipts with
`SchemaRegistry().validate("skill-package-intake.v1", receipt.model_dump(mode="json"))` to enforce
structural and model-level bindings. The context schema is registered as
`skill-package-intake-context.v1`; neither family is supported by the generic
`parse_receipt` function.

## Explicit standalone-skill plugin preparation

Managed single-skill releases are explicitly normalized into a separate
complete-plugin candidate. Supply a valid standalone skill directory, a new
destination, truthful caller-owned intake evidence, and root plugin metadata.
The API preserves the source, copies its files and permissions beneath
`skills/<skill-name>/`, creates root `plugin.json`, and captures fresh
whole-plugin validation. The whole-plugin identity covers the new candidate;
its sole child retains the standalone skill candidate identity.

Normalization introduces no plugin dependencies. Before issuing a prepared
receipt, a final no-follow capture checks destination files, bytes, permissions
and directories against the intended output, and checks its directory identity
against the retained opened output descriptor. Capture rechecks each entry's
identity and metadata after traversal. These sequential checks detect observed
drift; they are not an atomic filesystem snapshot.

Preparation requires a caller-controlled destination parent and an exclusive
writer for the operation. Parents owned by another user or writable by group
or others are rejected before creation. Owner and mode checks do not establish
exclusive access through ACLs or exclude other processes running as the same
user. Callers must exclude those writers; hostile concurrent namespace mutation
requires isolation outside this API. Portable directory creation cannot
atomically return the created inode's descriptor. The receipt binds captured
state under this boundary; later changes require fresh downstream validation.
Any retained passing validation, including in a blocked receipt, must bind its
sole child to the original standalone candidate. If destination validation
belongs to another child, the blocker and creation signal remain, but that
unrelated passing validation is not retained as source proof. Packaged JSON
Schema checks structure; the model and schema registry enforce this identity
relationship.

The operation is create-only: unsafe paths, symlinks, and existing destinations
are rejected rather than overwritten. The destination's parent directory must
already exist. On a partial filesystem error, the
receipt reports whether a candidate directory was created so the caller can
inspect and correct it before retrying. A prepared result is not complete
product acceptance, visual approval, archive proof, publication, installation,
or runtime evidence. Updates to an existing managed plugin must retain and
compare a known baseline in a separate update route.

Run from the checkout root with the pinned Python environment. This complete
synthetic example creates a candidate in a fresh temporary directory and removes
that directory on exit. It does not modify the committed source fixture. The
context assertions demonstrate the input contract; they are not verified rights
or provenance evidence for a real package.

```python
from examples.inventory_contract import demonstrate_normalization

receipt = demonstrate_normalization()
if receipt.status == "blocked":
    assert receipt.blocker is not None
    print(receipt.blocker.code)
else:
    assert receipt.plugin_validation is not None
    assert receipt.plugin_validation.candidate is not None
    print(receipt.status, receipt.plugin_validation.candidate.content_sha256)
    assert receipt.release_ready is False
```

Expected output starts with `prepared` followed by the captured plugin digest.
For a blocker, inspect its code and `candidate_created` before retrying; a real
caller must retain any partial output for inspection and select a fresh
destination. The temporary-directory cleanup here is only for this synthetic
example, not a general recovery procedure.


The metadata uses `plugin-normalization-metadata/v1`; the result uses
`plugin-normalization/v1`. Neither is accepted by generic `parse_receipt`.
Use the registered schemas for structural and semantic binding checks.
Metadata admission enforces the canonical manifest's aggregate one-MiB UTF-8
byte limit, including JSON escapes and both required text fields. Structural
JSON Schema provides necessary per-field character bounds; only the model and
`SchemaRegistry` enforce the combined encoded-byte budget.
Prepared receipts require the exact canonical manifest digest, size and mode
`0644`, no host-settings overlay, and exactly the admitted files beneath
`skills/<source-name>/`. Structural schema checks do not enforce this file
closure or authenticate hashes. Original standalone evidence does not record
file modes or empty directories; the service checks their preservation through
live captures, rather than claiming receipt-only proof of them.
An unsupported or unsafe initial capture returns
`standalone_source_capture_blocked`, not an assertion of observed drift.
Before creating a destination, normalization also reserves capacity for the
canonical manifest and `skills/<source-name>/` wrapper. Exceeding complete-output
file, byte, resource or directory-depth limits returns
`standalone_source_capacity_exceeded` with `candidate_created: false`.
Unsafe destination resolution, including Python 3.12 symlink loops, returns
`candidate_normalization_failed` without writing through the path.
Containment also checks live directory identities and parent descriptors, so
different case spellings cannot place output inside the source. These checks
and later recaptures are point-in-time safeguards, not an atomic namespace lock.
`source_changed` means an observed difference in captured source relative to
admitted or pre-copy evidence, including later permission or directory drift.
Correct the responsible input, retain the blocker, and use a fresh destination;
changed source requires fresh intake and downstream evidence.

The additive `skills_sdk.evaluation.check_local_quality` async service accepts
a package path and a `LocalCheckRequestV2` or closed raw request. Keyword inputs
are `baseline_root`, `assessment` and an explicit trusted offline `adapter`.
It returns `LocalCheckResultV2` (`local-check/v2`) with ordered original service
receipts and final source captures. Import request, policy, stage and result
models from `skills_sdk.models`; validate serialized inputs and outputs through
`SchemaRegistry` using `local-check-request.v2` and `local-check.v2`.
Await this asynchronous service inside an existing async caller. This fragment
requires a prepared package path, request and supplied content assessment:

```python
from skills_sdk.evaluation import check_local_quality

result = await check_local_quality(package_root, request, assessment=assessment)
```

Supplied and observed content evidence cannot be substituted for each other.
Declared intake context and coverage plan must match their stage receipts.
This composition does not execute scenario/judge evaluation or authorise
promotion. Callback invocation is recorded only in its separate observed lane.

The agent-facing `skills-sdk check-local` CLI emits the registry-only
`local-check/v1` envelope. Use
`SchemaRegistry().validate("local-check.v1", payload)` to check its ordered,
candidate-bound stage receipts and blocked-stage semantics. It does not
execute provider evaluations or authorize package promotion.
Direct Draft 2020-12 validation checks the required envelope fields, state,
stage count, order, and receipt families. Candidate equality, intake
admission, first-blocker ordering, and nested receipt invariants require
`SchemaRegistry.validate` and its semantic model check.

## Schema validation

`validate_recurring_findings(ledger_path)` and
`validate_pr_sweep_dirty_closeout(repo_root, ledger_path=None,
require_clean=False)` are read-only services exported by `skills_sdk.validation`
and the package root. They return `PrSweepValidationResult` with version
`pr-sweep-validation/v1`, a `pass`, `fail`, or `blocked` status, and actionable
findings. The dirty-closeout result also separates staged, unstaged, untracked,
ledgered, and unledgered repository-relative paths. A ledger never satisfies
`require_clean` for a dirty checkout. These services neither fetch hosted PR
state nor execute any merge or cleanup action.

The supplied recurring ledger is `schema_version: 1` and is checked against
`pr-sweep-recurring-findings.v1`; serialized results can be checked with
`SchemaRegistry().validate("pr-sweep-validation.v1", result.model_dump(mode="json"))`.
Schema validity does not itself prove the recurring-finding fingerprint or
guardrail rule; use the service for those semantic checks.


Use `SchemaRegistry` for packaged JSON Schema structural validation. It also
applies model-level semantic invariants for the supported contract families:

```python
from skills_sdk.core import SchemaRegistry
from skills_sdk.models.package import PackageCandidateIdentity

candidate = PackageCandidateIdentity(
    package_id="example-skill",
    source_revision="0" * 40,
    content_sha256="0" * 64,
)
# package-identity.v1 is the wire identity shape and has no schema_version key.
SchemaRegistry().validate("package-identity.v1", candidate.model_dump(mode="json", exclude={"schema_version"}))
```

The schema registry accepts only known schema names and raises `ContractError`
for an
unknown schema or invalid payload. It adds Pydantic semantic checks for
manifest, provider identity, provider execution, private-registry preparation,
package-safety evidence, runtime lock, installation plan, runtime execution
evidence, receipt, risk, security, scenario, and scorer schemas. The registered
`package-identity.v1` and inventory schemas receive structural validation only;
they do not receive model-level semantic checks. The packaged candidate,
skill-identity, plugin-identity, source, owner, normalized-package, and legacy `intake-decision.v1`
schemas are not registered with
`SchemaRegistry`; when those families need structural validation, load their
packaged JSON Schema resource with a Draft 2020-12 validator configured with
`jsonschema.FormatChecker()` so `date-time` and other declared formats are
asserted, then call the
corresponding Pydantic model explicitly (for example,
`PackageInventoryRecord.model_validate(payload)` for an inventory record).
The new `skill-package-intake.v1` and
`skill-package-intake-context.v1` families are registered as described above.
Validation is read-only: it does not write receipts, contact providers, install
packages, or publish to a registry.

`ProviderExecutionRequest`, `ProviderExecutionResult`,
`TextProviderAdapterDescriptor`, and `ProviderCallPublicResult` are registered
schema families, not generic receipts. Their `schema_version` values therefore fail
closed through `parse_receipt` and must be validated by model or
`SchemaRegistry` name. Cross-envelope claims require the supplied objects:
`validate_provider_execution_request_against_safety_evidence` binds the safety
receipt identity, canonical digest, and candidate, while
`validate_provider_execution_result_against_request` binds the request digest
and duplicated request/result identities, and
`validate_provider_execution_replay_against_prior_result` binds optional replay
provenance to the supplied prior result. Standalone schema validation cannot
establish those external-object relations. Cross-envelope digests use canonical
JSON from the fully validated model's `model_dump(mode="json")`; they do not
hash an adapter's non-canonical input spelling, omitted defaults, or timestamp
offset representation. Replay digests apply that same rule to the validated
prior result model. `parse_receipt` accepts only explicitly registered
receipt wire versions:
`receipt-base/v1`, package receipt v1/v2, evaluation receipt v1/v2, and
`registry-preparation/v1`, `package-safety-evidence/v1`,
`installation-result/v1`, `rollback-outcome/v1`,
`discovery-observation/v1`, `activation-observation/v1`, and
`runtime-outcome/v1`. A prepared
registry artifact maps to the generic
`pass` status while preserving `artifact_status="prepared"`; a blocked artifact
remains blocked. Parsing validates the versioned registry schema and does not
reinterpret older receipt payloads. A reviewed-no-issue safety artifact maps
to generic `pass`; the other three
safety states map to generic `blocked` while remaining available through
`artifact_status`. This mapping does not imply that an adapter ran or that a
package is generally safe. An unknown future or foreign `schema_version`
fails with the typed
`unsupported_receipt_family` error instead of being interpreted through the
generic base receipt schema. Missing or non-string versions fail with
`invalid_receipt_schema_version`.

`runtime-lock/v1` and `install-plan/v1` are registered for structural and
Pydantic semantic validation but are not generic receipts: generic receipt
parsing must not reinterpret intended runtime state or a non-mutating plan as
evidence that installation occurred.

### Trusted local review before matched execution

`skills_sdk.evaluation.local_review_admission.execute_reviewed_matched_lane`
is an additive Python entrypoint for hosts requiring independently authorised
source review before the existing matched executor. Supply the normal plan,
lane, calibrations and ten paired executions, plus keyword-only
`authority=LocalReviewAuthority(policy, host)`. It returns the existing `MatchedExecutionReceipt` after
all original execution gates; review-admission failures raise `ContractError`
before provider or judge property access.

The caller constructs `LocalReviewPolicy` and one `LocalReviewExpectation` per
distinct whole-plugin candidate, covering both variants. These frozen Python
dataclasses are host configuration, not portable receipts. Policy binds the
plan digest, operation, purpose, complete file and mode commitments, exact
native Codex thread/turn/final-message identities, completion time, event bytes
and report text. Report hashing uses UTF-8 text followed by one newline.
The host operation lasts at most 600 seconds; review age is at most 3600
seconds from actual completion. Retrieval never resets that age.

The trusted `LocalReviewHost` implements `resolve_review(expected)` and
`consume(operation_id, policy_sha256)`. Resolution returns at most 256 KiB of
the exact native event bytes. The host independently obtains the event and
chooses issuer, scope and report disposition outside package data. The SDK
checks the commitment; it does not decide whether natural-language findings
have been resolved. A host must not authorise a report with outstanding
applicable findings. Package metadata, a report file or a supplied boolean
cannot select or substitute this host capability.

The event must be a JSON object that meets these rules:
- It has no duplicate keys at any level. The top-level object must not contain `policy` or `resolver`.
- `thread.kind` must be `codex`, and `thread.id` must equal `thread_id`.
- Exactly one turn must match `turn_id`. That turn must have status `completed`, a null `error`, and an integer `completedAt` equal to `completed_at`.
- Exactly one item in that turn must match `message_id`. That item must have type `agentMessage`, phase `final_answer`, and string `text`.

Consumption must atomically reject reused operations across process restarts.
Only exact `True` admits first use. Missing, uncertain or failed consumption
blocks the strict route. Host `OSError`, `RuntimeError`, `AttributeError`,
`KeyError`, `IndexError`, `TypeError`, `ValueError` and `RecursionError`
exceptions become `ContractError` with code `local_review_admission_failed`.
An existing host `ContractError` passes through unchanged, including its code.
Other host exceptions propagate without entering the executor.
An operation stays spent when later checks fail; inspecting state
and authorising a new operation belongs to the host. Do not clear consumption
state merely to retry. Source is rechecked around host calls, including after
consumption. Existing matched preflight still checks calibration, safety,
settings, budgets and the complete batch.

This interface does not provide native event retrieval, replay storage,
credentials or a sandbox. Hosts must bound their callbacks and preserve the
independent policy boundary. Static screening, scanner coverage, permission
deltas and containment remain separate obligations. Success does not grant
model execution, publication or installation authority, and does not accept a
lifecycle stage. Direct `execute_matched_lane` and supplied safety APIs retain
their existing unauthenticated-evidence semantics; they do not satisfy this
strict review-authority requirement.

The package's `__all__` exports and the versioned files under
`src/skills_sdk/schemas/` are the compatibility surface. Add a focused test
and update the schema when changing a public contract.

### Whole-plugin local build and hardening

The additive `skills_sdk.packaging.build_plugin_package(root,
source_revision=...)` API captures a versioned root `plugin.json`, every
included file, direct child skill scopes and captured file permission modes. It
returns `PluginBuildReceipt` (`plugin-build/v1`). Its `build_digest` binds the
complete validation envelope, including the separate mode ledger. It is a
local manifest build, not an emitted archive. Missing version, invalid source
or blocked child validation produces a blocked receipt with retained findings.

`harden_plugin_package(root, build_receipt, presentation_request=..., policy=...)`
recaptures source, runs the existing presentation checker over exact supplied
image/copy approvals, then confirms the capture again. It returns
`PluginHardeningReceipt` (`plugin-hardening/v1`), retaining its build, fresh
capture, policy, presentation result and all derived blockers. Changed captured
file contents or file modes, stale approvals, private paths, exceeded budgets, group/world-writable files
and a missing required root README block this local path. The default policy
requires README; only that documentation check and numeric budgets are
configurable. Presentation and its supplied rights assertions cannot be waived
through this policy. These checks do not authenticate the approval producer.

Both families are packaged schemas with semantic `SchemaRegistry` validation
and generic `parse_receipt` projection. Structural JSON Schema alone cannot
recompute digests or cross-bind every nested record. Typed or copied objects
are revalidated at supported ingress boundaries. Source freshness is observed
at the captures; this is not a filesystem lock or a promise against changes
after the operation returns. Ordinary directory permission modes are not retained
by the capture and are outside this freshness check.

All mutation, archive-emission, publication, execution and release flags remain
false, including after hardening passes. This path does not establish quality,
security/evaluation acceptance, independent artwork/rights review, archive
round-trip, registry coordinates/readback or installation. Those require their
own evidence. Standalone `build_skill_package` and `harden_skill_package` and
their frozen receipt families retain their existing behaviour. No whole-plugin
CLI, exporter or registry adapter is added by these APIs.

### Whole-plugin archive emission

`skills_sdk.packaging.emit_plugin_archive(root, hardening_receipt)` returns
deterministic, uncompressed ZIP bytes in memory. It requires a passing
whole-plugin hardening receipt and checks the source file inventory, SHA-256
digests and ordinary file permissions before and after emission. It preserves
regular file bytes and modes, including executability. Empty directories are
rejected because the receipt does not represent them. Paths that collide after Unicode normalisation and case folding are rejected.
Windows reserved device names, trailing dots or spaces, and characters rewritten
or rejected during Windows extraction are rejected before emission.
Directory permissions are outside the contract. A typed `ContractError` reports unsafe source,
blocked hardening and drift. The bytes carry no release or publication authority.

### Native dimensional calibration and supplied comparison

`skills_sdk.evaluation.execute_native_matched_calibration(plan, rubric, executions)`
accepts a `NativeCalibrationPlan`, a `MatchedComparisonRubric` and fresh
dimensional host callbacks. Each callback receives actual provider output and
the frozen rubric, never held-out labels. Its result is a
`NativeMatchedCalibrationReceipt`, binding complete dimensional rows, weighted
scores, native settings and the canonical JSON rubric digest. Existing scalar
Codex adapters do not implement this dimensional capability and are rejected.

The service admits the whole source/request/safety batch before reading
capability properties. It checks all provider and judge interfaces before
dispatch. Reuse, stale settings, missing dimensions and cleanup failures block;
partial results retain only completed observations and honest invocation counts.

`NativeMatchedCalibrationTarget` and `NativeMatchedVariantCalibrationBundle`
retain exact child, assertion and scorer targets for each captured plugin.
`NativeMatchedComparisonPlan` freezes their digests, native judge identities,
the ten active cases and the existing minimum repeated-case selection policy.
Native settings describe one fresh judge call. They do not reduce the matched
generator's required repeated-case coverage or establish that it ran.

`skills_sdk.evaluation.assess_native_matched_pair(plan, lane, calibrations, baseline, candidate)`
accepts baseline and candidate bundles in that order and two supplied dimensional
judgments. It returns `NativeMatchedPairAssessment` with `status="assessed"`
only after exact plugin, mode, target, scorer, rubric, settings and bundle-digest
joins. Rejected inputs return `status="blocked"`; the return type alone does not
establish that those joins passed. The retained judgment digest binds every
dimensional row and its underlying evidence.

The four additive `native-matched-*/v1` families have packaged schemas and
explicit `SchemaRegistry` semantic validation. They are not generic receipt
dispatch entries. Supplied assessment remains `execution_performed: false` and
`promotion_authorized: false`. Inert callback proof does not establish a live
Codex dimensional driver, authentic labels, matched live execution, cloud
feedback, quality clearance, publication or installation.

## Native supplied-calibration quality bridge

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:172556d167e5f2ce493c4198b3afbf408f334b8dd1da8beaddeca2a28dc5fd10 -->

[PR #147](https://github.com/jscraik/skills-sdk/pull/147) merged the local
native-quality bridge, which adds `NativeLocalCheckRequest` and
`NativeLocalCheckResult` (`native-local-check-request/v1` and
`native-local-check/v1`). Set the request's required `schema_version` to
`native-local-check-request/v1`. Store an already supplied
`NativeCalibrationReceipt` in the request's `calibration` field, then pass the
request to `check_local_quality`.

<!-- /coderabbit-ai-generated:v1 -->
The explicit native scorer declaration uses
`skills-sdk.native-scorer-quality.v1` in `references/evals.yaml` and
`CodexNativeJudgeParameters`, including the unavailable temperature control.
The workflow joins the exact expected plan, candidate, scorer identity, native
settings, threshold and ordered declared probe IDs. It retains the observation
and checks its derived summary when receipts are read back.

This profile reuses the existing intake, source, coverage, content-review and
final recapture stages. Missing, failed or mismatched calibration stops before
content review. Existing local-check v2/v3/v4 requests reject the native `calibration` field;
their numeric-temperature and file-bundle semantics remain unchanged.
This first profile uses the v1 intake context and has no CLI or whole-plugin
native entrypoint. It performs no calibration or provider calls. Supplied
callback evidence does not establish external authenticity, release readiness,
publication or permission to execute. Hosted acceptance remains pending.

## Managed plugin inspection

Use the same read-only inspection as [the installed command](cli.md#check-managed-plugin).
Supply the approved profile independently of the files being checked.
Run this example at the root of a clean Skills SDK checkout.

```python
import subprocess
from pathlib import Path

from skills_sdk.core.schema_registry import SchemaRegistry
from skills_sdk.host.managed_report import Expectations, inspect
from skills_sdk.validation.developer_metadata import DeveloperProfile

plugin_root = Path("plugins/skills-sdk-authoring")
source_revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
developer = DeveloperProfile("Jamie Scott Craik", "jscraik@brainwav.io", "https://jscraik.com", "Developer Tools")
expected_profile = Expectations(developer)
report = inspect(plugin_root, source_revision, expected_profile)
payload = report.payload()
SchemaRegistry().validate("managed-plugin-report.v1", payload)
print(report.root.status, payload["mechanical"], payload["outstanding"])
```

Pass a `Path` as `plugin_root` and optionally as `delivered` to compare a
supplied copy. For mixed categories, use
`Expectations(developer, skill_categories=(("skills/build", "Developer Tools"), ("skills/plan", "Productivity")))`.
Include every direct skill exactly once. The default reader uses the captured
bytes. An optional `read` callback must return the same metadata bytes.

The [report model](../src/skills_sdk/models/managed_plugin_report.py) preserves
the numbered row keys in `payload()`. Validate a complete report or its
JSON payload. Both validation and export recheck child maps. A pass requires
complete mechanical coverage, including the same child paths in rows 1 and 4. Capture errors
carry an empty `mechanical` object. The report grants no approval.

## Managed plugin admission

Start from the intake request and fresh safety evidence. The operator
supplies trusted adapters outside the plugin. Each attempt runs one fresh
inspection and matches the candidate, file modes and child paths to the
verified intake. The service never consumes a saved inspection report.
Supply the package directory without `.git` metadata. Only checkout
inspection and copy comparison exclude the root `.git` entry.

The following async example assumes the operator has configured the verifier,
the local image and its database expiry, the request and the safety evidence.

```python
from skills_sdk.host.managed_admission import ManagedPolicy, admit_managed_plugin
from skills_sdk.host.skillspector import SkillSpector

# In an async caller with independently configured inputs
scanner = SkillSpector(local_image_id, database_expiry_utc)
policy = ManagedPolicy(verifier, expected_profile, scanner)
decision = await admit_managed_plugin(intake_request, safety_evidence, policy)
if decision.ready:
    print("Eligible for evaluation preparation")
else:
    print(decision.stage, decision.reason, decision.missing)
```

The caller receives the stage, reason and missing obligations. The trusted
verifier handles the full review evidence, including local paths.
If intake, admission or quality workers are busy, the service returns
`admission_capacity_exceeded`. Retry when a worker becomes available.
For `admission_worker_unavailable`, restore worker availability and start a
fresh attempt. A rejected submission cannot run on the next attempt.
For `skillspector_image_unpinned`, pin the scanner image by digest.
For `skillspector_database_stale`, obtain or build a verified scanner image
with fresh OSV data at `/opt/osv-db`. Pin its new SHA-256 digest and set
`database_expires` to the verified expiry of that bundled database.

1. Supply a repository `StageOneRequest` with plugin and child pins, supplied
   assessments and presentation evidence. Updates use the version 4 quality
   request and a live `StageOneBaseline` in a separate directory. Two paths
   to the same directory block with `stage_one_baseline_mismatch` at intake
   or `plugin_quality_baseline_mismatch` at quality. Keep the same ordered
   child paths.
   A change in membership requires separate review and remains unsupported.
2. Use the `expected_profile` above. Quality checks every child and presentation,
   then asks the verifier for independent evidence of icon rights, licence
   rights, source mapping and README review. Disclosure, independent design,
   reference accuracy and trigger accuracy each require evidence per skill.
   A missing review stops the handoff before scanning.
3. Supply fresh `PluginPreExecutionSafetyEvidence` from the strict validation
   policy. The service verifies it before scanning and again before handoff.
   After final review and safety screening, the service reads the live tree
   again and compares its root identity, file hashes, directory paths and
   permission modes with the inventory from inspection. It checks evidence
   freshness again without repeating the checklist or metadata callbacks.
   Adding an empty `tests/` directory during review leaves the candidate
   digest unchanged. Admission returns `mechanical_checks_blocked` at stage 03.
   Run inspection again to see the row 8 finding. Fix it before retrying.
   The service compares the complete permission inventories and requires renewed
   approval for additional authority. A changed file or mode also requires
   review of the update.

Implement `ManagedVerifier` on the operator side. Authenticate ownership with
the existing deadline verifier. For each exact capture, `permissions` returns
a frozen set of scoped grants covering commands, hooks, dependencies, tools,
destinations and data access. Return `None` for unknown coverage. For each
`Review`, `verified` returns only the names backed by current independent
records for that candidate, intent, baseline, modes, children and evidence.
Recheck the ownership version, reviewer authority, expiry, findings and
scanner provenance. Never echo requested obligations as approvals.
Keep the review object private. It can include local paths and raw evidence.

Both callbacks take a keyword-only `timeout_seconds` argument. Set each
adapter's I/O deadline from this remaining budget and raise `TimeoutError`
when the deadline expires. `ManagedPolicy.intake_timeout` caps each callback
and the wait for plugin quality. If quality times out, stage 02 returns
`evidence_unavailable`. The service also applies the remaining stage deadline.
It discards late responses and keeps the worker slot occupied until the
adapter returns, so implementations must enforce the budget in their own I/O.

Use a trusted local Docker image ID pinned by SHA-256 with
[NVIDIA SkillSpector 2.14.0](https://github.com/NVIDIA/SkillSpector/tree/v2.14.0)
and verified [offline OSV data](https://github.com/NVIDIA/SkillSpector#offline-osv-snapshots)
under `/opt/osv-db`. The operator verifies image contents and supplies the
database expiry. The SDK disables pulls, network access and model use. Each
child runs against a read-only snapshot. The service requires one fresh
report for each verified child. Missing, duplicate or unrelated reports
return `skillspector_incomplete` before final review. If container removal
fails, the process retains the container name and retries cleanup before
reusing that slot. Check the Docker daemon and any remaining containers
before restarting the process. Review root files separately. Require Codex Security
evidence and resolve findings independently of the numeric score.

Correct the named problem and rerun with fresh evidence. A ready decision
allows evaluation preparation only. Preserve provider approval, budget,
final Snyk Agent Scan, staging, publication and runtime checks.
