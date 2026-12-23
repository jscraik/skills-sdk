# S1 candidate intake state map

Use the [Stage 1 Python API](../../../../api.md#shared-stage-1-intake) to
prepare a verified handoff to an existing local quality check. It accepts
create, update and external checks for repository-backed standalone skills
and skill-only plugins. Plugin updates require a bound prior version and
unchanged child paths. Saved releases and recovery archives remain outside
this API's supported routes.

## Shared intake for local quality

This diagram shows one implemented, synchronous `stage_one_intake` attempt.
Arrows name events and guards. The final states correspond to the returned
result.

```mermaid
stateDiagram-v2
    direction TB
    state "Request supplied" as Submitted
    state "Source selection bound" as Bound
    state "Admission evidence accepted" as Admitted
    state "Owner decision needed" as Held
    state "Attempt blocked" as Blocked
    state "Quality handoff ready" as Ready
    [*] --> Submitted: Submit prepared candidate
    Submitted --> Bound: Capture and compare [route and pins agree]
    Submitted --> Blocked: Reject [gates A–D fail]
    Bound --> Held: Hold [owner decision pending, no blocker]
    Bound --> Blocked: Reject [evidence or ownership fails]
    Bound --> Admitted: Accept [evidence and ownership agree]
    Admitted --> Blocked: Reject [quality inputs or confirmation fail]
    Admitted --> Ready: Bind inputs and reconfirm [both pass]
    Held --> [*]
    Blocked --> [*]
    Ready --> [*]
```

| State or result | Evidence and next action |
| --- | --- |
| Source selection bound | Match the captured `package_id`, `source_revision` and `content_sha256` to the request. Include the mode digest and ordered child pins for a plugin, and recapture the same-package baseline for any update. The caller establishes repository provenance. |
| Admission evidence accepted | The operator-provided verifier supplies one versioned view of identity, provenance, per-file rights and ownership. The SDK derives the downstream intake decisions from that view. |
| `needs_owner_decision` | Retain the pending subjects and evidence view. Once the trusted owner record reflects an approved decision, submit a fresh attempt with fresh capture and evidence. |
| `blocked` | Inspect the first stopped gate and any retained evidence references. Correct the responsible input or obtain current evidence and start a fresh attempt. |
| `ready` | Retain the confirmed evidence version and time. Pass the returned arguments to `check_local_quality` for a skill or `check_plugin_quality` for a plugin. For plugin updates, pass the v4 request and `baseline_root=handoff.baseline_root`. The quality service recaptures source and applies the [S2 checks](../s2/s2-package-quality-state-map.md). Release authority is assessed separately. |

## Caller deadline and cancellation

The [async caller](../../../../api.md#bound-the-callers-wait) implements the
[deadline and cancellation design](ALGORITHM.md#stage-1-deadline-and-cancellation).
It owns one monotonic deadline and passes the remaining budget to each
verifier request. The synchronous SDK call still waits for its dependencies.

<a id="planned-caller-deadline-and-cancellation"></a>

```mermaid
stateDiagram-v2
    direction TB
    state "Caller waiting" as Waiting
    state "Stage 1 result received" as Received
    state "Attempt timed out" as TimedOut
    state "Attempt cancelled" as Cancelled
    [*] --> Waiting: Start attempt [worker slot available]
    Waiting --> Received: Receive result [before timeout or cancellation]
    Waiting --> TimedOut: Stop waiting [deadline reached]
    Waiting --> Cancelled: Stop waiting [caller cancels]
    Received --> [*]
    TimedOut --> [*]
    Cancelled --> [*]
```

Timeout and cancellation withhold the handoff. The caller discards late
results, including `ready`. Any underlying work can continue, so a
worker-based caller keeps that slot occupied until the worker exits. If all
slots are occupied, an attempt returns `capacity_exceeded` before entering
the map. Native task cancellation propagates to the caller.

For standalone inspection, `intake` reports skill validation and a decision
based on caller-supplied checks. A normalized receipt can still have a
`block` or `needs_owner_decision` decision. Use `validate-plugin` for
structural inspection of a complete plugin. These entry points remain
available through the [CLI reference](../../../../cli.md#existing-local-routes).
See the [decision record](decision-record.md),
[intake algorithm](ALGORITHM.md),
[service implementation](../../../../../src/skills_sdk/intake/stage_one.py),
or [stage checklist](../../tasks.md#ordered-checklist).

See the [stage algorithm and build direction](ALGORITHM.md#state-map-and-build-direction)
for the next implementation step and its completion evidence.
