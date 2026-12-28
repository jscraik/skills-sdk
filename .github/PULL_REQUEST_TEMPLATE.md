<!--
Write for maintainers. Use `n.a.` with a concrete reason when a field does not
apply. Do not include secrets, raw transcripts, bulky telemetry, or local
absolute paths.
This layout follows the shared jscraik/.github pull request template.
-->

## Summary

- Problem:
- Change:
- Intended outcome:
- Out of scope:

## Impact and risk

- Public API impact:
- Schema impact:
- Provider impact:
- Runtime impact:
- Distribution impact:
<!-- Add a new bullet under ## Unreleased in CHANGELOG.md for shipped changes.
Start Compatibility impact with Breaking: for a breaking change and add a
Migration: bullet. See CONTRIBUTING.md for internal refactors and security fixes. -->
- Compatibility impact:
<!-- Name the affected consumers, recovery steps, and any untested recovery. -->
- Risk and rollback:

## Evidence

<!-- Give before and after proof from the actual entry point. Identify the
environment, link the evidence, and label any inference. -->
- Before:
- After:
- Operator path:
- Evidence:
- Untested paths and limitations:

<!-- Identify the tested revision and report hosted results for the current PR commit. -->
- Regression coverage:
<!-- Run commands from the repository checkout root. Add one evidence line for each command:
- Command: `bash scripts/validate-repository.sh` -> pass
- Command: `MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" mise exec -- uv run --frozen pytest tests/test_python_shape.py -q` -> blocked (reason)
-->
- Untested or blocked paths:

## Reviewer focus

<!-- Name the decision, boundary, or file that needs attention. -->
- Reviewer focus:

## Readiness

- Create readiness:
- Update readiness:
  - Tessl approval:
- Guarded body refresh:
<!-- Report verdicts for the current PR commit. A requested review stays
pending until it completes. -->
- CodeRabbit:
- Codex:
  - Code review:
  - Security review:
- Unresolved findings:

- [ ] The branch is dedicated to this change and is not `main`.
- [ ] Core, provider, runtime, and distribution claims are separated.
- [ ] Public contracts include schema and compatibility proof.
- [ ] Required validation passed without a waiver or suppression.
- [ ] Private package source, generated receipts, and credentials are absent.
- [ ] The PR body was refreshed only through the receipt-bound body helper.
- [ ] The branch will be removed after merge.
