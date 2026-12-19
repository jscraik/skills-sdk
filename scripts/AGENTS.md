---
schema_version: 1
---

# Validation and maintenance scripts

Follow the [repository agent guidance](../AGENTS.md).

- When changing a validation entrypoint, trace its callers in the local
  wrappers and [CircleCI configuration](../.circleci/config.yml). Check the
  [validation phases](../docs/standards.md#validation-scope-and-phases)
  and test both the accepted case and a rejection through the affected route.
  Keep unknown changes on the full validation path.
- When changing schema generation, check drift and the hand-maintained
  resources using the [schema checks](../AGENTS.md#development-and-validation).
  Edit the generator or owning model before regenerating its outputs.
- When changing diagnostic capture, preserve the validation exit status and
  keep redacted records outside the package. Verify the
  [retention contract](../docs/standards.md#package-validation-diagnostics)
  with disposable inputs.
