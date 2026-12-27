# Stage 1 algorithm · Intent and intake

**Accepted design · 4 December 2026.** A developer or automation submits a prepared local candidate with explicit intent and source and owner evidence. Stage 1 decides whether it can proceed to the named local quality check, needs an ownership decision, or is blocked. The shared entry point is **Implemented** for the [local Python API](../../../../api.md#shared-stage-1-intake) using an operator-provided verifier. See the [decision record](decision-record.md).

The [S1 candidate intake state map](s1-candidate-intake-state-map.md) shows the implemented quality handoff and caller deadline and cancellation outcomes. The [S2 package quality state map](../s2/s2-package-quality-state-map.md) covers the local checks that receive the handoff.

## Implemented flow

A developer or automation calls `stage_one_intake(request, verifier=verifier)`
with a prepared local directory, an explicit intent and the expected source
identities. Stage 1 validates the source and asks the operator's verifier to
check the evidence for that exact capture. The caller can pass a `ready`
handoff to the named local quality check, which recaptures the source.

```mermaid
flowchart TD
    Capture["A–D · Select route and capture source"] -->|Observed selection| Evidence["E–F · Check rights and ownership"]
    Evidence -->|All subjects resolve and skills admit| Handoff["G–H · Bind quality inputs and confirm evidence"]
    Evidence -->|Pending ownership and no blocker| Pending([needs_owner_decision])
    Handoff -->|Confirmed| Ready([ready])
    Capture -->|Failure| Blocked([blocked])
    Evidence -->|Failure| Blocked
    Handoff -->|Failure| Blocked
```

Stage 1 compares the observed candidate and any applicable mode and child
pins at B. It carries those observed values and the optional baseline from D
in one selection. E and F use a single versioned evidence view. E indexes
subjects by repository and logical source path once for cross-subject
ownership claims. G compares the submitted quality inputs with the same
selection. H confirms the evidence through the same verifier.

The caller owns the prepared inputs and repository-to-revision mapping. The
operator's verifier authenticates the evidence, and the trusted owner-record
authority records any approved ownership change. A hold ends the attempt.
To retry, the caller submits a new request for fresh capture and evidence.

## Functional requirements

The gate letters follow the [approved algorithm](#algorithm). Each requirement names the decision a caller can observe.

| ID | Gate | Required behaviour |
| --- | --- | --- |
| FR-A | A · Route | Check the request shape, explicit intent, declared kind, source family and baseline presence against the [supported routes](#first-version-routes). Reject an invalid request or a known unsupported route before capture. |
| FR-B | B · Current capture | Use the declared route to capture the current source and compare its identity with the caller’s pin. For a plugin, also match the mode digest and the complete ordered list of immediate child paths and candidate identities. Return the capture findings or mismatch if the check fails. |
| FR-C | C · Consumer profile | Check that the captured package fits the selected local check. Return an unsupported-route blocker if the consumer cannot process it. |
| FR-D | D · Update baseline | For a skill or plugin update, recapture the baseline at its supplied revision. Require its expected identity and the current package ID. Require a supported baseline profile. Content may differ. Skip this gate on other supported intents. |
| FR-E | E · Evidence | Use one coherent verifier view to check identity, provenance and rights. Apply the [root and child evidence rules](#gate-e--plugin-wide-rights-and-evidence-conflicts). Missing authority, insufficient rights or incompatible claims on the same material block the request. |
| FR-F | F · Ownership | Apply the [decision and retry rules](#gate-f--ownership-decision-and-retry) to every subject in E’s view. A refusal or invalid decision takes precedence over a pending subject. Return `needs_owner_decision` for an unresolved subject if none blocks. Require `admit` for every downstream skill context before handoff. |
| FR-G | G · Local-check inputs | Validate the selected consumer’s versioned request, supplied inputs and bindings. Block on a missing input or failed contract or binding check. |
| FR-H | H · Handoff | Ask the same verifier to confirm the evidence version and its validity. If confirmation succeeds, return `ready` with the named consumer, validated inputs, observed bindings, confirmed version and confirmation time. Otherwise return `blocked`. |

## Non-functional requirements

| ID | Quality constraint | Suggested verification at implementation |
| --- | --- | --- |
| NFR-1 | Intake is read-only for the prepared source and any baseline. | Compare the files, bytes and modes before and after each outcome. |
| NFR-2 | The handoff identifies the exact captured inputs. For a plugin this includes its mode digest and the complete set of immediate children in capture order. | Change one mode while keeping the bytes fixed. Separately omit a child from the supplied bindings. Check that neither attempt produces a handoff. |
| NFR-3 | Ownership and rights decisions remain consistent within an attempt. Freshness is established at H’s confirmation time. A retry takes fresh captures and a new evidence view. | Record the verifier version used at E, F and H. Revoke a grant between gates, then retry and inspect the new attempt’s captures and view. |
| NFR-4 | A stopped attempt identifies the decisive gate and preserves the available evidence for the affected subject. A resolved ownership change retains its decision history. | Inspect the affected path and evidence references on failure. After a successful ownership retry, check that the prior owner, continuity failure and verified decision remain in the evidence. |

## Input–process–output (IPO)

| Input | Process | Output |
| --- | --- | --- |
| Caller’s intent, kind, prepared repository-backed directory, expected identity, applicable mode and child pins, and baseline inputs for an update | A–D select the route, capture the source, check the consumer profile and recapture any required baseline. | Observed bindings for E, or a blocker at the first failed gate. |
| Repository and rights evidence, submitted owners, and the operator-configured verifier with its owner records, grants and decision history | E checks the evidence. F resolves each subject in the same view and derives the downstream intake decisions. | Bindings and evidence for G, a blocker, or `needs_owner_decision` with the affected subject. |
| Selected consumer’s request and input bundle, observed bindings, and E’s evidence version | G checks the inputs. H confirms that the evidence is still current and valid. | A blocker or a `ready` handoff to the local check. The consumer performs its own recapture. |

## First-version routes

| Prepared input | Supported intent | Next local check |
| --- | --- | --- |
| Repository-backed standalone skill | `create`, `update`, `external-check` | `check-quality` with `local-check-request/v2` and supplied review evidence. Updates also pass the observed baseline identity and baseline directory. |
| Repository-backed skill-only plugin with canonical root `plugin.json` | `create`, `external-check` | `check-plugin-quality` with `plugin-quality-request/v1`, supplied child reviews and the presentation request. |
| Repository-backed skill-only plugin with a verified prior version | `update` | Pass the v4 quality request, child assessments, presentation request and `baseline_root=handoff.baseline_root` to `check_plugin_quality`. |

A plugin update without its baseline stops at A. A plugin outside the skill-only profile stops at C. Saved releases and recovery archives remain unsupported intake sources. The [existing source-specific contracts](../../../../api.md#read-only-intake) still apply on their own routes. A malformed plugin stays on the plugin inspection route. A standalone skill can enter local checks, and preparing it for managed release is a separate operation that produces a complete plugin candidate. [Managed release format](../../../../workflow.md#managed-release-format)

## Evidence and handoff

- **Pin the inputs.** The caller supplies the prepared directory, explicit intent and kind, the expected candidate identity and repository-backed source context. The expected identity comprises package ID, source revision and content digest. For a plugin, also pin the mode manifest digest and bind each immediate child by path and candidate identity. Match the complete set of captured children, in capture order.
- **Check the baseline independently.** For an update, the caller supplies the known comparison directory and its expected candidate identity from a prior capture. Recapture using the baseline's revision and require exact identity agreement and the same package ID as the current package. The current and baseline digests may match or differ. Reject a baseline on other intents. For plugins, bind the observed baseline mode digest alongside the current mode digest. Keep the ordered child paths unchanged.
- **Assign evidence ownership.** The caller establishes the repository-to-revision mapping and supplies the existing repository-backed context for a standalone skill and each plugin child. The caller also supplies an evidence verifier configured by the workflow operator outside the intake request. The verifier supplies versioned owner records keyed by repository, logical package path and package ID, and verifies issuer identity, delegation and decision history against those records. A request's declared owner, maintainer and check booleans are claims for Stage 1 to check. Capture binds the files and revision label. Repository provenance and rights depend on the supplied evidence. [Repository-backed intake](../../../../api.md#repository-backed-intake) · [Revision semantics](../../../../cli.md#revision-metadata-and-captured-content)
- **Use one versioned evidence view.** At E, ask the verifier for an immutable view covering the captured package and each applicable child. It includes the relevant provenance and rights evidence, issuer authority, owner records, delegations, revocations and effective decisions. The verifier returns an opaque version and evaluation time. E and F use only that view. If the verifier cannot supply a coherent view, return `blocked`.

### Gate E · Plugin-wide rights and evidence conflicts

The plugin owner named in the trusted root owner record, or a delegate whose verified grant explicitly covers attesting rights for that plugin, may issue the root attestation. Bind it to the captured plugin candidate, mode manifest digest and requested local-check intent. It names the rights basis for the plugin as a whole and covers every captured path outside the immediate skill subtrees, including shared assets and documentation. For third-party material in that scope, it references the applicable permission or licence evidence. The verifier checks the issuer's authority and evidence coverage. A maintainer listed in the request needs the same verified delegation as any other delegate.

Each captured child supplies its own rights evidence through its recorded owner or authorised delegate, bound to its path and candidate. Evaluate the root then children in capture order. Match repository, revision and package path to the same capture. Compare ownership and permissions where two records make claims about the same subject or material. Different owners or licences across distinct components are valid when all applicable grants cover the requested check. If a root and child assert incompatible facts for the same subject, or any relevant grant is missing or excludes the requested check, return `blocked` with the affected path and the available evidence references. A positive root attestation cannot substitute for child evidence. Consistent ownership claims that differ from the trusted owner record proceed to F only after E passes.

### Gate F · Ownership decision and retry

For the standalone skill, or for the plugin root and each child, compare the submitted owner with the trusted owner record in E's evidence view. On a mismatch, the last verified owner of record or a delegate with explicit authority to resolve that subject's ownership may approve or refuse the change. The view includes the effective decision from the verifier's trusted history, even when the caller omits it from the retry. Bind the decision to the subject, previous owner record version, proposed owner, intent and fresh capture. On the plugin route include root identity and mode digest, and include the child path and identity for a child decision. On an update include the observed baseline identity. Record the issuer, outcome and expiry. Use the view's evaluation time for all subjects.

A decision presented for a different binding, an issuer outside the verified scope, or a current refusal blocks. An otherwise valid expired approval, a missing decision, or an approval whose owner record has yet to be updated leaves the affected subject pending. For multiple subjects, a blocker takes precedence over a pending decision. Either outcome stops the handoff and retains the affected subject and decision reference where available.

To resume, the authority behind the trusted owner records must record the approved owner as current in a successor record that references the verified decision and the prior record. The retry recaptures source and baseline and reruns E with current rights evidence. At F, verify that the successor record and still-current approval agree with the retry's bindings and the submitted owner. For each downstream skill context, derive `owner_unchanged` by comparing its submitted owner with the verified current owner record. A matched successor record satisfies that comparison. Keep the prior owner, earlier continuity failure and verified decision in the Stage 1 evidence. Require `admit` from the existing intake decision rule for every downstream skill context before building the handoff.

### Gate H · Confirm evidence before handoff

After validating the local-check inputs, ask the same verifier to confirm that the exact evidence version used at E and F is still current and that the evidence relied on is still valid at confirmation time. A changed record, revoked grant, expired approval or unavailable confirmation returns `blocked` with the reason and the attempted evidence version. A retry starts a fresh attempt with a new capture and a new evidence view.

A `ready` handoff identifies the existing check and carries the candidate, the confirmed evidence version and confirmation time, and the validated request and supplied input bundle. Freshness is established at confirmation time. Both downstream checks recapture source as part of their own workflow. Stage 1 performs read-only checks and makes no release decision. [Standalone quality](../../../../cli.md#explicit-local-quality-workflow) · [Plugin quality profile](../../../../api.md#whole-plugin-quality-composition)

## Algorithm

```text
StageOne(request):
  A. Validate request shape, intent, kind, source family and baseline presence.
     If invalid or the route is unsupported before capture, return blocked.
  B. Capture current source with the selected route's validation policy.
     If capture fails or its candidate differs from the expected candidate, return blocked.
     For a plugin, also return blocked if the mode digest or the ordered list
     of immediate child paths and candidate identities differs from the supplied pins.
  C. Check the captured package fits the selected consumer's profile.
     If it does not, return blocked as unsupported.
  D. For an update, recapture the baseline. If capture fails, its identity
     differs from the expected baseline or its package ID differs from current,
     return blocked. Other intents skip baseline capture.
  E. Open one versioned evidence view. If unavailable or incoherent,
     return blocked. Use that view to check identity, provenance and rights.
     For a plugin, verify the root issuer's authority and non-child coverage,
     then verify each captured child's evidence. If any required evidence
     fails or overlapping root and child claims conflict, return blocked.
  F. Resolve ownership for every subject using E's evidence view.
     If any decision refuses or a presented decision
     has the wrong binding or issuer, return blocked with the subject and evidence.
     If any subject awaits a valid decision or a verified successor record,
     return needs_owner_decision.
     Derive owner_unchanged against the verified current record for each
     downstream skill context. If any derived decision is not admit,
     return blocked with its intake evidence.
  G. Validate the request and supplied input bundle for the selected local check.
     If required inputs are missing or fail contract or binding checks, return blocked.
  H. Ask the same verifier to confirm E's evidence version is still current
     and valid. If it changed, expired or cannot be confirmed, return blocked.
     Otherwise return ready with the selected check, inputs, observed bindings,
     confirmed evidence version and confirmation time.
```

```mermaid
flowchart TD
    Start([Submit intake request]) --> A{A · Valid request and supported route?}
    A -->|No| Stop([Return blocked with gate evidence])
    A -->|Yes| B{B · Candidate and applicable mode and ordered child pins match?}
    B -->|No| Stop
    B -->|Yes| C{C · Captured package fits the consumer?}
    C -->|No| Stop
    C -->|Yes| Update{Update intent?}
    Update -->|Yes| D{D · Baseline capture and identities match?}
    Update -->|No| E
    D -->|No| Stop
    D -->|Yes| E{E · One evidence view with valid rights and provenance?}
    E -->|No| Stop
    E -->|Yes| F{F · Ownership outcome in the same view}
    F -->|Refused, invalid decision or non-admit result| Stop
    F -->|Decision or successor record pending| Owner([Return needs_owner_decision])
    F -->|Current records match and skill contexts admit| G{G · Local check inputs valid and bound?}
    G -->|No| Stop
    G -->|Yes| H{H · Same evidence version still current and valid?}
    H -->|No or unconfirmed| Stop
    H -->|Yes| Ready([Return ready with inputs and confirmed evidence version])
```

## Worked checks

These are hand traces of the proposal. Each case varies only the named input.

| Case | Decisive path | Expected result |
| --- | --- | --- |
| Create a repository-backed standalone skill | A–C pass → skip D → E–H pass | `ready` for `check-quality`. |
| Update a standalone skill with new content | A–C pass → D matches the expected baseline and package ID → E–H pass | `ready` for `check-quality` with the current and baseline identities. The two content digests differ. |
| Update omits its baseline | A fails | `blocked` before capture. |
| Baseline bytes change after selection | D fails on recapture | `blocked` with baseline mismatch evidence. |
| Update a whole plugin | A–C accept a supported repository plugin → D recaptures the prior plugin → E–H confirm the evidence and v4 inputs | `ready` carries the baseline directory to plugin quality. A changed prior capture stops at D. |
| External check of a saved-release or recovery-archive source | A rejects the source family | `blocked` as unsupported by this shared entry point. |
| External check of a repository-backed skill-only plugin | B matches candidate and modes → C fits the consumer → skip D → E validates root and all child evidence → F–H pass | `ready` for `check-plugin-quality` with the exact child set. |
| External check of a declared plugin with malformed root `plugin.json` | B rejects structural capture | `blocked` with plugin findings, even if a child skill is valid. |
| External check of a structurally valid plugin with `mcp.json` | B passes → C rejects the profile | `blocked` as unsupported for the selected consumer. |
| External plugin changes a file mode with the bytes intact | B sees a matching candidate but a different mode digest | `blocked` before the handoff. |
| Plugin request omits the pin for its only captured child | B matches the root candidate and mode digest, then compares one captured child path and candidate identity with an empty supplied list | `blocked` at B with `stage_one_plugin_binding_mismatch`. |
| External plugin is missing one child's rights evidence | E fails | `blocked` with the child path and missing evidence. |
| A maintainer attests plugin-wide rights without a verified grant | E cannot verify the root issuer | `blocked` at the root. |
| Root permits a local check of a child asset, but that child's licence evidence excludes the check | E finds incompatible claims for the same material | `blocked` with the child asset path and both evidence references. |
| Plugin and child have different owners and both supply applicable rights evidence | E verifies the claims for their distinct scopes → F–H pass | `ready` for `check-plugin-quality`. |
| Ownership disputed, or approval expired | F finds no current resolution | `needs_owner_decision`. |
| Owner approves but the trusted record still names the prior owner | F finds no verified successor record | `needs_owner_decision`. |
| Owner approves, the trusted successor record names the approved owner and fresh context agrees | Retry passes E → F verifies the successor, derives `owner_unchanged` from the record in the same view and gets `admit` → G and H pass | `ready` for the selected check. The previous owner and earlier continuity failure remain in Stage 1 evidence. |
| Recorded owner refuses and the caller omits the refusal from the retry | F retrieves the current refusal from the verifier | `blocked` with the decision reference. |
| A delegate submits an ownership decision beyond its verified authority | F rejects the issuer for that subject | `blocked` with the decision reference. |
| One plugin child awaits approval and a second child has a current refusal | F evaluates both subjects and gives the refusal precedence | `blocked` with the second child's path and decision reference. |
| Source corrected and repinned, but retry reuses approval for prior bytes | B matches the new pin → F rejects the prior candidate binding | `blocked`. Obtain a fresh decision for the new capture. |
| Ownership resolved but the plugin presentation request is missing | F resolves → G fails | `blocked` with the missing input. |
| The plugin owner revokes the root attester's delegation between E and F | E accepts the grant in version 17 → F uses version 17 → G passes → H sees version 18 with the revocation | `blocked` with the stale evidence version and revocation. A new attempt using version 18 blocks at E if it still relies on the revoked grant. |
| The verifier is unavailable before returning `ready` | E–G pass → H cannot confirm freshness | `blocked` with the attempted evidence version. |

## Worked-case coverage

Each row uses the case name from the [approved hand traces](#worked-checks) and cites the IDs from the [functional requirements](#functional-requirements) and [non-functional requirements](#non-functional-requirements) that its decisive path or result illustrates.

| Approved case | Requirements illustrated |
| --- | --- |
| Create a repository-backed standalone skill | FR-A, FR-G, FR-H |
| Update a standalone skill with new content | FR-D, FR-G, FR-H, NFR-2 |
| Update omits its baseline | FR-A |
| Baseline bytes change after selection | FR-D, NFR-2, NFR-4 |
| Update a whole plugin | FR-A, FR-D, FR-G, FR-H |
| External check of a saved-release or recovery-archive source | FR-A |
| External check of a repository-backed skill-only plugin | FR-B, FR-C, FR-E, FR-G, FR-H, NFR-2 |
| External check of a declared plugin with malformed root `plugin.json` | FR-B |
| External check of a structurally valid plugin with `mcp.json` | FR-C |
| External plugin changes a file mode with the bytes intact | FR-B, NFR-2 |
| Plugin request omits the pin for its only captured child | FR-B, NFR-2. See the empty-child case in [`test_plugin_rejects_unusable_inputs`](../../../../../tests/test_stage_one_intake.py). |
| External plugin is missing one child's rights evidence | FR-E, NFR-4 |
| A maintainer attests plugin-wide rights without a verified grant | FR-E |
| Root permits a local check of a child asset, but that child's licence evidence excludes the check | FR-E, NFR-4 |
| Plugin and child have different owners and both supply applicable rights evidence | FR-E, FR-F, FR-H |
| Ownership disputed, or approval expired | FR-F |
| Owner approves but the trusted record still names the prior owner | FR-F |
| Owner approves, the trusted successor record names the approved owner and fresh context agrees | FR-F, FR-H, NFR-3, NFR-4 |
| Recorded owner refuses and the caller omits the refusal from the retry | FR-F, NFR-4 |
| A delegate submits an ownership decision beyond its verified authority | FR-F, NFR-4 |
| One plugin child awaits approval and a second child has a current refusal | FR-F, NFR-4 |
| Source corrected and repinned, but retry reuses approval for prior bytes | FR-B, FR-F, NFR-2 |
| Ownership resolved but the plugin presentation request is missing | FR-G |
| The plugin owner revokes the root attester's delegation between E and F | FR-E, FR-F, FR-H, NFR-3 |
| The verifier is unavailable before returning `ready` | FR-H, NFR-3, NFR-4 |

**Coverage gaps.** The hand traces do not demonstrate source preservation (NFR-1). Other branches without a dedicated case include a baseline supplied on a non-update (FR-A), an incoherent view at E (FR-E), a derived non-admit result at F (FR-F), and a supplied but incorrectly bound local-check input at G (FR-G). These are candidates for implementation tests. The existing hand traces record expected outcomes.

<a id="acceptance-for-implementation"></a>

## Implementation and verification

Use the [local Python entry point](../../../../api.md#shared-stage-1-intake),
`skills_sdk.intake.stage_one_intake(request, verifier=verifier)`.
On 5 December 2026, all 39 local Stage 1 tests passed with an injected verifier
at revision `92bb458ccc79b865d0e1b1cf52be9421899e4033`. The command ran from
the repository root in the pinned environment.

```bash
mise exec -- uv run --frozen --extra images pytest -o addopts= -q tests/test_stage_one_intake.py tests/test_stage_one_intake_evidence.py
```

The [handoff tests](../../../../../tests/test_stage_one_intake.py) passed ready
handoffs to both quality consumers. The
[evidence tests](../../../../../tests/test_stage_one_intake_evidence.py) covered
ownership holds and resumption, rights conflicts, stale approvals, revocation,
expiry and unavailable confirmation. The 25 worked cases remain hand traces.

### Stage 1 deadline and cancellation

**Accepted design · 5 December 2026.** The calling workflow owns one deadline
for the entire attempt. It chooses the duration and measures elapsed time
with a monotonic clock. The verifier adapter owns timeouts on its requests.
Opening the view (E) and confirming it (H) each use the remaining attempt
budget. Neither call starts a new budget.

| What the caller observes | Outcome |
| --- | --- |
| Stage 1 returns before the deadline and the caller has not cancelled | Use the existing `ready`, `blocked` or `needs_owner_decision` result. |
| The deadline is reached before the caller receives a result, including a wait at B, D, E or H | Stop waiting and report an attempt timeout. Include the gate only if observed. Withhold the handoff. |
| The caller cancels before receiving a result | Stop waiting and report cancellation separately from timeout. Withhold the handoff. |
| A result arrives after timeout or cancellation | Discard the result, including any `ready` handoff. A retry starts a new attempt with fresh captures and evidence. |

Timeout and cancellation are caller outcomes. Stage 1 still owns its gate
results. A deadline bounds the caller's wait. Work may still be running.
If the caller uses workers, bound in-flight attempts and count a timed-out or
cancelled worker until it exits. Guaranteed termination of the underlying
work would require a separate execution boundary and cleanup evidence.

**Implemented for the [async caller](../../../../api.md#bound-the-callers-wait).**
`StageOneCaller` uses one budget across worker submission and the running
attempt, and passes the remaining duration to both verifier calls. A full
worker pool returns `capacity_exceeded` without starting intake. The synchronous
entry point still waits for its dependencies. The original Algorithmic Design
0.1.7 step checker identified four unresolved silence checks inside that
synchronous entry point.

The [caller tests](../../../../../tests/test_stage_one_caller.py) exercise
controlled silence at B, D, E and H, explicit and native task cancellation,
late success, prompt blockers and verified handoffs. They also cover
retention of a worker slot and fresh retry. Adapter-specific network timeout
behavior and termination of a blocked worker are outside this proof.

## Related workflow state maps

Later stages cover [matched evaluation](../s4/matched-evaluation-state-map.md), [publication](../s5/s5-publication-state-map.md) and [installation](../s5/s5-installation-state-map.md).

## State map and build direction

Use the [stage state map](s1-candidate-intake-state-map.md) for the attempt outcomes and recovery paths.

SDK intake maintainers support repository plugin updates with a bound baseline and current ownership evidence. Other source families remain planned.

**Completion evidence.** The [plugin update tests](../../../../../tests/test_stage_one_update.py) cover rejection of a changed baseline, a successful handoff after restoration and rejection of an unsupported prior profile. Cancellation remains a separate caller check.
