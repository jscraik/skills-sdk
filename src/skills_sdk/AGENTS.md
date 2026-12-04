---
schema_version: 1
---

# Skills SDK source guidance

Follow the [repository agent guidance](../../AGENTS.md) and
[code style](../../CODESTYLE.md). Use the [source README](README.md) to find
the owning package and the [dependency rules](../../ARCHITECTURE.md#dependency-direction-and-boundaries)
before moving logic between packages.

- Keep portable contracts in `core` and `models`. Services own policy and
  return typed results. The CLI parses input, invokes services and renders
  those results. Verify documented output and exit status when changing a
  command.
- Keep inspection read-only. Route source creation or host changes through
  their explicit operations. Preserve candidate identity across evidence
  and keep provider and host effects at the integration boundary.
- When changing a public contract, follow the
  [contract acceptance procedure](../../CONTRIBUTING.md#contract-acceptance-and-review).
  Update its owning model and applicable schema together. Use the
  [schema validation routes](../../AGENTS.md#development-and-validation)
  for generator-managed and hand-maintained resources.
