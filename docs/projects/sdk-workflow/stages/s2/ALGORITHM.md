# Stage 2 algorithm · Package validation and quality

**Implemented scope.** A caller can inspect a standalone skill or plugin
structure, or run a local quality attempt with bound inputs. This design
follows the supplied-evidence quality routes. Start from a supported
[Stage 1 handoff](../s1/ALGORITHM.md#evidence-and-handoff) or supply the
matching quality request to the existing entrypoint. The
[S2 state map](s2-package-quality-state-map.md) shows the whole-plugin
outcomes. **Planned** marks the managed release steps beyond local quality.

## Functional requirements

| ID | Trigger | Required observable behaviour |
| --- | --- | --- |
| FR1 | The caller requests structural validation. | Inspect the source under the selected policy and return a validation result with findings and resolved identity where available. |
| FR2 | The caller requests local quality. | Validate the request and compare each relevant capture with its expected binding. For any update, check the supplied baseline. For a whole plugin, check the root candidate, mode digest and ordered child pins. |
| FR3 | A quality check fails or receives mismatched evidence. | Stop at the first blocker and retain the evidence the route safely collected. Run the remaining checks only after the earlier checks pass on that attempt. |
| FR4 | A supported plugin's child checks pass. | Require presentation evidence bound to the same candidate and mode digest. Missing presentation yields `plugin_quality_presentation_missing`. |
| FR5 | All applicable quality checks pass. | Recapture the source and block drift. Return `local_checks_passed` only when the required captures still agree. |
| FR6 | The caller corrects a blocker. | Start a fresh attempt. If source bytes or modes changed, capture again and renew affected bindings and evidence first. |

## Non-functional requirements

| ID | Constraint | Verification |
| --- | --- | --- |
| NFR1 | The supplied-evidence checks read the candidate source without writing into it. | Compare paths, bytes and modes before and after blocked and passing runs in the [plugin preservation test](../../../../../tests/test_plugin_quality.py#L194). |
| NFR2 | Local results keep quality, evaluation and release decisions separate. | Check the standalone `evaluation_executed` and `promotion_authorized` fields and the plugin `evaluation_executed` and `release_ready` fields in the worked-case tests. |

## Inputs, processing and outputs

| Route | Inputs and processing | Output |
| --- | --- | --- |
| [Structural validation](../../../../cli.md#command-reference) | Package directory and source revision, with applicable policy. Use `validate` for a standalone skill and `validate-plugin` for a complete plugin. Inspect the captured entrypoint or manifest, resources and applicable child packages. | Structural pass or findings, with captured identity where resolved. |
| [Standalone quality](../../../../cli.md#explicit-local-quality-workflow) | Standalone request with candidate, intent, intake context, selected policy, coverage inputs and content assessment. Supply a bound baseline for updates. | Local quality result with ordered stage receipts and a final capture on the passing route. |
| [Whole-plugin quality](../../../../cli.md#whole-plugin-quality-composition) | Supported skill-only plugin for create, update or external-check intent, with root and child pins, keyed child assessments and a presentation request. Updates require the v4 request and prior plugin root. | Plugin quality result with root capture, completed child results, presentation evidence and final capture as far as the attempt progressed. |

## Algorithm

```text
V   For structural validation, capture and inspect under the selected policy.
    Return the structural result.

Q1  Parse the quality request and select the standalone or plugin route.
    For an update, validate and bind the supplied baseline.
    For a plugin, capture the root and compare candidate, mode digest and
    ordered child pins. Check that the supplied assessments match the request.
    Return a blocker if the route or its inputs do not agree.

Q2  For a standalone request, check the skill.
    For a plugin, check each declared child in order with its assessment.
    For each skill, record intake, policy validation, scenario coverage,
    scorer quality, scorer calibration and content review in that order.
    Stop at the first blocked stage or mismatched candidate.
    Recapture passing skills and the standalone update baseline, if present.
    Stop if a required capture fails or differs from its expected binding.
    For a standalone request, return local_checks_passed with its receipts.

Q3  For a plugin, check presentation after every child passes.
    If the request is missing, return plugin_quality_presentation_missing.
    If presentation fails or its candidate or mode digest differs, block.

Q4  For a plugin, recapture under the original capture policy.
    If the final capture differs from the initial capture, block.
    Return local_checks_passed with the retained evidence.

R   The caller retains the blocked result and corrects the failing input.
    If source changed, capture it again and refresh affected evidence.
    Submit a fresh attempt from Q1.
```

Each attempt walks a finite list of checks and, for a plugin, a finite
list of declared children. Unavailable inputs or failed captures return
findings or blockers. The supplied-evidence path makes no live reviewer
call. This trace establishes no S2 wall-clock bound for a stalled local
dependency. The S1 caller deadline belongs to S1.

## Worked blocker and retry

The fixture supplies one skill-only plugin with a valid icon, matching
root and child pins, and the child's content assessment. The first call
omits the presentation request. The correction supplies that request
for the same candidate and mode digest. The second call reruns the checks
from the root capture without editing the plugin. [Plugin retry test](../../../../../tests/test_plugin_quality.py#L103)

| Case | Expected outcome | Observed fixture result |
| --- | --- | --- |
| Missing presentation · FR2, FR3, FR4 | After the child passes, stop before final recapture and keep the child result. | `plugin_quality_presentation_missing` with a child result of `local_checks_passed`. |
| Corrected request · FR5, FR6, NFR1, NFR2 | Check the same candidate again, validate presentation and compare the final capture. | `local_checks_passed`, equal initial and final captures, and `release_ready`, `evaluation_executed` and `mutation_performed` all false. The preservation test checks both runs leave the source unchanged. |
| Source changes at final capture · FR3, FR5 | Withhold local success even after child and presentation checks pass. | `plugin_quality_source_changed`. Restoring the fixture and rerunning recovers. [Capture drift test](../../../../../tests/test_plugin_quality.py#L215) |
| Standalone quality · FR1, FR2, FR3, FR5, NFR2 | Validate capture and run checks in order, including the baseline for an update. | `local_checks_passed` for create, update and external-check fixtures, with matching final candidate and no promotion authority. [Standalone order test](../../../../../tests/test_quality_workflow.py#L190) |

<a id="planned-managed-handoff"></a>

## Managed handoff

- **Implemented:** Managed admission checks the repository plugin against
  its mechanical report and local quality result. The trusted verifier
  authenticates the required quality reviews before [S3 admission](../s3/s3-pre-execution-admission-state-map.md).
  Missing approvals stop the handoff. Updates also require the prior root.
- **Planned:** Assemble the remaining release evidence for the exact
  candidate. Archive coverage remains a separate [release gate](../../../../product-acceptance.md#managed-release-gates).

The [standalone service](../../../../../src/skills_sdk/evaluation/quality_workflow.py)
and [whole-plugin service](../../../../../src/skills_sdk/evaluation/plugin_quality.py)
own the local results. The [S2 checklist](../../tasks.md#ordered-checklist)
tracks completion of the wider stage.

## State map and build direction

Use the [stage state map](s2-package-quality-state-map.md) for the attempt outcomes and recovery paths.

SDK validation maintainers own the remaining release preparation work. Admission permits evaluation preparation only.

**Completion evidence.** Run a representative complete plugin with missing, matching and refreshed evidence. Retain its candidate identity, mode digest and child bindings.
