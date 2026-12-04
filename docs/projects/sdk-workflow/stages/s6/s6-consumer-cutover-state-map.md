# S6 consumer cutover and retirement state map

This map follows one inventoried legacy consumer and the commands or
documents it relies on. Use the [capability inventory](../../../../migration-map.md#capability-disposition)
to find the current disposition. A consumer can move to a verified SDK or
Foundry route, or its legacy route can be explicitly retired.

**Planned** marks the target consumer transitions. The states describe the
evidence a maintainer needs to record. This map carries no consumer cutover
or retirement evidence.

```mermaid
stateDiagram-v2
    direction TB
    state "Legacy use inventoried" as Inventory
    state "Replacement under test" as Test
    state "Cutover held" as Hold
    state "Consumer moved" as Moved
    state "Legacy route retired" as Retired
    [*] --> Inventory: Identify caller and source [planned]
    Inventory --> Test: Select supported route [planned]
    Inventory --> Retired: Remove route [planned, approved, dependants cleared]
    Inventory --> Hold: Hold [planned, disposition unresolved]
    Test --> Hold: Hold [planned, proof missing or failed]
    Hold --> Inventory: Reassess [planned, evidence updated]
    Test --> Moved: Switch caller [planned, clean-room proof passes]
    Moved --> Retired: Remove old route [planned, dependants cleared]
    Retired --> [*]
```

| Event or result | Evidence and next action |
| --- | --- |
| Inventory legacy use | Record the production caller, source revision, commands and documentation, input forms, policy and failure semantics. Identify an owner and a proposed replacement or explicit retirement decision. |
| Test the replacement | Compare representative accepted and rejected cases through both public entrypoints. Record deliberate differences. Exercise the real downstream consumer against a released, pinned SDK package with sibling checkouts absent. For Foundry intake, verify it preserves blocked candidates and delegates lifecycle checks to the SDK. |
| Hold cutover | Keep the existing route while the replacement or retirement decision is unresolved. Record the failing check or the blocker and nearest available evidence. Revisit once the gap is resolved. |
| Switch the caller | Record the consumer, exact SDK release and entrypoint, and successful clean-room invocation. Verify the caller's intended route and retain the receipts or typed results for that invocation. |
| Retire the legacy route | Retain the verified replacement or reviewed decision to retire the route. Before removal, verify that no active caller needs the old imports, subprocesses, paths or fixtures. Update the inventory for the commands and documents covered. |

One consumer's disposition contributes evidence to the separate
[Agent-Skills retirement conditions](../../../../../ARCHITECTURE.md#product-ownership-and-migration).
Repository-wide retirement also needs independent SDK lifecycle entrypoints,
portable evaluation evidence, clean-room SDK and Foundry runs, and reviewed
coverage for every former command and document. See the
[workflow migration proof](../../../../compatibility.md#workflow-migration-proof) for the
required comparisons and evidence. Return to the
[S6 checklist](../../tasks.md#ordered-checklist).
