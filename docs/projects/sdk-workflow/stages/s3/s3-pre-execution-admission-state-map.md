# S3 pre-execution admission state map

This map shows the selected-case safety check and the additional managed
checks for a captured candidate. The local gate checks package safety
evidence before adapter access. Managed admission also verifies independent
review, scanner coverage and changes in permissions.

```mermaid
stateDiagram-v2
    direction TB
    state "Case and evidence supplied" as Supplied
    state "Attempt blocked" as Blocked
    state "Local safety gate passed" as Local
    state "Managed identity and quality checks" as Quality
    state "Managed safety and security checks" as Managed
    state "Renewed approval required" as Renewal
    state "Evaluation evidence held" as Held
    state "Joined admission passed" as Admitted
    [*] --> Supplied: Submit selected case [implemented]
    Supplied --> Blocked: Reject [implemented, request or safety evidence fails]
    Supplied --> Local: Admit locally [local-only route, safety evidence agrees]
    Local --> [*]: Hand off to selected-case checks [local-only route]
    Supplied --> Quality: Start managed admission [managed route]
    Quality --> Blocked: Hold [identity, quality or review evidence fails]
    Quality --> Managed: Continue [identity and quality evidence agree]
    Managed --> Renewal: Hold [expanded permissions lack approval]
    Managed --> Held: Hold [other required proof fails]
    Managed --> Admitted: Admit [required proof agrees]
    Blocked --> [*]
    Renewal --> [*]
    Held --> [*]
    Admitted --> [*]
```

| Outcome | Evidence and next action |
| --- | --- |
| Attempt blocked | Retain the typed blocker and available evidence references. Missing, stale, future-dated, contradictory or wrong-candidate safety evidence blocks before adapter access. Fix the request or renew the evidence for the intended candidate, then start a fresh attempt. |
| Local safety gate passed | The selected case and request agree. The built package, supplied safety review, completed static screening and applicable checklist outcomes are bound together. The execution route recaptures the source and checks it against the screening evidence. A local pass clears this gate for the selected case. Subsequent adapter and assertion checks still apply. |
| Managed identity and quality checks | Bind the candidate, run local quality checks and verify the required independent quality review before starting managed safety checks. |
| Managed safety and security checks | Verify safety evidence and exactly one current scan per captured child. A missing, repeated or unrelated result stops the attempt before final review. Require independent security review and applicable permission approval. After review and safety screening, compare the current source with the inspection inventory. If an empty `tests/` directory appears during review, stage 03 returns `mechanical_checks_blocked` even though all file digests match. Run inspection again to see the row 8 finding. Recheck freshness before handoff. |
| Renewed approval required | Managed admission compares applicable permissions against the update baseline. Expanded permissions require fresh authority for the changed candidate. Retain the baseline and decision, then submit a new attempt with the applicable approval. |
| Evaluation evidence held or joined admission passed | Managed admission holds evaluation preparation when independent scanner or reviewer proof is missing, unverifiable or contradictory. A passing decision allows evaluation preparation for the current candidate. Scenario and scorer evidence have their own checks. |

For example, a current-looking review bound to a different package digest
blocks the attempt. Confirm the intended capture, obtain the review for that
package and rebuild the request binding before retrying. If source changed,
refresh the affected screening, review and evaluation evidence. Static
screening checks local indicators. Verification of an independent reviewer
or scanner is a separate requirement.

Scenario coverage and scorer assessment have their own checks. A declared
scorer probe, a supplied calibration artifact and an observed calibration
run carry different evidence. Semantic assertion evidence in selected-case
execution binds the provider output after it is available. See the
[CLI evidence routes](../../../../cli.md#supplied-content-review-evidence),
[security policy and evidence](../../../../workflow.md#applicable-security-evidence-and-final-scan),
and [local gate implementation](../../../../../src/skills_sdk/validation/security_screening.py).
The [S4 state map](../s4/matched-evaluation-state-map.md) covers the separate
matched run and cloud handoff. Return to the
[S3 checklist](../../tasks.md#ordered-checklist).

See the [stage algorithm and build direction](ALGORITHM.md#state-map-and-build-direction)
for the next implementation step and its completion evidence.
