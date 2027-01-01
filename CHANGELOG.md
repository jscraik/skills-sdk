# Changelog

All notable Skills SDK changes are recorded here. The project is currently in
the `0.x` contract-building phase; a schema-version change is required when a
breaking contract change cannot remain compatible.

## Unreleased

- Switch the optional `images` extra from Pillow to pyvips with bundled libvips.
  Reinstall `skills-sdk[images]` to update the decoder for icons and screenshots.

- Breaking: The SDK now requires PyYAML 6.0.5 or later in the 6.x series.
- Migration: Update pins for PyYAML 6.0.3 or 6.0.4 to 6.0.5 and refresh your
  lockfile. Use the SDK lockfile for the external readiness probe.
- Require fresh OSV lockfile evidence in CircleCI alongside pip-audit.
- Check all SDK source, scripts and tests with mypy alongside ty.

### For SDK callers

- Run `skills-sdk check-managed-plugin` to check a plugin and its skills
  together. Use `--skill-category` for different approved categories and
  `--delivered-root` to compare a supplied copy, including permissions.
  The `managed-plugin-report.v1` schema records mechanical coverage and the
  decisions still outstanding. Staging requires separate evidence.
- Use `admit_managed_plugin` to check fresh source, quality, independent
  reviews and one offline SkillSpector report per child before preparing
  evaluation. Updates require a separate prior directory and renewed approval
  for expanded permissions. Each attempt runs the checklist once and checks
  for changes to the source, including empty directories and permissions,
  after review. Safety and scan evidence must stay current until handoff.

- Breaking: Install plans now reject surrounding whitespace in plan and
  receipt IDs. The same rule applies to receipt IDs in runtime locks and
  plan IDs in execution evidence. Versions still allow surrounding whitespace.
- Migration: Recover each ID from the plan or receipt that issued it and
  pass it unchanged. Avoid trimming or reconstructing IDs.

- Block a skill `name` over 64 characters and a `description` over 1,024
  characters in `validate` and `build`, as `name_too_long` and
  `description_too_long`, matching the portable Agent Skills specification. A
  package that passed with a longer value is now blocked and must be shortened.
  No schema, receipt field or status value changed.

- Check the same file inventory for a skill folder, plugin child and package
  ZIP. Reject reordered evidence, conflicting file roles and paths that would
  collide on restore. Plugin quality now checks shared resources before child
  work. Saved releases and recovery archives reject padded candidate fields.
  Trim overlong frontmatter at the source, then capture fresh evidence.

- Declare a skill's invocation route once with `metadata.invocation`
  (`implicit` by default, or `explicit`). The new `prepare-invocation` route
  writes the matching Claude `disable-model-invocation` frontmatter key and
  Codex `policy.allow_implicit_invocation` setting only with `--apply`;
  `validate` and `build` stay read-only. Validation now accepts
  `disable-model-invocation` as a boolean frontmatter key. Managed checklist
  row 10 compares each host setting with the field and reports
  `invocation_claude_disagrees` or `invocation_codex_disagrees` in place of
  `invocation_settings_disagree`; `invocation_settings_invalid` and
  `skill_frontmatter_invalid` are unchanged. SOP-01 documented explicit-only skills as
  Blocked at row 10; that wording is gone. No Claude or Codex host was run.

- Matched evaluations reuse model metadata and parsed YAML within callbacks.
  They check current plugin source and safety before reading provider settings
  and again before calling the provider.

- Start CLI commands without loading unrelated services. Receipt validation
  now loads schemas on demand.

- Check an existing plugin against its previous directory with
  [whole-plugin update checks](docs/cli.md#whole-plugin-quality-composition).
  The v4 result records both trees and blocks changes to skill membership.

- Use the [local CLI](docs/cli.md#existing-local-routes) to validate a
  standalone skill, build a receipt or check intake with supplied ownership
  information. A blocked build returns a receipt without a manifest.
  The `inventory` command remains reserved.
  [#30](https://github.com/jscraik/skills-sdk/pull/30),
  [#150](https://github.com/jscraik/skills-sdk/pull/150)
- Compare a runtime copy with its source or maintain an existing entrypoint.
  Replacement requires an explicit `--apply` and a matching digest.
  [#32](https://github.com/jscraik/skills-sdk/pull/32)
- Check a complete plugin separately from its individual skills. Plugin
  validation binds the captured package to its own candidate identity.
  [#52](https://github.com/jscraik/skills-sdk/pull/52),
  [#93](https://github.com/jscraik/skills-sdk/pull/93)
- Assess scenario and scorer quality locally. Evaluation now requires text
  evidence and binds delivery probes to the plugin being evaluated.
  [#40](https://github.com/jscraik/skills-sdk/pull/40),
  [#200](https://github.com/jscraik/skills-sdk/pull/200)

### For maintainers

- Register reserved CLI commands from their capability and help metadata.
  Check the documented command inventory against the parser.

- Trial dynamic test batches on two CircleCI nodes with full revision checks.

- [Preview publisher branch cleanup](docs/circleci-publisher.md#retire-a-merged-branch)
  before approving the removal of a merged branch at its reviewed commit.

- Check release notes during PR validation. Package and dependency changes
  need a new entry under Unreleased. See the [changelog rules](CONTRIBUTING.md#changelog)
  for migration guidance and the internal refactor exception.

- Use the [verification phases](CODESTYLE.md#verification-for-maintainers-and-agents)
  for the pinned Python environment, local hooks, static checks, dependency
  audit and tests. The repository binds these checks to Codestyle 0.14.0.
  [#199](https://github.com/jscraik/skills-sdk/pull/199),
  [#201](https://github.com/jscraik/skills-sdk/pull/201)

## 0.1.0

- Establish the public, portable Python package boundary.
- Add typed inventory, intake, package, packaging, evaluation, risk, security,
  and candidate-bound receipt contracts.
- Add deterministic, non-executing scenario evaluation with candidate-bound
  observations, case results, receipts, and typed blocker outcomes.
- Add an explicit `scenario-set/v2`, observation, case-result, and evaluation-
  receipt family with additive `provider-identity/v2` for hardened,
  secret-free provider identity binding and digest-only exact-match decisions,
  while preserving `provider-identity/v1`, every v1 evaluation contract, and
  evaluator behavior.
- Make generic receipt parsing fail closed for unknown future or foreign wire
  versions while preserving explicit receipt-base, package v1/v2, and
  evaluation v1/v2 support.
- Add `package-receipt/v2` with canonical manifest/digest binding while
  preserving `package-receipt/v1` acceptance semantics.
- Add secret-free `registry-identity/v1` and deterministic,
  candidate-bound `registry-preparation/v1` contracts plus a local preparation
  service. The service composes package and hardening receipts without
  credentials, network access, registry mutation, or publication, and generic
  receipt parsing remains compatible with package and evaluation v1/v2.
- Add `package-safety-evidence/v1` with explicit `not_reviewed`,
  `reviewed_no_issue`, `issue_found`, and `metadata_insufficient` states.
  The additive receipt binds an exact package candidate, package digest,
  adapter identity, and digest-only evidence without introducing a generic
  safety boolean or making rights, admission, runtime, or publication claims.
- Add secret-free `provider-execution-request/v1` and
  `provider-execution-result/v1` adapter envelopes with candidate, scenario,
  provider-v2, idempotency, and digest bindings. The SDK supplies no provider
  client, credential handling, network execution, billing, or generic receipt
  interpretation for these contracts.
- Add portable `runtime-lock/v1` and `install-plan/v1` contracts with
  deterministic, candidate-bound, mutation-free lifecycle planning and a
  typed blocker for unrelated registry input receipts.
- Add separate adapter-supplied installation, rollback, discovery, activation,
  and runtime-outcome evidence contracts with portable digest bindings and no
  SDK-owned host mutation or runtime execution.
- Package versioned JSON Schemas and a semantic `SchemaRegistry` validator.
- Expose a boundary-only `skills-sdk` CLI with explicit lifecycle and Tessl
  preparation route names; no route publishes, installs, or mutates a runtime.
