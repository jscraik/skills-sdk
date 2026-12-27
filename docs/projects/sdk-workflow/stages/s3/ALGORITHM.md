# Stage 3 algorithm · Pre-execution admission

The caller supplies a candidate and its safety evidence before invoking
evaluation capabilities. The [admission state map](s3-pre-execution-admission-state-map.md)
shows the local whole-plugin safety check and the managed gate for permission
changes and independent evidence.

## Functional requirements

| ID | Required behaviour |
| --- | --- |
| FR1 | Require complete, valid evidence for the selected candidate. Reverify the full validation envelope and compare fresh screening with the supplied result. |
| FR2 | Reject future-dated evidence and evidence older than the caller's permitted age. |
| FR3 | For managed admission, require applicable independent reviewer and scanner proof and renewed approval when an update expands permissions. Hold the handoff while required proof is unresolved. |

## Non-functional requirements

| ID | Constraint and verification |
| --- | --- |
| NFR1 | A failed admission must prevent adapter use. Exercise rejection with an adapter that records capability access. |

## Input–process–output

| Input | Process | Output |
| --- | --- | --- |
| Plugin root, policy, full validation and supplied safety evidence | Parse and reverify the envelope, including candidate and mode bindings. Repeat screening and compare its result. | Typed blocker or evidence eligible for the freshness check. |
| Checked time and maximum age in seconds | Default to current UTC and 3,600 seconds. Require an integer age limit from 1 through 86,400. Compare the observation time against the check time. | Typed blocker or local pass, returned as `None`. |
| Baseline permissions and independent evidence | Verify applicability, provenance and any expansion of authority through operator-supplied adapters. | Eligibility for evaluation preparation or a blocked decision. |

## Algorithm

```text
A  Require evidence and a valid age limit. Validate the clock and parse evidence.
B  Reverify validation against live source, screen the capture, then reverify source.
   Return any blocker. Block if fresh screening differs from the supplied result.
C  Block if observed_at > checked_at or checked_at - observed_at > max_age.
   Return a local pass to the caller if all checks pass.
D  Managed admission:
   Run the pinned static scanner on each captured child. Require one result
   per child before asking the verifier for its final decision.
   Compare permissions with the applicable baseline. Hold an expansion for approval.
   Hold missing, mismatched or unresolved required independent evidence.
   After the final verifier callback, recheck the baseline and safety.
   Compare the live source with the inventory from the single checklist pass.
   Include the root identity, file hashes, empty directories and permissions.
   Recheck scanner and safety freshness before permitting evaluation preparation.
```

The [local assessment service](../../../../../src/skills_sdk/validation/security_screening.py)
owns A–C. The [managed admission service](../../../../api.md#managed-plugin-admission)
implements D under the [security policy](../../../../workflow.md#applicable-security-evidence-and-final-scan).

## Step review

| Step | Progress and unavailable inputs | Silence |
| --- | --- | --- |
| A | One parse and input check. Missing or invalid input returns a typed blocker. | The local ingress check calls no external service. |
| B | A finite sequence of captures and comparisons. Failed verification or source drift blocks. | A wall-clock bound for stalled filesystem access is unverified. |
| C | One clock comparison after ingress. Invalid time blocks at A. | No external dependency in the comparison. |
| D | Missing authority or proof holds the handoff. | Expired verification blocks with `evidence_unavailable` during quality review or `security_evidence_unavailable` during security review. Operators must enforce the supplied callback timeout in their adapters. |

## Worked cases and coverage

| Case and requirements | Expected outcome | Evidence |
| --- | --- | --- |
| Complete matching evidence · FR1 | Local pass. | [Fixture](../../../../../tests/test_plugin_pre_execution_safety.py#L141) |
| Source or mode changes · FR1 | `plugin_security_source_changed`. Restoring the original source lets the bound request pass. | [Fixture](../../../../../tests/test_plugin_pre_execution_safety.py#L164) |
| Future or expired observation · FR2 | Return the corresponding freshness blocker. | [Fixture](../../../../../tests/test_plugin_pre_execution_safety.py#L200) |
| Evidence for edited source · FR1, NFR1 | Reject the old evidence before execution. Accept freshly rebuilt evidence for the edited tree. | Pending [issue #158](https://github.com/jscraik/skills-sdk/issues/158). |
| Update expands permissions · FR3 | Hold until approval covers the expanded permissions on the exact candidate. | [Managed admission fixture](../../../../../tests/test_managed_admission.py) |

See the [current resume point](../../tasks.md#proof-lanes-and-resume-point) for
the remaining managed admission work.

## State map and build direction

Use the [stage state map](s3-pre-execution-admission-state-map.md) for the attempt outcomes and recovery paths.

SDK admission maintainers own the remaining bounded validator-to-safety proof in [issue #158](https://github.com/jscraik/skills-sdk/issues/158).

**Completion evidence.** Show that fresh evidence passes, a valid source edit rejects the old evidence and rebuilding for the edited source recovers. A separate managed case must hold when expanded permissions lack renewed approval.
