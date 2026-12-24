# S2 package quality state map

This map follows one whole-plugin quality attempt on a local candidate.
After [S1 intake](../s1/s1-candidate-intake-state-map.md), use
`validate-plugin` for structural inspection or
[`check-plugin-quality`](../../../../cli.md#whole-plugin-quality-composition) for the
composed checks below. Skill-only plugins support create, update and
external checks with supplied content review. For a plugin update, use
the v4 request and pass the prior plugin root for baseline revalidation.
Keep the child paths in the same order. For standalone skills, including
updates with a baseline, use
[`check-quality`](../../../../cli.md#explicit-local-quality-workflow).
The [Stage 2 algorithm](ALGORITHM.md) gives the decision order for both routes
and a worked example of a blocker and retry.

Arrows name an event and its guard. **Planned** marks the additional
managed release preparation that follows local quality. A blocker ends the
current attempt. The caller corrects the source or evidence and starts a
fresh attempt.

```mermaid
stateDiagram-v2
    direction TB
    state "Quality inputs submitted" as Submitted
    state "Plugin capture bound" as Captured
    state "Child checks passed" as Children
    state "Presentation passed" as Presentation
    state "Attempt blocked" as Blocked
    state "Local checks passed" as Passed
    state "Release preparation assembled" as Prepared
    [*] --> Submitted: Submit quality inputs [implemented]
    Submitted --> Blocked: Stop [implemented, input or root fails]
    Submitted --> Captured: Bind fresh capture [implemented, request and any update baseline match]
    Captured --> Blocked: Stop [implemented, assessment or child fails]
    Captured --> Children: Record checks [implemented, every child passes]
    Children --> Blocked: Stop [implemented, presentation fails or is missing]
    Children --> Presentation: Bind presentation [implemented, checks pass and bind]
    Presentation --> Blocked: Stop [implemented, recapture fails or differs]
    Presentation --> Passed: Record pass [implemented, recapture matches]
    Passed --> Prepared: Join release evidence [planned, remaining gates pass]
    Passed --> [*]: Return local result [implemented]
    Blocked --> [*]
    Prepared --> [*]
```

Each child proceeds through intake, selected-policy validation, scenario
coverage, scorer quality and held-out scorer artifact assessment, then
content review. The first blocked child stops the composition before
presentation.

| Where the attempt stops | What to inspect and correct before retrying |
| --- | --- |
| Request or root | Check the request shape, selected root, version and description, candidate identity, mode manifest digest and child coverage. Inspect root findings for unsafe paths or unsupported content. Correct the responsible input and rebuild the request from a fresh capture if the source changed. |
| Assessment or child | Open the retained child result and its first blocked stage. Fix the failed intake or applicable policy, supply the required files, resolve coverage gaps, or correct stale or incomplete review evidence. Required reference checks can verify existence and text syntax. Review description claims, reference relevance and factual accuracy separately. |
| Presentation | Inspect the presentation findings for missing images or approval, invalid formats, or stale evidence. Supply a valid image and approval for its current bytes and modes. Keep the separate rights and visual review evidence for the managed release gates. |
| Final capture | Compare the initial and final captures. Source drift blocks success even after the child and presentation checks pass. Restore the intended source or select the corrected candidate and refresh the evidence that it affects. |

For example, a missing presentation request can stop the run after the
children pass. Retain `plugin_quality_presentation_missing` and its child
results, supply a presentation request for the same candidate, and rerun
`check-plugin-quality`. If an icon edit changes the captured candidate,
recapture the plugin and renew affected approvals and assessments before
rerunning. The service reads the source throughout and returns
`local_checks_passed` only when the composed checks pass and the final
capture matches. `release_ready` remains false.

Managed admission requires independent quality review before S3.
The planned release preparation also requires rights, visual approval,
semantic and reference accuracy evidence. Archive coverage is a separate
release gate. Use the
[managed release gates](../../../../product-acceptance.md#managed-release-gates) for
those requirements. The [composition API](../../../../api.md#whole-plugin-quality-composition),
[content-review CLI](../../../../cli.md#supplied-content-review-evidence), and
[presentation CLI](../../../../cli.md#plugin-presentation-assessment) describe the
checks available now. See the [composition service](../../../../../src/skills_sdk/evaluation/plugin_quality.py)
and [recovery tests](../../../../../tests/test_plugin_quality.py), or return to the
[S2 checklist](../../tasks.md#ordered-checklist).

See the [stage algorithm and build direction](ALGORITHM.md#state-map-and-build-direction)
for the next implementation step and its completion evidence.
