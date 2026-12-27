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
as the delivery status record. The [current resume point](docs/projects/sdk-workflow/tasks.md#proof-lanes-and-resume-point)
records the next proof for each delivery slice.

## Nine pipeline responsibilities

The SOP Library groups the workflow into nine responsibilities. Select the
applicable groups for the task. S1–S6 in the delivery checklist track
implementation work across those groups. [SOP responsibility map](https://app.gitbook.com/s/LPBp9a5CQxto2B9oZiDw/start/concepts#the-nine-responsibility-groups)

| Pipeline stage | Algorithm | State map | Delivery slice |
| --- | --- | --- | --- |
| 01 · Identity | [Intake and candidate binding](docs/projects/sdk-workflow/stages/s1/ALGORITHM.md) | [State map](docs/projects/sdk-workflow/stages/s1/s1-candidate-intake-state-map.md) | S1 |
| 02 · Validation | [Package validation and quality](docs/projects/sdk-workflow/stages/s2/ALGORITHM.md) | [State map](docs/projects/sdk-workflow/stages/s2/s2-package-quality-state-map.md) | S2 |
| 03 · Security | [Pre-execution admission](docs/projects/sdk-workflow/stages/s3/ALGORITHM.md) | [State map](docs/projects/sdk-workflow/stages/s3/s3-pre-execution-admission-state-map.md) | S3 |
| 04 · Eval prep | [Evaluation preparation](docs/projects/sdk-workflow/pipeline/stage-04/ALGORITHM.md) | [State map](docs/projects/sdk-workflow/pipeline/stage-04/STATE-MAP.md) | S3 and S4 |
| 05 · Local eval | [Local evaluation](docs/projects/sdk-workflow/pipeline/stage-05/ALGORITHM.md) | [State map](docs/projects/sdk-workflow/pipeline/stage-05/STATE-MAP.md) | S4 |
| 06 · Cloud eval | [Cloud evaluation](docs/projects/sdk-workflow/pipeline/stage-06/ALGORITHM.md) | [State map](docs/projects/sdk-workflow/pipeline/stage-06/STATE-MAP.md) | S4 |
| 07 · Staging | [Staging](docs/projects/sdk-workflow/pipeline/stage-07/ALGORITHM.md) | [State map](docs/projects/sdk-workflow/pipeline/stage-07/STATE-MAP.md) | S5 |
| 08 · Publication | [Publication](docs/projects/sdk-workflow/pipeline/stage-08/ALGORITHM.md) | [State map](docs/projects/sdk-workflow/pipeline/stage-08/STATE-MAP.md) | S5 |
| 09 · Runtime | [Runtime](docs/projects/sdk-workflow/pipeline/stage-09/ALGORITHM.md) | [State map](docs/projects/sdk-workflow/pipeline/stage-09/STATE-MAP.md) | S5 |

Start with the earliest unresolved handoff on the route under development.
Use the stage algorithm's build direction to identify the owning work and
the evidence needed for completion. The
[delivery record](docs/projects/sdk-workflow/tasks.md#proof-lanes-and-resume-point)
tracks progress across slices.

S6 covers regression and consumer transition across the pipeline. The
[Tessl archive rehearsal](.tessl/stage78-test/skills/validate-archive/SKILL.md)
exercises local archive checks. Verified publication requires live destination evidence.

## Delivery slice details

| Delivery slice | Input and decision | Handoff and implementation boundary |
| --- | --- | --- |
| S1 · Intake | Take a prepared local candidate, explicit intent, applicable baseline and an operator-supplied evidence verifier. Bind the capture and confirm the evidence. | **Implemented:** supported repository plugins, including updates with a bound baseline, can pass a `ready` handoff to S2. A blocker, ownership hold, deadline or cancellation prevents the handoff. **Planned:** intake from other source families. [Stage 1 algorithm](docs/projects/sdk-workflow/stages/s1/ALGORITHM.md) · [Intake map](docs/projects/sdk-workflow/stages/s1/s1-candidate-intake-state-map.md) |
| S2 · Package quality | Take the bound quality inputs and recapture the source. Apply the checks for a standalone skill or a supported skill-only plugin, including applicable child and presentation checks. | **Implemented:** retain `local_checks_passed` or the blocked stage and its evidence. Managed admission joins supported repository plugin quality checks with independent review before S3. **Planned:** remaining managed release preparation. [Stage 2 algorithm](docs/projects/sdk-workflow/stages/s2/ALGORITHM.md) · [Quality map](docs/projects/sdk-workflow/stages/s2/s2-package-quality-state-map.md) |
| S3 · Pre-execution admission | Take a selected case and its candidate-bound safety evidence. Check the request and source before adapter access. | **Implemented:** the local gate admits selected-case checks, and whole-plugin safety re-verifies the supplied validation envelope against current source. Managed admission checks independent review and scanner evidence and requires renewed approval for expanded permissions before evaluation preparation. [Stage 3 algorithm](docs/projects/sdk-workflow/stages/s3/ALGORITHM.md) · [Admission map](docs/projects/sdk-workflow/stages/s3/s3-pre-execution-admission-state-map.md) |
| S4 · Matched evaluation | Take the pinned candidate, baseline and comparison controls. Run the applicable local comparison and retain its decision. | **Implemented:** a qualifying local selection can create a frozen cloud handoff. The cloud entrypoint validates the handoff and calibration inputs before adapter access. Retain failed cases or declines for S6. **Planned:** the managed transition from a selected candidate and its evaluation evidence into S5 release preparation. [Stage 4 algorithm](docs/projects/sdk-workflow/stages/s4/ALGORITHM.md) · [Matched evaluation map](docs/projects/sdk-workflow/stages/s4/matched-evaluation-state-map.md) |
| S5 · Publication and installation | Take the exact checked candidate and destination evidence for local preparation. Plan installation for the chosen runtime and exact version. | **Implemented:** whole-plugin build, hardening and deterministic ZIP emission, local registry preparation and local install planning. **Planned:** bind verified archive and export evidence to the final release gates. **Planned:** authorised publication and readback, then separately authorised installation with host verification or rollback. After an uncertain submission, verify the same destination and version before considering a retry. [Stage 5 algorithm](docs/projects/sdk-workflow/stages/s5/ALGORITHM.md) · [Publication map](docs/projects/sdk-workflow/stages/s5/s5-publication-state-map.md) · [Installation map](docs/projects/sdk-workflow/stages/s5/s5-installation-state-map.md) |
| S6 · Regression and consumer transition | Take a retained execution result, affected cases, named owners and a corrected rerun plan. Track legacy consumers through the capability inventory separately. | **Implemented:** an explicit matched rerun records `blocked`, `open` or `closed` with its evidence. **Planned:** automatic feedback routing and rerun initiation, plus verified consumer cutover or explicit retirement. [Stage 6 algorithm](docs/projects/sdk-workflow/stages/s6/ALGORITHM.md) · [Regression map](docs/projects/sdk-workflow/stages/s6/s6-regression-state-map.md) · [Consumer cutover map](docs/projects/sdk-workflow/stages/s6/s6-consumer-cutover-state-map.md) |

## Requirements

### Functional requirements

| ID | Rule |
| --- | --- |
| FR1 | Pass a handoff only when the producing stage permits it. Retain the blocker or hold and correct the affected input before starting a fresh attempt. |
| FR2 | The receiving stage checks its own inputs and bindings. If the source changes, recapture it and renew the evidence affected by the change. |
| FR3 | Keep local results, evaluation selection, publication, installation and regression closure as distinct decisions. Publication and host apply each require their own authority and evidence. |

### Non-functional requirements

| ID | Rule |
| --- | --- |
| NFR1 | The exercised S1 and S2 routes leave the source tree unchanged. Check the before and after tree in the handoff tests. |
| NFR2 | With `StageOneCaller`, the whole S1 attempt shares one monotonic deadline. Explicit cancellation or expiry withholds the result. The worker keeps its slot until it exits. |

## Input–process–output

| Input | Process | Output |
| --- | --- | --- |
| Local candidate, intent, applicable baseline and evidence verifier | Intake captures the candidate and confirms the evidence version before handoff. | A bound quality handoff, a blocker or an ownership hold. With `StageOneCaller`, timeout and cancellation also withhold the handoff. |
| Ready handoff and bound quality request | Quality recaptures the candidate and checks applicable child, content and presentation evidence in order. | A local result with findings and evidence. A correction starts a fresh check. |

## Implemented handoff procedure

The caller can use [managed admission](docs/api.md#managed-plugin-admission)
to join stages 01–03 for supported repository plugins. The separate S1 and
S2 operations below also remain available.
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

## Step review

| Step | Actor, inputs and decision | Result and progress | Unavailable input or silence |
| --- | --- | --- | --- |
| S1 | The intake service uses the caller's candidate, intent and verifier. It issues a handoff only after the gate sequence confirms the evidence. | A finite gate sequence returns an intake result. The async caller bounds its own wait and discards late results. | Unavailable evidence blocks. Synchronous dependency silence remains open. The async caller can stop waiting while the worker retains its slot until it exits. |
| S2 | The quality service takes the bound request and live source from the caller. It compares the capture and runs the checks for the named route. | The finite check sequence stops at the first blocker or returns local success after the final comparison. | Missing required evidence blocks. The handoff establishes no wall-clock deadline for S2 if a dependency stalls. |

See the [S1 caller contract](docs/projects/sdk-workflow/stages/s1/ALGORITHM.md#stage-1-deadline-and-cancellation)
and the [S2 algorithm](docs/projects/sdk-workflow/stages/s2/ALGORITHM.md#algorithm).

## Worked trace · S1 to S2

Start with the synthetic standalone skill in the `create` case. The caller
supplies the expected candidate identity, the matching quality request and
an injected verifier. The verifier opens evidence version `17` and confirms
that version before S1 returns `ready`. The caller passes the returned
`check-quality` handoff to the local quality service. S2 recaptures the source
and returns `local_checks_passed`. Compare the input tree before and after
both calls. [Standalone handoff test](tests/test_stage_one_intake.py#L156)

| Case and coverage | Expected result | Recorded fixture evidence |
| --- | --- | --- |
| Bound standalone create · FR1, FR2, NFR1 | S1 returns `ready` with the requested candidate. S2 returns `local_checks_passed` and the tree is unchanged. | [Successful handoff](tests/test_stage_one_intake.py#L156) |
| Plugin file mode changes after S1 · FR2 | S2 returns `plugin_quality_root_mismatch` before child checks. The content identity can still match while the mode digest differs. | [Mode drift after handoff](tests/test_stage_one_intake.py#L242) |
| Cancellation during confirmation · FR1, NFR2 | The caller returns `cancelled` without a handoff and keeps the worker counted until it exits. | [Cancellation test](tests/test_stage_one_caller.py#L149) |

The fixture trace covers the local handoff. Release, publication, installation
and cutover require the evidence in the stage maps. FR3 is a lifecycle boundary documented in the stage maps and
[delivery policy](docs/workflow.md#delivery-and-proof).
