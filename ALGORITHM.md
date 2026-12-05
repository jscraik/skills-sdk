# Skills SDK lifecycle algorithm

**Design overview.** A developer or workflow operator starts with a prepared
candidate and advances it through the checks and decisions that apply to that
route. **Implemented** identifies a callable path. **Planned** identifies a
handoff or transition that the managed workflow still needs to implement.
The [workflow policy](docs/workflow.md#ordered-gates-and-correction-loops)
defines gate order and authority. The [architecture](ARCHITECTURE.md) explains
which code owns each boundary.

## Lifecycle handoffs

The caller supplies the candidate, intent and applicable evidence. Each stage
returns a decision, a receipt or an explicit handoff. Carry forward the exact
candidate identity and any required baseline, plugin mode digest and child
bindings. Keep the [stage checklist](docs/projects/sdk-workflow/tasks.md#ordered-checklist)
as the delivery status record.

| Stage | Input and decision | Handoff and implementation boundary |
| --- | --- | --- |
| S1 · Intake | Take a prepared local candidate, explicit intent, applicable baseline and an operator-supplied evidence verifier. Bind the capture and confirm the evidence. | **Implemented:** the caller can pass a supported `ready` handoff to S2. A blocker, ownership hold, deadline or cancellation prevents the handoff. **Planned:** broader managed intake, including existing-plugin updates. [Stage 1 algorithm](docs/projects/sdk-workflow/stages/s1/ALGORITHM.md) · [Intake map](docs/projects/sdk-workflow/stages/s1/s1-candidate-intake-state-map.md) |
| S2 · Package quality | Take the bound quality inputs and recapture the source. Apply the checks for a standalone skill or a supported skill-only plugin, including applicable child and presentation checks. | **Implemented:** retain `local_checks_passed` or the blocked stage and its evidence. **Planned:** join local results with the remaining managed release preparation and admission evidence for S3. [Stage 2 algorithm](docs/projects/sdk-workflow/stages/s2/ALGORITHM.md) · [Quality map](docs/projects/sdk-workflow/stages/s2/s2-package-quality-state-map.md) |
| S3 · Pre-execution admission | Take a selected case and its candidate-bound safety evidence. Check the request and source before adapter access. | **Implemented:** a local gate pass allows the selected-case checks. **Planned:** joined admission to managed evaluation with applicable independent review, scanner proof and renewed approval when permissions expand. [Admission map](docs/projects/sdk-workflow/stages/s3/s3-pre-execution-admission-state-map.md) |
| S4 · Matched evaluation | Take the pinned candidate, baseline and comparison controls. Run the applicable local comparison and retain its decision. | **Implemented:** a qualifying local selection can create a frozen cloud handoff. The cloud entrypoint validates the handoff and calibration inputs before adapter access. Retain failed cases or declines for S6. **Planned:** the managed transition from a selected candidate and its evaluation evidence into S5 release preparation. [Matched evaluation map](docs/projects/sdk-workflow/stages/s4/matched-evaluation-state-map.md) |
| S5 · Publication and installation | Take the exact checked candidate and destination evidence for local preparation. Plan installation for the chosen runtime and exact version. | **Implemented:** local registry preparation and local install planning. **Planned:** authorised publication and readback, then separately authorised installation with host verification or rollback. After an uncertain submission, verify the same destination and version before considering a retry. [Publication map](docs/projects/sdk-workflow/stages/s5/s5-publication-state-map.md) · [Installation map](docs/projects/sdk-workflow/stages/s5/s5-installation-state-map.md) |
| S6 · Regression and consumer transition | Take a retained execution result, affected cases, named owners and a corrected rerun plan. Track legacy consumers through the capability inventory separately. | **Implemented:** an explicit matched rerun records `blocked`, `open` or `closed` with its evidence. **Planned:** automatic feedback routing and rerun initiation, plus verified consumer cutover or explicit retirement. [Regression map](docs/projects/sdk-workflow/stages/s6/s6-regression-state-map.md) · [Consumer cutover map](docs/projects/sdk-workflow/stages/s6/s6-consumer-cutover-state-map.md) |

## Requirements

| ID | Rule |
| --- | --- |
| FR1 | Pass a handoff only when the producing stage permits it. Retain the blocker or hold and correct the affected input before starting a fresh attempt. |
| FR2 | The receiving stage checks its own inputs and bindings. If the source changes, recapture it and renew the evidence affected by the change. |
| FR3 | Keep local results, evaluation selection, publication, installation and regression closure as distinct decisions. Publication and host apply each require their own authority and evidence. |
| NFR1 | The exercised S1 and S2 routes leave the source tree unchanged. Check the before and after tree in the handoff tests. |
| NFR2 | With `StageOneCaller`, the whole S1 attempt shares one monotonic deadline. Explicit cancellation or expiry withholds the result. The worker keeps its slot until it exits. |

## Implemented handoff procedure

The caller runs each operation explicitly. This procedure covers S1 and S2.
The later implementation and authority boundaries are in the handoff table.

```text
S1  Run intake for the prepared candidate with the operator's verifier.
    With StageOneCaller, stop waiting on the attempt deadline or cancellation.
    If the outcome is not ready, return it without invoking quality.
S2  Run the named quality check with the ready handoff's bound inputs.
    Recapture the source and check the supplied candidate bindings.
    Return the local quality result and retain its findings or evidence.
```

S1 can return a blocker when the verifier reports unavailable evidence.
The [caller deadline](docs/projects/sdk-workflow/stages/s1/ALGORITHM.md#stage-1-deadline-and-cancellation)
also covers silence during the caller's wait. S2 checks local inputs and
supplied evidence in this trace. The S1 deadline ends with the S1 attempt.
The trace establishes no S2 wall-clock bound.

## Worked trace · S1 to S2

Start with the synthetic standalone skill in the `create` case. The caller
supplies the expected candidate identity, the matching quality request and
an injected verifier. The verifier opens evidence version `17` and confirms
that version before S1 returns `ready`. The caller passes the returned
`check-quality` handoff to the local quality service. S2 recaptures the source
and returns `local_checks_passed`. Compare the input tree before and after
both calls. [Standalone handoff test](tests/test_stage_one_intake.py#L156)

| Case | Observable result | Evidence |
| --- | --- | --- |
| Bound standalone create · FR1, FR2, NFR1 | S1 returns `ready` with the requested candidate. S2 returns `local_checks_passed` and the tree is unchanged. | [Successful handoff](tests/test_stage_one_intake.py#L156) |
| Plugin file mode changes after S1 · FR2 | S2 returns `plugin_quality_root_mismatch` before child checks. The content identity can still match while the mode digest differs. | [Mode drift after handoff](tests/test_stage_one_intake.py#L242) |
| Cancellation during confirmation · FR1, NFR2 | The caller returns `cancelled` without a handoff and keeps the worker counted until it exits. | [Cancellation test](tests/test_stage_one_caller.py#L149) |

The trace ends at the local quality result. It uses fixture evidence and does
not exercise the planned release, publication, installation or cutover
transitions. FR3 is a lifecycle boundary documented in the stage maps and
[delivery policy](docs/workflow.md#delivery-and-proof).
