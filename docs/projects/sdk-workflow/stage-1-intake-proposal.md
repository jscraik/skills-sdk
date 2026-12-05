# Decision record · Stage 1 intent and intake

**Accepted design · 4 December 2026.** The first shared intake entry point covers repository-backed standalone skill create, update and external checks, and repository-backed skill-only plugin create and external checks. This revision supersedes the earlier, broader Stage 1 design.

Explicit intent prevents an update with a missing baseline from taking the create route. A single versioned evidence view keeps rights and ownership checks consistent. Confirmation before handoff blocks stale, expired or unverifiable evidence.

The [Stage 1 intake algorithm](stage-1-intake/ALGORITHM.md) owns the accepted rules, pseudocode, flowchart and worked cases. It links to the shared local API and its acceptance tests.
