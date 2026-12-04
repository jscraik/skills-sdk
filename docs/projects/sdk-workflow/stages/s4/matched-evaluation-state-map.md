# S4 matched evaluation state map

Use this map to decide whether one local comparison can proceed to a cloud
comparison, and what to retain when either lane stops. It describes the
implemented matched-evaluation services and their receipts. The labels group
observed outcomes for one attempt. The SDK records each lane and handoff in
its own receipt.

The [stage checklist](../../tasks.md#ordered-checklist) tracks
S4 delivery. The [CLI reference](../../../../cli.md#matched-evaluation) gives the
supplied-offline commands, and the [API reference](../../../../api.md#matched-whole-plugin-evaluation)
covers plan fields, calibration and case binding. The cloud lane here is the
one entered through `execute_matched_cloud`. Its receipts can establish
observed callback evidence. Live model quality, spending authority and
promotion require separate proof.

## One matched evaluation attempt

An arrow names the event. Text in brackets gives the condition that permits
the transition. A corrected rerun starts a new attempt with its own evidence.

```mermaid
stateDiagram-v2
    direction TB
    state "Local inputs prepared" as LocalInputs
    state "Local result available" as LocalResult
    state "Local candidate selected" as LocalSelected
    state "Local comparison ends" as LocalStop
    state "Regression needs follow-up" as Regression
    state "Cloud handoff ready" as Handoff
    state "Cloud comparison complete" as CloudComplete
    state "Attempt blocked" as Blocked
    [*] --> LocalInputs
    LocalInputs --> LocalResult: Run local [completed]
    LocalInputs --> Blocked: Run local [blocked]
    LocalResult --> LocalSelected: Assess [candidate and no regression]
    LocalResult --> Regression: Assess [regression required]
    LocalResult --> LocalStop: Assess [other decision and no regression]
    LocalSelected --> Handoff: Prepare handoff [ready]
    LocalSelected --> Blocked: Prepare handoff [blocked]
    Handoff --> CloudComplete: Run cloud [completed]
    Handoff --> Blocked: Run cloud [blocked]
    CloudComplete --> Regression: Assess [regression required]
    CloudComplete --> [*]: Assess [no regression]
    LocalStop --> [*]
    Regression --> [*]
    Blocked --> [*]
```

A local comparison runs baseline and candidate against the controls declared
for its lane, including the same model within that lane. A completed local
receipt can remain the last evidence if the caller chooses to stop. To proceed,
prepare a cloud plan that uses the **exact local winner as its baseline** and a
different cloud candidate. The cloud lane then compares its own baseline and
candidate under its own declared controls.

## Transitions and evidence

| From | Event and condition | Result and evidence |
| --- | --- | --- |
| Local inputs prepared | Invoke `matched-local` with a bound plan, both variants' calibration bundles and a complete ten-case batch. Admission checks the batch and available callback budget. | A completed or blocked `matched-execution/v1`. A blocked receipt identifies the failed check and can retain an observed prefix of complete pairs. |
| Local result available | Read the recomputed summary on a `completed` local receipt. The decision must be `candidate` and `requires_regression` must be false. | The local candidate can be used as a cloud baseline. Retain the complete local receipt. |
| Local candidate selected | Invoke `matched-handoff`. The service checks the exact baseline, controlled case and scorer bindings, scenario and coverage evidence, rubric and selection policy. | A `matched-cloud-handoff/v1` with `ready`, the frozen cloud plan, and the complete local receipt and its digest. Ineligible or mismatched input yields `blocked` with `invalid_matched_handoff`. |
| Cloud handoff ready | Invoke `matched-cloud` with the handoff, both calibration bundles and the complete cloud batch. The service revalidates readiness before it accesses cloud adapter capabilities. | A `matched-cloud-execution/v1` retains the actual `completed` or `blocked` execution. It includes the handoff and digest when the handoff parses successfully. An invalid or unready handoff blocks with `invalid_matched_execution` and zero provider and judge calls. A handoff that fails to parse leaves both handoff fields `null`. |
| Regression needs follow-up | Assign each failed case and run the appropriate regression route. Preserve the experiment controls and verify the rerun fixture before and after execution. | Feedback is `closed` only for a complete rerun with no remaining regression and an unchanged, passing fixture capture. Otherwise feedback stays `open` if a rerun was observed, or is `blocked` when the request cannot enter the rerun. Open and closed cloud feedback retain the original cloud execution and local selection lineage. Save the original cloud receipt separately because a blocked cloud regression leaves `initial` and `handoff` null. |

See the source for [lane admission](../../../../../src/skills_sdk/evaluation/matched_admission.py),
[handoff rules and receipt binding](../../../../../src/skills_sdk/models/matched_handoff.py),
[handoff and rerun entrypoints](../../../../../src/skills_sdk/evaluation/matched_feedback.py)
and [regression closure](../../../../../src/skills_sdk/models/matched_feedback.py).

## Where drift blocks the attempt

- **Handoff drift.** A different baseline, changed controlled cases or
  scoring rules, or a handoff whose digest fails revalidation stops the
  guarded cloud route before it reads adapter capabilities. Rebind the handoff
  only after the local result and the intended cloud controls agree.
- **Source drift.** A fresh, complete plugin capture must agree with the
  retained source evidence, including file modes. The runtime guard reports
  `matched_plugin_source_changed` if the source or bound context changes.
- **Safety drift.** Admission requires current whole-plugin safety evidence.
  If it becomes stale after admission, the runtime guard reports
  `matched_plugin_safety_changed`. If a callback-boundary check detects drift, the SDK omits that pair from the completed observations.

Inspect the [source recapture](../../../../../src/skills_sdk/evaluation/matched_plugin_context.py),
[callback guards](../../../../../src/skills_sdk/evaluation/matched_runtime.py), and
[pair settlement](../../../../../src/skills_sdk/evaluation/matched_execution.py) for the
check order. If drift is detected mid-run, retain the blocker, invocation
counts and any completed pairs. Re-establish the affected evidence before
starting another attempt. Earlier callbacks can already have run.

## Read the local decision from a CLI receipt

Save the output of `matched-local --json` as `local-receipt.json`. In a
Python environment with the SDK installed, load the JSON as a
`MatchedExecutionReceipt`. The model derives `summary` and
`requires_regression` from the retained observations. The CLI JSON contains
the evidence used for those properties.

```python
from pathlib import Path

from skills_sdk.models import MatchedExecutionReceipt

receipt = MatchedExecutionReceipt.model_validate_json(Path("local-receipt.json").read_bytes())
summary = receipt.summary
if summary is not None:
    print(summary.decision)
    print(receipt.requires_regression)
```

For local handoff, look for `candidate` and `False` on the two output lines.
For a blocked execution, read the receipt's `blocker`.

## Terminal outcomes

Execution `status` and the summary `decision` answer different questions.
Only a `completed` lane has a recomputed summary. A completed lane can also
require regression when candidate checks fail or a paired candidate score
declines.

| Outcome | What it means |
| --- | --- |
| `blocked` | Admission or execution stopped. The receipt carries its blocker and any evidence retained before the stop. |
| `candidate` | The candidate met the selection policy for the lane. In the local lane this can qualify for handoff when regression is clear. In the cloud lane it is a comparison result. |
| `baseline` | The baseline met the directional selection policy. A local lane with this decision cannot qualify for handoff. |
| `unchanged` | The mean difference fell below the configured minimum after the per-case checks passed. The result supplies no local handoff. |
| `inconclusive` | The evidence missed a trial, confidence, stability or qualifying-case condition. The result supplies no local handoff. |

The [summary policy](../../../../../src/skills_sdk/models/matched_policy.py) defines the
decision rules, and the [execution receipt](../../../../../src/skills_sdk/models/matched_execution.py)
derives regression from retained observations. None of these outcomes grants
release or promotion authority.
