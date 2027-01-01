# Compatibility

## At a glance

- **Runtime.** The SDK targets Python 3.12. See the [dependency and platform requirements](#runtime-and-dependency-floor).
- **Versions.** Add optional fields without changing existing meaning. Changes to required fields, enum values or semantics need a [new schema version](#contract-policy).
- **Validation.** Packaged JSON Schema checks wire shape. Registered contracts can apply further model checks through [SchemaRegistry](api.md#schema-validation).
- **Evidence.** A local result proves its own check. Provider execution, publication and installation require [their own candidate-bound evidence](#separate-evidence-lanes).

Use the [contract family details](#contract-family-details) for specific
schemas and dispatch rules. For adoption, see the
[managed release target](#plugin-first-and-registry-independent-migration-target)
and [migration proof](#workflow-migration-proof). For provider work, see
[calibration contracts](#observed-calibration-contracts),
[matched evaluation](#matched-evaluation-integration), and the
[local native calibration candidate](#local-native-calibration-recovery-candidate).

## Runtime and dependency floor

- Python `>=3.12,<3.13`.
- Pydantic `>=2.11,<3` for typed contract models.
- JSON Schema Draft 2020-12 for packaged schemas.
- The repository's pinned `uv.lock` is the reproducible development toolchain.
- Filesystem package validation requires descriptor-relative, no-follow
  traversal support. Unsupported platforms return a typed blocker instead of
  weakening the symlink and special-file boundary.

Filesystem validation hashes one descriptor-captured view and rejects observed
file or directory changes during traversal. This is a best-effort quiescence
check for locally controlled source, not a transactional snapshot against a
privileged concurrent writer. Promotion callers must validate an immutable
source revision or prepared snapshot when adversarial concurrent mutation is
in scope.

The host-facing `runtime-copy-comparison/v1` and
`entrypoint-maintenance-result/v1` JSON families are versioned public result
contracts with packaged Draft 2020-12 schemas. Additive optional fields require
a compatible schema update; incompatible shape or meaning changes require a
new schema version.

## Separate evidence lanes

The SDK's local contract and schema checks do not prove provider execution,
runtime installation, Tessl publication, or installed behavior. Those lanes
must bind the same candidate identity and report their own evidence.

The PR-sweep validators provide portable SDK API and CLI equivalents for two
Agent-Skills local checks. Source assessment is pinned to Agent-Skills revision
`532962c65ef0549d16168c0e899c9cb8dc032188`:
`Skills/agent-ops/pr-green-sweep/scripts/validate_recurring_findings.py` and
`Infrastructure/scripts/validation-and-linting/validate_pr_sweep_dirty_closeout.py`.
The source recurring-finding test family
`Infrastructure/tests/test_pr_green_sweep_recurring_findings.py` passed 12 cases
using the SDK test interpreter with bytecode and pytest cache writes disabled.
On one disposable Git fixture, the source and SDK dirty-closeout CLIs both
returned pass for clean, fail with `primary_worktree_dirty` for a modified
tracked file, then pass after restoration. SDK regression fixtures separately
cover the recurring guardrail's accepted, rejected, and corrected forms.
This is bounded source-parity evidence, not consumer cutover or full PR-sweep
workflow equivalence.

The recurring validator retains the source ledger's schema version and
three-occurrence guardrail semantics. The dirty validator retains the
distinction between ledgered dirt and a clean checkout. Deliberate differences:
the SDK requires an explicit repository root, returns versioned portable
results with exit `2` for rejected or blocked input instead of the source
scripts' exit `1`, redacts host paths and untrusted values, and blocks unsafe
Git status inspection rather than executing configured helpers. It does not
run the source environment wrapper, hosted PR review, readiness receipt,
thread resolution, merge, or cleanup. Installing and repointing the consumer
skill remains separate cutover proof.

## Contract policy

Every versioned Pydantic model carries a `schema_version` where the contract
defines one. The `package-identity.v1`, `package-source.v1`, and
`package-owner.v1` JSON schemas intentionally accept the bare wire shape
without that envelope field.
`receipt-base.v1` requires `schema_version` and is not a bare-shape exception.
Use the corresponding model dump when a versioned payload is required. Unknown
model fields are rejected, portable paths are validated at the boundary, and
candidate-bound evidence keeps source revision and content digest together. A
validation failure is an explicit blocker; there is no waiver or suppression
path.

Within the `0.1.x` line, compatible additions may add optional data without
changing the meaning of existing fields. Changing required fields, enum
values, semantic invariants, or schema meaning requires a new schema version,
updated fixtures, and a compatibility note. Tests and the generated schemas
are the executable compatibility proof.

### Candidate identity across package formats

Keep the same package ID, revision and content digest when moving an unchanged
skill between a folder and an archive. The content digest still covers each
path and file hash in path order. The manifest digest, ZIP checksum and
plugin permissions digest have separate meanings. The wire fields and
schema versions are unchanged.

- Capture sorts files. Validation evidence, manifests and runtime locks must
  already be in that order. A recomputed digest cannot legitimise a reordered
  list. File and parent directory names must stay distinct on restore.
- A passing skill validation, built v2 receipt or verified package ZIP needs
  the literal `SKILL.md`. File roles must match paths and manifest provenance
  must refer to included files. Historical v1 receipts keep their original
  digest rules. A blocked validation can retain a partial capture for diagnosis.
- Count declared name and description lengths before trimming. Invalid
  frontmatter cannot supply a skill identity. A separate policy failure can
  retain a valid identity and its candidate.
- Supply exact candidate fields, file hashes and integer byte counts in
  validation, v2 build and ZIP evidence. A JSON number such as `1.0` counts
  as one byte. Strings, booleans and fractional counts are invalid.
  Check typed receipts before serialising them. Conversion to JSON can turn
  a boolean into an integer. A reader cannot recover discarded input.
- Supply candidate fields without surrounding whitespace in intake receipts
  and install plans. Install plans also reject padding in package names and
  digests. The Python models trim surrounding spaces and line feeds from
  `version` on the plan and its proposed entry, and from plan and receipt IDs.
  For those IDs, the SDK’s `SchemaRegistry` rejects surrounding spaces but
  accepts a single trailing line feed (`\n`). To detect padding, check
  `value == value.strip()` on each raw ID before constructing a Python model.
- For saved releases and recovery archives, the selected path must be
  `skills/<package_id>` and its revision must match the root. Correct the
  source and capture it again before reusing a request.

The [cross-format tests](../tests/test_package_identity.py) exercise the
models, schema registry and services. Structural JSON Schema alone cannot
recompute a content digest or check a tree for restore collisions.

### Assessment identity

Use `skill-package-assessment/v1` for a history of validation and build
attempts. An unchanged skill can pass one policy and fail another while
both build receipts share a receipt ID. Keep both results by assessment ID.
Retries receive a new attempt ID even when every input is unchanged.
The candidate tuple and package receipts v1 and v2 remain unchanged.
An old receipt alone cannot establish the policy or attempt.

The schema checks structure. The model and `SchemaRegistry` also check
the assessment digest, the required and completed checks, the remaining
obligations and agreement between validation and build. The validation
holds the candidate and all findings. A blocked attempt can have no
candidate. A completed validation can still require correction.

### Contract family details

`package-archive-verification/v1` is an additive, read-only verification
result. It binds ZIP payloads to their manifest and candidate, with optional
archive-digest and package-receipt/v2 comparisons; it does not establish
installation or publication. Stored and DEFLATE entries are supported;
BZIP2, LZMA, and other methods are rejected before payload reads to preserve
bounded decompression. Malformed ZIP data returns typed blockers.
Manifest bytes must match the advertised length and satisfy the packaged
manifest schema before model conversion. Local and central compression headers
must agree. Fixed-size reads support large integer policy limits without
passing those limits directly to platform-sized read arguments.
EOCD-like bytes in ZIP comments are handled after locating a unique nonempty
central directory; competing nonempty directories fail closed. Only the
in-memory parser view omits the comment; the archive digest
still covers all original bytes, and the source archive is not changed.
Validate this family with `PackageArchiveVerificationReceipt` or
`SchemaRegistry` using `package-archive-verification.v1`. The generic
`parse_receipt` dispatcher intentionally returns `unsupported_receipt_family`
for it. Existing package-receipt/v1 and v2 parsing is unchanged.

`skill-package-intake/v1` and `skill-package-intake-context/v1` are additive
contracts for read-only normalization and its caller-supplied context. They
do not reinterpret existing package, intake-decision, or receipt families.
`SchemaRegistry` validates them using `skill-package-intake.v1` and
`skill-package-intake-context.v1`, including their model-level invariants.
Neither belongs to generic `parse_receipt` dispatch: context payloads and both
normalized and blocked intake receipts fail with `unsupported_receipt_family`.
Use the intake models or registry directly; normalization is not admission,
installation, or publication evidence. Existing supported generic receipts
retain their dispatch behavior.

Intake rejects repository locators outside the documented `owner/repository`
slug form and rejects non-boolean raw checks before coercion. Prevalidated
shared check models retain their current values; intake cannot recover their
original inputs. Blocked receipts with a retained validation identity must bind
that identity to their candidate. These intake-local invariants do not change
the shared package, check, or validation contracts.

Intake receipt construction revalidates nested typed evidence, including
models inside mappings or sequences, just as it validates raw payloads.
Preconstructed shared models do not bypass their field constraints at this
receipt boundary; shared model configuration remains unchanged.
Evidence sequences use lists or tuples. Other iterable inputs, including
iterators and deques, are rejected rather than passed to nested coercion.
Cycles and nesting beyond the registry's 100-level JSON boundary fail validation;
repeated references without cycles remain valid. Intake always requires a
valid source revision, so even blocked intake retains its resolved candidate
and decision. Shared validation may still return an unresolved candidate for
an invalid revision; such a result cannot become an intake receipt.
Top-level intake context and receipt instances are revalidated on entry too;
passing a preconstructed instance does not bypass these intake constraints.
The generated intake schemas enforce the same repository slug grammar,
including rejection of trailing newlines. `build_intake_decision` revalidates
typed candidate and check inputs before projecting a decision; forged shared
instances cannot bypass the intake boundary or coerce non-boolean checks.
Repository slugs are checked before whitespace stripping or byte decoding;
direct model and service callers cannot normalize invalid raw locators.

Local whole-plugin updates use `plugin-quality-request/v4` and
`plugin-quality/v4`. Pass a separate prior tree with `--baseline-root`.
Its package ID and ordered skill paths must match the current tree.
Versions 1–3 retain their create and external-check contracts and reject
a supplied baseline. A passing v4 result grants no release authority.

The local archive-source repair adds `archive-source-snapshot/v1`,
`archive-source-provenance/v1`, `archive-package-source/v1`,
`normalized-package/v3`, `skill-package-intake-context/v3`,
`skill-package-intake/v3`, `local-check-request/v4`, `local-check/v4`,
`plugin-quality-request/v3` and `plugin-quality/v3`. Unknown upstream release
identity stays null; old saved-release and repository contracts reject these
new shapes. The archive source reuses maintained read-only callers and does not
grant admission, provider, registry or installation authority. The repair
requires its own schema, focused, full-validation and delivery proof.

The saved-release candidate preserves those v1 restrictions. It adds
`saved-release-snapshot/v1`, `saved-release-provenance/v1`,
`saved-release-package-source/v1`, `normalized-package/v2`,
`skill-package-intake-context/v2` and `skill-package-intake/v2`. Nested quality
contracts use `local-check-request/v3`, `local-check/v3`,
`plugin-quality-request/v2` and `plugin-quality/v2`; older families reject the
new shapes. No candidate identity or original repository-backed context is
reinterpreted. Source locators remain locators, never fabricated repository
slugs. A saved-source snapshot revision is not automatically a Git commit. A
selected saved-release or recovery child path must equal
`skills/<candidate.package_id>`; sibling-path claims never identify the selected
candidate and fail semantic validation before normalized provenance is emitted.

The maintained quality caller dispatches only explicit versions and preserves
first-stop ordering, raw boolean checks, owner-text screening and read-only
source recapture. Local descriptor fingerprints detect inconsistent changes;
recomputing one does not authenticate a release or refresh external evidence.
Callers still own independently obtained provenance, rights and remote
freshness. A source or mode change invalidates the affected binding. New schemas
advertise required `SchemaRegistry.validate` semantic checks; structural schema
validation alone cannot establish those comparisons or any live acceptance.

`package-inventory/v2` and `package-inventory-set/v2` add the explicit
`needs_review` value decision for candidates whose value evidence is still
blocked. The corresponding `v1` models and schemas remain unchanged and reject
that value. Consumers may continue reading `v1`; producers that need the
pending-review state must emit the matching `v2` record or set envelope.

`package-receipt/v1` remains valid with its historical opaque
`package_digest`: consumers may validate its shape and receipt invariants, but
must not infer that the digest covers the embedded manifest. Builders now emit
`package-receipt/v2`, which preserves the v1 fields and additionally requires
`package_digest` to equal the SHA-256 digest of the canonical JSON manifest.
Manifest file roles are validated against canonical paths for both receipt
versions. Built v2 receipts also require literal `SKILL.md` and require each
provenance source to identify a manifested file. These model-level checks reject
contradictory evidence while preserving v1's historical provenance and digest
semantics. Hardening independently checks literal included paths.
The generic receipt parser accepts both versions. Producers that require
manifest binding must emit v2; consumers may continue reading v1 while they
migrate without changing v1 semantics.

`scenario-observation/v1`, `scenario-case-result/v1`, and
`evaluation-receipt/v1` add a deterministic local evaluation boundary without
changing `scenario-set/v1` or `scorer-profile/v1`. The evaluator accepts only
deterministic scorer profiles and currently decides only `expected_signal`
oracles. Other scorer and oracle types remain valid declarations but require a
separate adapter and produce a typed blocker in the local service.

The explicit v2 evaluation family adds `scenario-set/v2`,
`scenario-observation/v2`, `scenario-case-result/v2`, and
`evaluation-receipt/v2`. V2 observations require the hardened, redaction-safe
`provider-identity/v2`; completed receipts bind one provider across every case
result. Provider identity v2 accepts provider-native slash-separated model IDs
while rejecting URI-scheme-bearing model IDs, empty path segments, and the
expanded credential-component set. `provider-identity/v1` retains its original
field grammar, credential screening, model behavior, and schema bytes;
provider-bearing v2 evaluation payloads reject a v1 identity instead of
reinterpreting it. V2 exact-match cases compare only
`expected_output_sha256` with the observation's `output_sha256`. A missing
expected digest returns the typed `exact_match_digest_required` blocker,
structured oracles remain blocked, and no raw output is accepted or retained.
Generic receipt parsing dispatches both evaluation receipt versions without
changing their payload meaning.

Selected-case orchestration reuses the existing v2 scenario, observation,
provider, and evaluation receipt families without changing their wire shape.
The additive `execute_selected_case_with_judge` Python API preserves the
existing supplied-evidence route while allowing a host-injected provider call
to finish before a host-injected judge sees its actual output. Both routes
produce the same v2 receipt family; neither turns a logical judge-result
reference into verified persisted content or proves a live provider when a
supplied-text adapter is injected.
Package-local case categories `edge` and `negative` project to the existing v2
`boundary` category only inside this loader. Requested modes must already be
declared by the selected case. Semantic assertion results remain external judge
evidence and require portable references plus matching candidate, scenario set,
case, provider, output, full assertion-contract, judge-adapter, and judge-result
digest identities; the SDK does not reinterpret textual keyword presence as
semantic proof. Deterministic text assertions are evaluated locally over the
private adapter output and are not retained as raw output.

Selected text cases default to `expected_outcome: text`. Positive cases keep
their check digests. Rerun historical passes that relied on blank output or
exclusions alone. Add an observable result or explicitly scope an exclusion
as `diagnostic` or `silence` in the [selected-case example](api.md).
Controls bind their scope in the expected signals and check digest. Renew
the candidate, plan and dependent evidence after editing the case. Existing
receipt schemas and historical parsing remain unchanged.

The v1 models, schemas, fixtures, registry names, parser dispatch, and
`evaluate_scenario_set` semantics remain unchanged. In particular, v1
`exact_match` remains an `unsupported_oracle` outcome; callers must opt into
the v2 types and evaluator rather than placing v2 fields in a v1 payload.

Generic receipt parsing is fail-closed by wire version. Only explicitly
registered receipt families are accepted; a structurally base-compatible
future or foreign family is not treated as `receipt-base/v1`. Unknown families
return `unsupported_receipt_family`, while missing or non-string versions
return `invalid_receipt_schema_version`. This routing rule does not change the
payload meaning, candidate matching, or immutable generic representation of
any supported v1 or v2 receipt.

`scenario-quality/v1` is an additive registry-only receipt family. Validate it
with `ScenarioQualityReceipt` or `SchemaRegistry`; generic `parse_receipt`
intentionally returns `unsupported_receipt_family`. Version 1 fixes its portable
release policy at five to ten total cases with a target of eight, one
pressure-or-regression case, and one negative-or-edge case. The generated Draft
2020-12 schema and Pydantic model enforce identical policy evidence. Existing
generic receipt dispatch remains unchanged.

`scenario-quality/v2` is an opt-in registry-only family with an explicit
active release-set selector and exactly ten selected cases. It requires
`effective_policy` on the wire, including in blocked receipts, so consumers
can inspect the applied 10/10/10 budget rather than infer it from a model
default. All five `effective_policy` fields are required on the wire.
Additional YAML cases and nonselected historical release sets remain
source material, not active cases; Markdown fixtures are not imported
automatically. The v1 policy, schema, and default CLI behavior remain
unchanged, and generic `parse_receipt` still rejects both scenario-quality
versions as unsupported receipt families.

`registry-identity/v1` and `registry-preparation/v1` are additive contracts.
Registry identity fields reject credential-shaped values at component
boundaries while permitting ordinary identifiers that merely contain similar
text. A prepared receipt requires a built `package-receipt/v2`, a matching
package-hardening receipt, matching package/version identity, immutable
manifest and hardening digests, and portable unique evidence paths. The generic
receipt parser dispatches the new receipt without changing package v1/v2 or
evaluation v1/v2 semantics. Unknown receipt families continue to fail closed.
Blocked preparation binds non-path or credential-shaped hardening evidence by
SHA-256 separately from portable `evidence_refs`, so valid hardening inputs are
neither silently discarded nor exposed or reinterpreted as filesystem paths.
Registry public text shares lifecycle screening for generic secret assignments,
private-key markers, JWTs, file URIs, machine paths, and control-whitespace
assignment forms. Unsafe source blocker text is replaced by fixed metadata and
retained only through `source_blocker_sha256`.
This contract records local preparation only; a future publication adapter must
produce separate registry evidence and bind the same candidate identity.

`package-safety-evidence/v1` is additive and does not reinterpret
`risk-classification/v1`, `security-screening/v1`, `package-hardening/v1`, or
any existing receipt family. Its four states are explicit: `not_reviewed`,
`reviewed_no_issue`, `issue_found`, and `metadata_insufficient`. Callers must
not translate a scanner `pass`, an empty finding list, or a skipped review
into `reviewed_no_issue` without the required digest-bound evidence. Generic
receipt parsing exposes `reviewed_no_issue` as `pass` and the remaining states
as `blocked`, while retaining the original state as `artifact_status`.
Unknown future safety families fail closed. The contract contains no generic
`safe` boolean and does not decide rights, admission, runtime behavior, or
publication.

`provider-execution-request/v1` and `provider-execution-result/v1` are
additive, secret-free adapter-envelope contracts. They require
`provider-identity/v2` and bind the exact candidate, scenario case, provider,
and digest-only request or result evidence. A prepared request does not prove
authorization or execution. A completed result is an adapter-supplied
observation, not an evaluation pass, safety or quality decision, billing
record, future availability claim, or general success statement. These
families are deliberately absent from generic receipt dispatch, so older
receipt payloads and unknown-family failure behavior remain unchanged.
Optional non-null replay provenance requires the prior result ID and the
SHA-256 of its complete canonical JSON envelope together; self-references fail semantic
validation. Direct Draft validation enforces the all-or-none field shape, and
`SchemaRegistry` applies the cross-field self-reference invariant.

`provider-call-adapter/v1` and `provider-call-result/v1` are additive offline
orchestration contracts in the `0.1.x` line. They do not change
`provider-identity/v2` or either provider-execution `/v1` envelope. The public
`skills_sdk.providers.execute_provider_call` service accepts only a prepared,
digest-bound request and an injected descriptor matching that request. The
selected pilot supports `response_generation` in complete or pull-driven
stream mode, preserves complete output outside public model serialization, and
performs zero automatic retries. Expected provider and adapter failures use
typed terminal evidence; contract violations raise `ContractError`, and caller
cancellation is not converted into a provider result. Passing offline
conformance does not prove a real provider outcome, supported provider, billing
accuracy, release, registry state, runtime state, or consumer compatibility.

Provider-call resource hardening leaves both public `/v1` wire schemas
unchanged. Stream batches now require an exact tuple whose configured length is
checked without copying. Complete, stream-terminal, and typed-failure metadata
is rejected before receipt construction when it exceeds 256 evidence
references, 4,096 UTF-8 bytes for one metadata string, or 65,536 canonical JSON
bytes in aggregate. Previously accepted oversized adapter metadata is an
intentional contract violation; ordinary bounded evidence, usage, cost, and
failure observations retain their existing result shapes and error semantics.

`runtime-lock/v1` and `install-plan/v1` are additive schema families. They are
registered for structural and Pydantic semantic validation but are not generic
receipts: generic receipt parsing must not reinterpret intended runtime state
or a non-mutating plan as evidence that installation occurred. Later host
adapter apply, rollback, discovery, activation, and outcome families must use
new explicit schema versions rather than changing these v1 meanings.

The additive `installation-result/v1`, `rollback-journal/v1`,
`rollback-outcome/v1`, `discovery-observation/v1`,
`activation-observation/v1`, and `runtime-outcome/v1` families record distinct
adapter observations without changing runtime-lock or install-plan semantics.
Generic receipt parsing recognizes only the five receipt-shaped result and
observation families; rollback journals remain typed supporting evidence.
Draft 2020-12 enforces structural, state, public-text, and portable-path rules.
Portable paths reject Unicode control and format characters (Cc and Cf),
including terminal escapes and bidirectional formatting controls. Packaged
schemas and Python validation enforce the same restriction except for the
byte-frozen `scenario-observation/v1`, `scenario-case-result/v1` and
`evaluation-receipt/v1` standalone schemas. Those three retain historical
structural acceptance; current Python models and `SchemaRegistry` still reject
control-bearing paths. A legacy schema pass alone does not establish runtime
acceptance. Their v2 schemas enforce the stricter rule. Printable Unicode paths,
receipt fields and candidate binding remain supported.
Cross-object equality and digest binding require the named Pydantic
`validate_against_*` method and are declared in schema semantic-validator
metadata rather than being silently approximated.
Optional provider-result and evaluation-receipt pairs in `runtime-outcome/v1`
likewise require their dedicated `validate_against_*` methods; pair completeness
is structural metadata, not proof that the referenced object was supplied.
Installation results include the planned operation so standalone consumers
cannot interpret a mutating `no_change` observation as successful evidence.
Digest equality across sibling fields remains part of Pydantic and registry
semantic validation because Draft 2020-12 cannot compare arbitrary values.
The five generic-receipt families require their version-specific `lane` on the
wire. Rollback outcome mutation state must match whether the bound journal has
an applied mutation for every status. `rollback_failed` and `indeterminate`
may therefore truthfully report either mutation state, but only when it agrees
with the journal; `blocked` remains non-mutating and `rolled_back` requires an
applied mutation with every journal entry applied. Generic parsing keeps a
rolled-back outcome blocked because rollback is not an installed success.

## Portable restore path hardening

The existing package-manifest, runtime-lock, and install-plan v1 families now
reject file inventories whose names collide after Unicode normalisation or case
folding, whose parent directories collide, or whose components are rewritten or
reserved on supported restore hosts. Their structural schema versions and
ordinary portable-path shapes are unchanged; these set-level comparisons remain
model and `SchemaRegistry` semantics. Archive verification applies the same rule
before emitting proof. Existing canonical names, distinct printable Unicode
names, digest binding, ordering, and typed blocked-state behavior remain intact.

## Plugin-first and registry-independent migration target

The [managed release policy](workflow.md#managed-release-format) selects root
`plugin.json` and direct `skills/<skill-name>/SKILL.md` discovery for SDK-managed
releases, including single-skill plugins. Current standalone-skill APIs and
receipt schemas remain supported; migration needs explicit schema, behaviour
and compatibility proof rather than retroactive reinterpretation or removal.
Establish complete-plugin identity before release-bound evidence. A standalone
skill's passing receipt is not clearance for a newly assembled plugin.

Keep canonical skill contents in one source. A Tessl import/export adapter may
emit a distinct artifact with a distinct digest, but must prove required bytes,
paths and executable modes are preserved or block unsupported content. Keep
SDK and Tessl evaluation provenance, score meaning and not-evaluated/blocked/
stale states separate. No shared filename or passing lint substitutes for an
archive round-trip or selected-host test.

The [registry transition](workflow.md#registry-transition) makes Tessl the
initial backend, not a permanent SDK dependency. Existing registry preparation
contracts do not implement replacement-registry transport or establish a Tessl
endpoint override. Recheck the chosen backend and host independently; a
catalogue is not distribution, and runtime hooks may retain a CLI dependency
after registry storage changes. This section records a target, not new APIs.

## Accepted presentation assessment increment

Accepted PR #60 adds four presentation v1 contracts and the
`check_plugin_presentation` / `check-plugin-presentation` entrypoints. The
accepted integration baseline is `ed67328281fd8c7227ec806d42258337076d0c0e`;
preserved implementation `0c6eea3` is historical branch evidence, not the
accepted revision. Presentation assessment does not reinterpret standalone
receipts, default plugin inspection or release authority. Historical validation
does not substitute for proof on later changed bytes.

The fixed OpenAI profile and optional pyvips decoder remain outside core models.
Supplied rights, professional-quality and copy assertions are not independently
authenticated. Models/schemas check consistency; the service recaptures bytes
and modes. Installed public API/schema/CLI proof covers retained approval after
valid asset/mode drift, rejected inputs and corrected recovery without sibling
repositories. Synthetic approval is not artwork approval, archive inclusion or
observed display.

Issue #92: PR #93 merged at `93526d6`, not part of the accepted PR #60 presentation
contract: whole-plugin quality composition bounds supplied assessments to 32 MiB in
aggregate. The fresh composition service derives every declared image reference
from the captured settings and requires approvals to cover exactly that set, then
retains byte bindings. Static retained receipts recheck the selected settings
source and digest, and each retained image's path, digest and size; they do not
rederive image references from settings. Explicit normalisation and
release preparation remain separate gaps; see the [API boundary](api.md#plugin-presentation-assessment).

## Selected-case safety admission

The additive `pre-execution-safety-evidence/v1` input retains actual artifacts
and explicit capability-review outcomes. Frozen package-safety, provider-request
and security-screening v1 payloads remain parseable without reinterpretation.
Parsing those contracts does not grant execution admission. Selected-case API
and CLI dispatch now requires the actual safety input and fresh source recapture;
ID-only requests return a typed blocked evaluation instead of invoking adapters.
This is deliberate execution hardening, not a claim of authenticated review or
external scanner execution. Supplied manual-review fixtures prove guard behavior,
not comprehensive security accuracy or completed plugin processing.

Typed safety inputs use canonical SDK model classes, including nested models.
Custom subclasses are rejected before their serializers run. Copied members
are audited for unknown fields, byte strings, cycles and mutation constants,
then revalidated; ordinary typed timestamps and closed raw JSON remain supported.
Pipe-to-shell indicators require both filesystem/subprocess and network review,
including commands written in non-script instructions or references.

The packaged Draft 2020-12 schema enforces exactly six ordered checklist IDs,
unique checklist evidence IDs and nonblank, public-safe rationale text. The
model and `SchemaRegistry` additionally enforce digest and cross-object joins,
supported screening, evidence references and applicable capability outcomes.
The resource labels these remaining semantic checks; standalone structural
acceptance does not establish safety admission or source freshness.

Content-review worker packets use a separate bounded wire budget: the public
eight-MiB normalized assessment limit plus 64 KiB for the envelope. Compact
UTF-8 serialization avoids ASCII escaping that expands Unicode assessments.
The sender and receiver enforce the same per-packet bound; the public model
limit and CLI wire-file limit remain unchanged. A valid exact-limit assessment
can complete offline review; one byte beyond the model limit remains invalid.

The content-review startup deadline is anchored immediately after the spawned
process launch returns, outside the trusted adapter-transfer operation. Delayed
parent observation does not restart it. Child invocation and failed-metadata
completion timestamps preserve timeout classification even when packets are
already queued. Timely startup and short callbacks remain valid.

## Managed plugin inspection

The [installed command](cli.md#check-managed-plugin) adds the
`managed-plugin-report.v1` schema. Use `SchemaRegistry.validate` to check
the structure and cross-row rules. A blocked structure needs a blocker on
the plugin or a child. Each numbered finding must agree with its row. The SDK
checks report keys and values for sensitive text before export. A pass
requires exact child coverage. Delivery compares
root permissions separately from paths. A mismatch can have empty path lists
when `root_mode_changed` is true.
The report is an observation. Existing candidate identities, receipts and
the individual validation commands keep their contracts.

The checkout script `scripts/check_managed_plugin.py --json` still prints
flat findings and reports the rows checked on stderr. A missing check
prevents a pass even when the findings list is empty. New callers can use
the installed command to read coverage and findings together on stdout.
[Admission](api.md#managed-plugin-admission) requires fresh source and
independent evidence, even after a successful inspection. Each attempt
retains its own inventory until handoff. Replacing the root or changing
directory permissions during review blocks that attempt. The inventory
stays out of reports and receipts.

The in-process intake and plugin quality callers keep their existing
`RuntimeError` boundary for a rejected executor submission. Managed admission
returns `admission_worker_unavailable` for that failure. Retrying cannot run
the rejected operation. Already accepted work retains its slot until it ends.

## Skill invocation field

Additive. `metadata.invocation` is read only by `prepare-invocation` and
managed checklist row 10; `validate` and `build` do not interpret it, so every
string metadata value accepted before stays valid. Validation now allows the
frontmatter key `disable-model-invocation` and requires a boolean; a skill that
carried it was previously blocked as `unknown_frontmatter`. No schema, receipt
or JSON result changed. Row 10 finding codes `invocation_claude_disagrees`,
`invocation_codex_disagrees`, `invocation_field_invalid` and
`invocation_claude_invalid` are new; `invocation_settings_disagree` is retired.
`invocation_settings_invalid` and `skill_frontmatter_invalid` already existed and
keep their meaning.
This is local file agreement, not proof of host behaviour.

## Local quality composition v2

`local-check-request/v2` and `local-check/v2` are additive closed contracts;
the five-stage `local-check/v1` command remains unchanged. The v2 service and
`check-quality` CLI bind explicit intent, applicable policy and complete claim
coverage before content assessment. Updates observe the supplied baseline path
and recheck it after the journey. Source paths are host inputs, not persisted
contract fields. The result retains the selected request and upstream receipts,
but is not an authenticated attestation of execution or semantic truth.
Once intake runs, `applied_policy` retains the policy supplied to validation and
must equal the selected request policy. Earlier blockers keep it null; missing
or contradictory applied-policy evidence cannot support a passing result.

Packaged JSON Schema enforces structural types and update-baseline presence.
Models and `SchemaRegistry` additionally enforce candidate/lineage equality,
ordered first-stop evidence, selected intake/coverage context, content lane and
final capture relationships. Captures with a candidate bind their manifest
digest even when blocked, and their file paths must retain canonical sorted
order before hashing. Recovery blocker codes must match the reported failure.
Passing calibration matches the selected scorer's
identity, threshold and declared parameters; passing content review matches
captured file digests and actual reference coverage. A last-stage receipt from
a changed candidate remains a typed blocker, not a cross-candidate evidence join.
Only the service observes source bytes and applies
the selected policy. Generic schema validation cannot prove these observations.
Both families remain outside the generic receipt parser. No earlier receipt
family is reinterpreted as permission to execute, promote or publish.

This is an SDK-owned composition of accepted intake, validation, scenario,
scorer and content services, not a claim of complete Agent-Skills extraction.
Static held-out artifact assessment is not fresh calibration execution. The
API accepts explicit trusted callbacks; the CLI only accepts supplied review
evidence and blocks an observed request without that callback. Tests and
calibration probes do not enlarge the exactly ten active managed scenarios.

## Observed calibration contracts

`observed-calibration-plan/v1` and `observed-calibration/v1` are additive
contracts. They do not reinterpret read-only `scorer-calibration/v1`, change
caller-supplied completion IDs into proof, or grant evaluation promotion.
Raw, typed and copied inputs are revalidated at the model and service boundaries;
`SchemaRegistry` adds semantic bindings beyond structural JSON Schema.
Typed calibration inputs require canonical SDK model classes throughout the
nested payload. Raw inputs require canonical dictionaries, lists and tuples with
JSON scalars or canonical typed request timestamps; mapping views, custom
containers, sets and iterators are rejected before coercion or iteration.
Wrap validation audits raw members before the handler can
discard subclass identity; copied unknown fields and byte strings are rejected
before coercion. Normalisation reads raw members without calling model serializers,
while preserving strict numeric values and canonical typed request timestamps.
Receipts bind ordered held-out probes and trials to the candidate, output digest,
assertion contract, scorer, judge and settings. Passing results require every
declared invocation and the frozen confusion-matrix policy. Blocked partial
results cannot claim multiple unrecorded invocations after the first stop.
Policy-failure blockers require complete results that actually fail the policy;
preflight blockers require zero execution, and execution blockers require an
unfinished result prefix. Blocker codes cannot relabel complete passing evidence.

The API observes injected numeric callbacks. The CLI invokes explicitly supplied
offline verdicts; it does not discover executables, read credentials, spend
provider credits, or authenticate scores and labels. Controlled installed API/CLI
tests prove acceptance, preflight rejection and corrected-input recovery without
Agent-Skills or Foundry imports. They do not prove a real model's calibration.
Fresh model execution remains a separate evidence lane. The matched integration accepted in PR #53
adds controlled callback composition without
claiming live-model proof.

The calibration lifetime repair accepted in PR #55 adds `CalibrationTrialAdapters`
and the optional `CalibrationProbeExecution.trial_adapters` tuple. The existing
one-trial call shape remains valid. Multi-trial callers must supply exactly
`trial_count - 1` fresh pairs after the first pair. Reusing any provider or judge
object, including across probes or roles, now blocks before capability access.
Matched calibration checks original objects before wrapping judges; wrappers
cannot conceal reuse. This deliberately replaces implicit reuse of cleaned-up
capabilities, including reusable fixture adapters. Repeated CLI inputs retain
their JSON shape: the offline adapter constructs separate controlled instances.
Receipt schemas, candidate binding, held-out labels and active scenario counts
are unchanged. A non-`None` numeric cleanup result now blocks, as dimensional
cleanup already did. See the [lifecycle regressions](../tests/test_calibration_lifetime.py)
and [installed proof](../tests/installed_observed_calibration_smoke.py).

## Matched evaluation integration

The Python [delivery probe](api.md#check-a-changed-reference-layout)
is a private input check outside matched plans and receipts. Existing
shared selections, canonical digests and historical verification use the
same models. A probe cannot replace a matched result or authorise execution.
Keep the original plan and observations when preparing revised inputs.

### Explicit profile adapter

The PR #56 accepted `skills_sdk.providers.codex_profiles` adapter accepts explicit
bytes for the logical `oss-local.config.toml` and `oss-cloud.config.toml`
profiles, their provider/catalogue dependencies and caller defaults. It leaves
the frozen `ProviderIdentityV2`, matched plan and receipt schemas unchanged.
Existing CLI inputs without `profiles` retain their shape. Profiled calibration
additionally requires `profile_plan`; the calibration plan retains its own
held-out labels, scorer and policy. Profile parsing never loads named paths,
home settings, environment credentials or MCP commands.

The existing adapter identity fields bind profile and dependency bytes before
the experiment plan is frozen. Native model names are represented as
`provider/native-model` in portable identity and remain unchanged in the private
driver configuration. Changed bytes require a new plan and affected downstream
evidence. Model revision remains caller-supplied provenance.

Profile values override selected catalogue defaults, which override explicit
caller defaults. Every supported setting must resolve. Approval policy,
approval reviewer, reasoning summary and web-search mode use the adapter's
closed supported values. Granular approval objects remain unsupported inputs.
Reasoning effort stays an open string; when the selected catalogue supplies
`supported_reasoning_levels`, it must contain unique `effort`/`description`
records and the resolved effort must be advertised. Missing capability metadata
does not verify external support. Permission-profile names are retained as
symbols; this adapter does not resolve host permission definitions or apply them.
Provider URLs require valid HTTP(S) endpoints and nonzero valid explicit ports.
Empty explicit ports and malformed hostname authorities block at input capture;
validation does not resolve DNS or establish endpoint availability.
Catalogue input accepts the native `ModelsResponse` envelope with `models`,
without requiring a synthetic `client_version` member. A supplied optional
`client_version` remains validated and byte-bound. Supported nullable model
metadata is preserved, not rewritten; unknown fields and malformed types block.

Complete, stream and judge adapters pass the compiled configuration to supplied
drivers and retain drift checks and existing cleanup. Streaming reuses the
validated immutable invocation and checks explicit source and plan snapshots;
it does not reparse the catalogue for every event. Controlled public API and
installed CLI tests prove rejection and corrected-input recovery, fresh trial
ownership and local-to-cloud baseline binding. A real driver's application of
settings, external model quality and runtime policy need separate proof. These
APIs grant no provider, spending or publication authority.

### Accepted matched contracts

The additive S4 matched families were accepted in PR #53. Acceptance does not
establish full Agent-Skills parity or a published SDK release. They preserve existing
`observed-calibration-plan/v1`, `observed-calibration/v1` and read-only
`scorer-calibration/v1` semantics. Supplied artifact checks cannot become
executed calibration merely by declaring completed probes.

The current strict plan requires two complete passing plugin captures and mode
digests with distinct complete candidate identities, one through nine matching child paths, exactly ten ordered active
cases, per-child driver coverage and multi-child cross-skill coverage. Scenarios
are child-bound singleton `ScenarioSetV2` values with `release=False`; full
coverage uses the existing claims/mappings with no open gaps. Captured file
identity and modes, case scope, assertions and scorer contracts remain separate
but joined evidence. Complete child/assertion calibration bundles require at
least six observed held-out probes per target. These probes and trial repeats
do not create extra active cases.
Matched reference eligibility is checked consistently at plan admission and
runtime context preparation: hidden evaluation inputs, non-Markdown files and
duplicates of automatically selected child `SKILL.md` entrypoints reject.
Ordinary captured Markdown reference paths remain supported. Portable captures
retain metadata, not source bytes or encoding proof. UTF-8 readability is
checked during fresh source-backed context preparation before provider or
judge access; invalid selected bytes return a typed blocker. Unselected binary
resources need not decode as text. Path rules supplement JSON Schema through
the registered models; schema acceptance alone is not execution clearance.

Private execution context requires fresh source binding, selected-child safety
and complete supplied plugin safety evidence with applicable checks and static
screening. This does not authenticate review or prove runtime safety. Explicit
callback and elapsed budgets retain first-stop observations; elapsed checks
cannot interrupt a running callback. Requested cost budgets produce a
zero-callback blocker rather than a claimed spend cap. Descriptive selection
requires sufficient trials, confidence, stability and directional evidence;
`unchanged` and `inconclusive` are not promotion signals. Summary is a derived
API property, not an additional serialised receipt field.

Matched lane capabilities use a distinct provider and judge instance for every
trial. `MatchedVariantExecution.additional_trials` supplies each later pair as
`MatchedTrialAdapters`; missing, extra or reused instances block admission
before host property access. Existing per-call cleanup and cancellation stay
unchanged; uninvoked capabilities remain caller-owned. These private host
capabilities are not portable receipt fields. Historical pre-merge draft receipts produced before the request-binding repair
must be regenerated; they predate acceptance of this family in PR #53.
The accepted lane specification requires explicit `generator_mode`:
`complete` or `stream`. Both variants and all trials must use that mode. It is
part of plan and trial commitments, so prior draft plans lacking the field and
receipts derived from them must be regenerated; those drafts predate the accepted contract. Future changes must follow the
normal versioning rules for accepted families. Completed receipts already enforce exact provider
and judge counts through their declared coverage ceiling and full pair count.
The unfinished-pair allowance applies only to blocked prefixes.

Cloud handoff preserves the qualifying local plugin as baseline and freezes
scope, coverage and scoring objectives. Regression closure requires owned
failures, a complete controlled ten-case rerun and unchanged fixture source.
The full rerun uses one absolute candidate root; distinct source copies reject
before host callbacks even when their initial captures match. This private
host-input restriction adds no filesystem paths to portable receipts. Identical
baseline and candidate identities reject at plan validation; sharing only a
package identifier, revision or content digest is not itself a rejection.
Baseline calibration commitments cannot change during regression recovery,
even if both bundles pass. Corrected-candidate calibration can change while the
baseline controls remain frozen. Retained regression receipts enforce the same
rule; old draft receipts that violated it must be regenerated.
The supplied-offline CLI observes callbacks without external authenticity,
live-quality, spending, publication or promotion proof. Matched offline
fixtures support descriptor-selected complete and pull-stream protocols across
calibration, local, cloud and both regression routes. This does not widen the
existing public `SuppliedTextProviderAdapter` complete-only contract. See
[API families](api.md#matched-whole-plugin-evaluation) and
[CLI commands](cli.md#matched-evaluation). The retained historical
validation command for PR #53 candidate
`ca1db74570a945f4843013d61d47b2e2eea77e73` was
`PYTHONDONTWRITEBYTECODE=1 PYTEST_ADDOPTS=-x bash scripts/validate-repository.sh`:
`pass`, 3,182 tests passed and one skipped. Its disposable offline cache
bindings and proof limits are recorded in the
[task record](projects/sdk-workflow/tasks.md). This result does not validate
the subsequent reference-context, selected-child ownership, trial-feasibility,
trial-identity, adapter-contract, receipt-cost or safety repairs. Final source
validation and accepted delivery for merged
[PR #53](https://github.com/jscraik/skills-sdk/pull/53) are recorded separately in
the task record. Accepted bounded contracts do not establish live quality,
release clearance or validation of later changed bytes.

## Supplied content-review contracts

Typed assessment inputs and callback results use the canonical
`ContentReviewAssessment` model. Custom subclasses return an
`invalid_content_review` blocker before their serializers run. Raw closed
assessment data and canonical typed models remain supported.

The same canonical-only rule applies to nested review contract models before
their serializers run. Assessments have an eight-MiB normalized UTF-8 JSON
budget, enforced by the direct model, services and `SchemaRegistry`.
Packaged schemas annotate this semantic budget as
`x-max-normalized-json-bytes`; generic JSON Schema validators do not enforce
serialized byte length. The review CLI separately bounds the supplied JSON
file at eight MiB, including whitespace, and reports `content_review_input_limit`
for oversized files. Other intake-context readers keep their one-MiB budget.

`content-review-assessment/v1`, `content-review/v1` and
`content-review-execution/v1` are additive closed
families. They do not reinterpret package validation or scenario-quality
receipts. `SchemaRegistry` checks packaged structure and semantic model
invariants, including same-path evidence for every completed disposition; owned
gaps can remain incomplete and block. The public service additionally compares
candidate, actual reference inventory and source-evidence digests with the captured package. A standalone
schema cannot prove those filesystem relations or reviewer truth. These
families remain outside the generic receipt parser and do not authorise
execution, promotion, installation or publication.

Review collections accept materialized lists or tuples, not streaming iterators.
Blocked review results require a blocker-severity finding; warning-only findings
cannot justify a blocked result. Returned review evidence requires observed
adapter invocation. These semantic invariants are enforced by models and
`SchemaRegistry`, not by standalone JSON Schema alone.

The offline callback service runs a caller-selected, importable and safely
pickleable adapter in a spawned process. It never falls back to in-process
execution or unsafe `fork`. Script callers need a guarded main entrypoint.
Child-local state changes do not update the original adapter object. Unsupported
transfer is a typed blocker; supplied-review validation remains read-only and
does not require process execution. See [API](api.md) for the separate startup,
callback, trusted-transfer and cleanup boundaries.

Skills SDK keeps portable contracts independent of Agent-Skills, Skills
Foundry, Codex, Tessl, and any local runtime filesystem. Host adapters and
providers consume the contracts through explicit boundaries; they are not
implicit dependencies of the core package.

## Workflow migration proof

### Standalone normalization increment

The additive `plugin-normalization-metadata/v1` and `plugin-normalization/v1`
families serve callers that explicitly select `normalize-plugin` or
`normalize_standalone_skill_package`. The operation preserves the standalone
source and prepares a separate root-manifest plugin with one admitted child.
Existing standalone intake, plugin capture and generic receipt dispatch retain
their contracts; these new families use their models or `SchemaRegistry` and
remain outside generic `parse_receipt` dispatch.

The source mechanisms are the SDK-owned `intake_skill_package` admission route
and `capture_plugin_source` no-follow capture, not a claim of executed parity
with Agent-Skills or Tessl. Required source identity, provenance, rights and
unchanged ownership must pass before copying. Rights and ownership are
caller-supplied assertions; the service does not independently authenticate them.
The separate destination receives
canonical caller-supplied name, version and description in `plugin.json` and
the exact admitted files under `skills/<skill-name>/`. Fresh complete-plugin
validation binds that generated root and the retained child candidate; the
standalone receipt alone cannot clear the assembled plugin.

Deliberate differences from read-only intake and inspection are explicit
destination creation, mandatory root metadata and a new complete-plugin
identity. Existing destinations, unsafe paths, changed source and exhausted
capture budgets block preparation. Candidate creation is recorded separately
from successful validation, so a blocked result can retain a created candidate
without claiming release authority. Source mutation, network use, execution
and release readiness remain false. Within the normalization family, direct
mapping, JSON, typed-instance and registry consumers reject non-boolean evidence
flags, including retained intake and child-validation flags, before coercion.
Frozen standalone intake and validation models retain their existing behavior
when used independently. Packaged JSON Schema enforces the structural boolean
types and false-only constants.
Models and registry validation additionally enforce cross-object identity and
canonical generated-manifest relationships. Neither lane proves observed source
freshness without the service's capture.

Normalization requires an exclusive writer beneath a caller-controlled
destination parent. Another owner's parent and group- or other-writable
parents block before creation. These checks do not authenticate ACL exclusivity
or exclude same-user processes. Portable creation does not atomically return a
directory descriptor, so the caller must exclude concurrent namespace writers.
Capture rechecks retained file and directory metadata after traversal to detect
observed drift. This remains sequential best-effort quiescence, consistent with
the filesystem validation boundary above, rather than an atomic snapshot.

Accepted, rejected and corrected public API and CLI cases live in
[`test_plugin_normalization.py`](../tests/test_plugin_normalization.py).
[`installed_plugin_intake_smoke.py`](../tests/installed_plugin_intake_smoke.py)
exercises the installed wheel's API, packaged schema and CLI without sibling
repositories. These tests cover separate destination creation, source and mode
preservation, blocked admission and fresh whole-plugin evidence; no provider,
registry publication or runtime installation is implied. Joined quality,
presentation and release preparation remain separate workflow increments.

### Portable plugin capture increment

The additive `plugin-package-validation/v1` family does not reinterpret
`PluginIdentity`, `SkillIdentity`, standalone validation, intake, build or their
existing schemas. Only `validate-plugin` selects this new route. The canonical
source is root `plugin.json` under Agent Plugins 1.0.0, assessed against the
[normative specification](https://agent-plugins.org/specification) and
[OpenAI packaging semantics](https://developers.openai.com/plugins/build/plugins)
on 2026-10-08. This is a new portable contract, not executed Agent-Skills parity.

Source inspection of the queued Tessl-format implementation at revision
`02a43847f926a0ba7f9b4c29d763237d2805c939` supplied the bounded no-follow capture,
child/subtree binding and second-capture mechanisms. The consumer is subsequent
SDK whole-plugin preparation and evaluation, not the future registry service.
Deliberate differences: root manifest replaces Tessl metadata authority; no
required workspace/private field or directory-name match; base optional metadata
stays optional; unknown root fields and malformed `extensions` warn and are
ignored. Unknown diagnostics retain all sorted JSON-escaped key names, not
values, in an aggregated warning bounded by the metadata input budget.
Immediate child discovery replaces selectors and requires literal `SKILL.md`,
not lookalike filenames. Child file-role checks join retained roles to captured
relative paths without changing frozen standalone roles. OpenAI inline objects
replace, never merge, fallback settings. An ignored fallback is captured but
not parsed. Selected malformed fallback JSON blocks with typed invalid input.

The SDK rejects all symlinks and imposes documented capture/parsing budgets,
stricter than the portable standard's containment rules. Child assessment keeps
the existing SDK standalone semantics; an invalid child blocks this SDK result
while retaining sibling findings. A plugin with no discovered skills may be
structurally valid; that is not proof
of a useful managed release. MCP bytes and selected settings are bound without
claiming transport, destination, permissions or artwork validation. Ordinary
file modes have their own digest; the frozen candidate content formula is
unchanged. Empty directories are observed for capture stability but are not
part of candidate file identity.

Hash-only model and SchemaRegistry validation establish supplied envelope
consistency, not derivation of metadata or selected settings from actual source.
PR #52 accepted `verify_plugin_package_validation` and CLI
`validate-plugin --verify-evidence FILE` to compare a normalised full envelope
with fresh no-follow capture under the caller's revision and policy. Invalid,
stale, mismatched or unreadable inputs block. Raw settings remain private and
verification grants no execution, permission or release authority. The CLI reads
regular no-follow JSON up to 16 MiB and rejects duplicate members and malformed
input; default inspection behaviour remains unchanged. That accepted structural
verification does not establish the separate S4 execution route accepted in PR #53.
Blocked outputs preserve validated caller policy across evidence and revision
failures; malformed caller policy remains a typed input blocker before capture.
Blocked children also retain path-bound candidate IDs, including the unchanged
standalone fallback formula for invalid directory names. Model and registered
schema validation reject replaced IDs even when child identity is absent.
Plugin evidence also rejects coercible nested file sizes before parsing the
unchanged standalone manifest model. File paths retain component-kind blockers
they directly prove, including nonempty descendants of file-only locations;
empty directories still require source verification. The shared CLI context
reader rejects known special leaves before opening, while preserving no-follow,
post-open type, read-budget and drift checks for its existing callers.
The plugin-only ingress also rejects padded candidate identities, child identity
names, file hashes and finding codes before shared models can trim them. Frozen standalone
normalisation is unchanged; already-normalised objects cannot reveal their input
history. Descriptive whitespace remains valid. Captured fallback presence excludes
the `none` settings selection, while inline settings may still supersede malformed
unused fallback bytes. Retained MCP files require their unassessed warning, and
blocked children or missing required metadata retain their specific blocker codes
and severities. These checks apply to bound envelopes, not empty input blockers;
they do not establish source authenticity or MCP execution safety.

Synthetic accepted/rejected/recovery cases are in
[`test_plugin_package.py`](../tests/test_plugin_package.py) and
[`test_plugin_envelope_review.py`](../tests/test_plugin_envelope_review.py), with
safe synthetic pre-open cases in
[`test_plugin_context_preopen.py`](../tests/test_plugin_context_preopen.py) and
[`installed_plugin_intake_smoke.py`](../tests/installed_plugin_intake_smoke.py).
The latter uses the installed wheel's public API, packaged schema and CLI with
no sibling project, provider, registry or editable SDK import. See the task
record for validation/delivery state; test presence alone is not passing proof.

### Existing migration increments

The additive `scenario-coverage-plan/v1` and `scenario-coverage/v1` families
audit caller-declared claim-to-case-or-gap mappings against the package's
ten active scenarios. Existing scenario-quality v1/v2 receipts, local-check v1,
and their policies do not change. Calibration probes and historical cases
cannot satisfy an active-case mapping. Named gaps preserve incomplete coverage,
even when the mapping audit passes. Model and `SchemaRegistry` validation
enforce cross-field semantics beyond structural JSON Schema. Neither family
enters generic `parse_receipt` dispatch; use its model or registry. The source
skill's Evals Router audit shape guides this implementation; no executed
Agent-Skills parity or semantic reviewer execution is claimed.

Coverage mappings and active-case identifiers preserve surrounding whitespace
exactly, matching the scenario-quality inventory rather than normalising it.
Whitespace-only and non-text identifiers remain invalid. Distinct identifiers
such as `case-0` and ` case-0 ` remain distinct and can be mapped separately.

Direct plan models and `SchemaRegistry` reject duplicate declaration or mapping
identifiers, unknown claim or gap references, mapping entries without case or
gap references, repeated references, and unused gaps. A declaration may omit a claim's mapping so
the audit can report `unmapped_claim`; contract validation alone does not
establish complete coverage. Active-case membership requires the package
inventory and is checked by the audit, not standalone plan validation.

The applicable package-quality policy is an additive increment, not full
reference-review parity. Legacy `reference_quality_contract` checks nonempty
reference content and structured syntax, but also applies filename/title
heuristics and contract-specific fields. The SDK ports the deterministic byte
and syntax checks behind explicit `check_reference_content`; semantic title,
description, coverage and source-accuracy review remain separate work.
Binary references are deliberately excluded from text checks, rather than
requiring every resource to decode as UTF-8. JSON rejects non-standard numeric
constants and validates large integer tokens without numeric conversion.
Markdown suffixes listed in the API contract receive the same checks as `.md`;
leading UTF-8 BOMs are not content. The opt-in text check has an eight-MiB
per-reference parsing budget with a typed `reference_content_limit` blocker.
This does not bound the preceding package capture or waive source safety.
YAML uses syntax events, not object construction, so custom tags and
multiple documents remain valid reference formats. This deliberately differs
from the source's single-document constructor; syntax acceptance is not safety
clearance. Incremental YAML parsing stops above 128 nested collections or
100,000 events with `reference_content_limit`; excessive but syntactically
valid documents are deliberately blocked. This does not promise a wall-clock
deadline. Required files are explicit policy,
not a global OpenAI or repository layout requirement. Defaults and versioned
validation/build/intake envelopes remain unchanged. Corrected source produces
a new candidate digest; validation never changes the source.
The existing result envelope does not record the effective validation policy.
Retain the selected policy and exact command with evidence; an unspecified
passing v1 validation result does not prove these opt-in checks ran.

Retained proof includes `tests/test_package_quality_policy.py` and the installed
API/CLI smoke in `tests/installed_package_quality_smoke.py`. Source semantics
were inspected; live Agent-Skills execution is not claimed by these SDK tests.

Before porting a workflow, identify the source revision, production consumer,
supported input forms, policy declarations, and failure semantics. Use the
source implementation and representative accepted and rejected cases to
establish the expected behaviour before writing the SDK implementation.
Do not infer compatibility from a destination policy or a similar model name.

Exercise equivalent cases through the source and SDK public entrypoints.
Retain synthetic, portable fixtures in the existing test family; never copy
private package contents or machine paths. Cover declared policy values as
well as effective defaults, alternative supported selector shapes, and
malformed neighbours. Document deliberate differences and their consumer
impact. If the source cannot run, record the exact blocker and the narrower
source inspection or fixture evidence; do not claim executed parity.

Local SDK proof, downstream consumer cutover, and Agent-Skills retirement
remain separate outcomes. Required schema and compatibility checks still
apply. Run `bash scripts/validate-repository.sh` and record `pass`, `fail`, or
`blocked`; for `blocked`, record the concrete blocker and nearest fallback.

### Scorer assessment extraction

At Agent-Skills source revision `532962c65ef0549d16168c0e899c9cb8dc032188`,
`build_scorer_quality_receipt` checks `references/evals.yaml` scorer metadata
and six calibration probe declarations; `build_scorer_calibration_receipt`
checks a held-out bundle manifest, JSONL examples, raw artifacts, threshold,
coverage, and false positives. The SDK's `assess_scorer_quality` and
`assess_scorer_calibration` retain those accepted/rejected distinctions through
candidate-bound public services and CLI routes. The SDK deliberately rejects
YAML aliases and duplicate keys through its existing bounded loader, requires
raw artifacts to be in the declared directory and validated candidate, rejects
duplicate held-out ids and artifact paths or string-coerced numeric limits, and
requires the bundle scorer identity to agree with a valid declaration. These
are stricter safety and binding checks than the source preview. Both systems
assess caller-supplied artifacts; neither executes a live judge or proves
external artifact provenance. The ten active managed scenarios are unchanged.
The SDK receipts intentionally replace the source preview's query, local
paths, pass-check list, and acceptance-trace strings with candidate identity,
portable blocker findings, applied calibration policy, retained judge
parameters, and confusion-derived rates. Source `preview` maps to SDK `pass`;
source `blocked` remains `blocked`. Expected scores outside `[0, 1]` are also
blocked by the SDK's stricter typed outcome check.
For judge scorers, the quality receipt retains declared model, temperature,
and trial count; held-out bundles must match those parameters as well as scorer
identity and threshold. A mismatch yields a typed blocker, not calibration proof.
The SDK also binds each expected outcome to its probe type: obvious-correct
must pass, and rejection probes must fail. The comparative verbosity probe
must declare `short_correct_wins`; it may also declare the losing verbose
candidate as `fail` with a score below the pass threshold. This preserves the
source's combined direction and losing-candidate evidence. Label and score
must be supplied together when either is present. A partial or contradictory
label, score, or direction remains blocked, and no judge is executed here.
This extraction covers scorer quality and held-out calibration only; it does
not complete the nine-area evaluation workflow or downstream consumer cutover.

`local-check/v1` is an additive registry-only CLI envelope for the ordered,
read-only intake-to-check slice. Its generated schema and Pydantic model bind
the candidate, stage names and receipt types, blocked stage, and no-promotion
flags; validate serialized output with `SchemaRegistry().validate("local-check.v1", payload)`.
The generated Draft 2020-12 schema enforces wire-visible fields and stage
shape; candidate equality and nested receipt invariants still require the
registry's semantic validator, as declared by the schema metadata.
Unsupported safe context reads produce an empty-stage blocked envelope with
an `unsupported_context_read` typed blocker. The existing stage receipt
versions and generic `parse_receipt` dispatch do not change. A local pass is
not external admission, live execution, publication, or installation proof.

## Tessl to Codex native-plugin compatibility question

The following CLI 0.111.0 experiment concerns the older Codex compatibility
layout. Retain it as historical evidence, not a claim about today's CLI or the
new canonical root-manifest format. The next adapter proof must cover the
portable plugin target and any explicitly selected compatibility import.

The SDK does not yet claim that a Tessl plugin archive can carry a complete
Codex-native plugin. Tessl's documented plugin manifest selects skills, rules,
commands, MCP metadata, and hooks; OpenAI's native plugin also requires its
manifest and any referenced assets and executable resources. These are separate
package and host contracts, not interchangeable plugin identities.

With Tessl CLI 0.111.0, a disposable plugin containing a valid
`.tessl-plugin/plugin.json`, `.codex-plugin/plugin.json`, one skill and reference,
`hooks/hooks.json` and its script, `.mcp.json` and its referenced script, and an
asset passes `tessl plugin lint` and `tessl plugin pack`. Archive inspection
shows the skill, reference, hook files, and `.mcp.json`, but omits the Codex
manifest, asset, and MCP script. The MCP metadata can therefore survive while
its executable resource does not. An exploratory `include` array in the Tessl
manifest did not alter the archive, despite lint passing; it is not a supported
inclusion contract. An out-of-package `skills: ../skills` path was rejected,
and restoring the valid path recovered a passing pack with the same omissions.

To reproduce the archive comparison from the disposable fixture parent, run
`tar -tzf skills-sdk-v4-fixture.tgz`. Its complete listing was
`.tessl-plugin/plugin.json`, `skills/fixture-skill/SKILL.md`,
`skills/fixture-skill/references/example.md`, `hooks/session_start.py`,
`hooks/hooks.json`, `.mcp.json`, and `tile.json`. The fixture source also
contained `.codex-plugin/plugin.json`, `assets/icon.txt`, and `scripts/mcp.js`;
none appeared in that archive listing. This is an archive-content observation,
not a claim that the existing Tessl-format wrapper for skill evaluation is
absent or unusable.

### Additive trusted-host local review

`evaluation.local_review_admission` adds a strict Python caller before matched
execution. It composes the existing executor without changing portable schema
versions, safety authenticity flags, callback receipts or legacy supplied-evidence
acceptance. Hosts adopting it must provide independently selected review policy,
native-event resolution and restart-safe consumption; a candidate cannot supply
those capabilities. A synthetic host tests the integration path, not real issuer
authority. A previously retrieved review remains historical after expiry.

The strict caller raises a typed admission error before execution capability
access on invalid authority, and retains the original executor's blocked or
completed result after admission. A consumed operation is not automatically
refunded when later preflight blocks. Removing the additive caller is a local
code rollback, not authority to run through the legacy route: a deployment
requiring trusted review must remain blocked until an equivalent route exists.
No new registry, native transport, scanner or installation behavior is implied.

Compatibility question for Tessl: what documented manifest field or package
layout includes *all* required plugin resources, including canonical root
`plugin.json`, any selected compatibility manifest, assets and scripts outside skill directories, in
the versioned archive without changing their contents, relative paths, or
executable modes? If that is supported, which Codex integration installs the
complete archive as one plugin rather than only materializing its skills, MCP
configuration, and hooks? Until both questions have tested answers, a local
Tessl pack, SDK receipt, or install plan must not be labelled native-plugin
preservation, Codex discovery, private-registry installation, or execution
proof. Do not move unrelated resources into a synthetic skill merely to make
the archive appear complete.

### Whole-plugin local preparation families

`plugin-build/v1` and `plugin-hardening/v1` are additive local evidence
families. They retain the existing `PluginPackageValidation` capture instead
of relabelling a standalone child receipt. A content-stable mode change leaves
the candidate content identity unchanged but changes the captured mode digest
and whole-plugin build digest. Hardening compares the complete fresh capture
with the built one and blocks stale bytes, modes, child scopes or metadata.

Existing `package-receipt/v1`, `package-receipt/v2`, skill manifest/hardening
and registry-preparation/v1 semantics are unchanged. In particular these new
receipts cannot be passed off as a supported registry preparation, archive or
installation. The 71-character plugin candidate identity is preserved; the
registry-specific coordinate mapping remains separate work. Generic receipt
parsing supports the new families without asserting archive or release status.
The local API/schema/rejection/recovery tests do not establish migration parity
for all legacy packaging/emitter callers.

### Additive native dimensional joins

The `native-matched-calibration/v1`, `native-matched-variant-calibration/v1`,
`native-matched-comparison-plan/v1` and `native-matched-pair-assessment/v1`
families reuse current dimensional recomputation, exact plugin-target joins,
native scalar execution and supplied comparison rules. Numeric matched v1
fields, schemas and consumers remain unchanged; native inputs still fail those
numeric boundaries. Native scalar receipts alone lack dimensional evidence.

The native comparison lane retains numeric generation parameters and native
judge parameters without inventing temperature. A native parameter trial is
one fresh judge invocation, distinct from the plan's minimum repeated-case
coverage. Ten active cases and the existing selection minimum remain enforced.
The supplied assessment proves neither those executions nor a selected release.

The native service performs complete source admission before any capability
property access, then validates all provider and judge interfaces before
dispatch. Scalar Codex adapters remain unsupported dimensional capabilities.
The comparison result retains both calibration bundles and revalidates every
target, commitment and complete dimensional digest. Schema shape validation is
separate from these semantic joins and external authenticity.

Rollback retains the existing numeric and native scalar routes unchanged.
Removing the additive family would remove this new consumer capability; it
would not make a native scalar receipt acceptable to a numeric matched route.

## Local native calibration recovery candidate

The proposed native calibration API has separate plan and receipt families.
Existing `observed-calibration-plan/v1` and `observed-calibration/v1` retain
numeric-temperature parameters and reject native plans. Native plans reject
invented sampling controls and bind the rubric digest alongside requested
settings to the current Codex judge identity. Neither family authenticates its
provider or authorises promotion. The native family is a local recovery
candidate pending normal delivery and hosted acceptance; it supplies no live
generator or native matched integration.

The local [optional Apple FM advisory](fm-advisory.md) adds separate
`fm-advisory-request/v1` and `fm-advisory/v1` families. These caller-bound
diagnostics are not acceptance receipts or calibrated judge evidence. No
existing validation, build, quality, calibration or release contract consumes
them. Missing declared context skips before provider execution. The public
model and `SchemaRegistry` enforce semantic state constraints beyond the
structural wire schemas; existing receipt versions retain their meaning.

This reference describes accepted contracts and their evidence limits. Issue
#92's whole-plugin quality additions merged via PR #93 at `93526d6`.
The optional native judge/settings increment is a separately labelled delivery
candidate until merged. Broader native calibration/matched additions remain
preserved and are not accepted or published APIs.

The candidate adds `codex-native-judge-parameters/v1` without reinterpreting
`ScorerJudgeParameters`, observed-calibration, matched or quality contracts.
Native requested settings do not invent temperature or grant calibration,
provider authenticity, installation or promotion clearance. Existing plugin
quality exports remain intact. The optional executable adapter supports POSIX
process-group ownership only and requires explicit host authority; the portable
contracts remain independent of a Codex installation.
Its packaged settings schema and semantic model belong to the integration
layer and are not registered in portable core's `SchemaRegistry`.

Native calibration rejects credential-shaped disabled MCP server names before
retaining either a passing or blocked plan. The numeric-temperature family and
provider-owned native parameter schema remain unchanged. The concrete
`CodexCalibrationJudgeAdapter` fixes its delegate at construction and preserves
the `delegate` keyword. Calibration admission identifies that delegate before
dispatch, rejecting aliases through multiple wrappers or a bare delegate.
Wrapper subclasses are rejected by calibration admission rather than invoking
overridable ownership code before safety checks. Custom independent adapters
continue through the existing guarded protocol.

## Skill name and description limits

Behaviour tightening, not an additive field. `validate_skill_package` (and the
paths that call it, including `build`) now returns the blocker findings
`name_too_long` when a skill `name` exceeds 64 characters and
`description_too_long` when the parsed `description` exceeds 1,024 characters,
the limits stated by the portable Agent Skills specification. A package that
previously passed with a longer value is now blocked and must be shortened.
Lengths count Python code points, and the description is counted as parsed, so a YAML block scalar's trailing newline counts, as in the reference `skills-ref` validator. Packages within both limits are unaffected.
No schema, receipt field or status value changed, and the existing finding
codes keep their meaning. Reserved words and XML-tag rules from Anthropic's
skill-authoring guide are not part of the portable specification and are not
checked. Removing the check restores the earlier, more permissive behaviour.
