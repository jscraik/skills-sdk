# Stage 04 algorithm · Evaluation preparation

The caller prepares cases and calibration for the exact candidate and comparison lane.
This responsibility is tracked in the [S4 delivery slice](../../stages/s4/ALGORITHM.md).

## Functional requirements

| ID | Required behaviour |
| --- | --- |
| FR1 | Bind scenario, rubric, scorer and calibration inputs to the plan. Hold missing or mismatched evidence. |

## Non-functional requirements

| ID | Evidence constraint |
| --- | --- |
| NFR1 | Keep the ten active matched scenarios distinct from probes and repeated calibration trials. |

## Input–process–output

| Input | Process | Output |
| --- | --- | --- |
| Scenario, case assertions, rubric, scorer identity and calibration observations | Validate the plan and required calibration bundle for each variant | Bound local evaluation inputs or a blocker |

## Algorithm

```text
Validate scenario and case coverage. Bind rubric, scorer and settings.
Check the applicable calibration evidence for each variant.
If required evidence is missing or mismatched, hold the attempt.
Return the bound evaluation inputs for the selected lane.
```

## Step review

The preparer checks finite supplied data and holds missing or mismatched evidence. Collecting live calibration observations belongs to the provider route. Its execution proof remains open.

## Worked case and coverage

A calibration bundle for another candidate cannot qualify the current plan. [Fixture evidence](../../../../../tests/test_matched_plugin_calibration.py#L170)

Authentic held-out calibration from a supported provider still needs proof.

## Entry point and handoff

Use [matched lane admission](../../../../../src/skills_sdk/evaluation/matched_admission.py) to check the complete batch and calibration before dispatch.

Pass the bound inputs to [local lane admission](../stage-05/ALGORITHM.md) when coverage and calibration agree.

## State map and build direction

Use the [stage state map](STATE-MAP.md) for the attempt outcomes and recovery paths.

SDK evaluation maintainers own the next build step. Bind held-out calibration from a supported driver to the exact variant, scorer and declared lane settings.

**Completion evidence.** Reject stale or mismatched calibration before dispatch and show a corrected complete bundle admits the required cases and trials.
