# Findings: what blocks and what does not

Read this before recording a finding. The source is the SOP-03 blocking and not-a-finding lists in the Skills SDK SOP library; if the two differ, SOP-03 wins.

## Blocks on sight

1. `validate-plugin` does not exit `0` on the candidate.
2. Required developer metadata is missing or does not match the recorded profile and category.
3. The icon is missing, unapproved, or its manifest reference does not resolve to a packaged file.
4. A path in the package or archive leaves the package root.
5. A check is recorded as passed without its command, exit code and candidate revision.
6. Evidence from another revision is counted for this candidate.

## Not a finding

A false finding teaches authors to ignore real ones. Do not report:

* A third-party plugin without SDK-style artwork. Preserve its upstream branding instead.
* A skill whose headings or body shape differ from another skill's. The SDK has no universal body template.
* Length alone. Report a concrete disclosure problem instead, under the [per-skill disclosure check](https://github.com/jscraik/skills-sdk/blob/main/gitbook/skills-sdk-sop-library/reference/validation-details.md#check-progressive-disclosure-for-each-skill).
* A portable-only manifest with no category. That format has no category field.
* A field the selected contract does not require.
* A host-provided tool that is not bundled.
* An advisory warning. Record it as advisory; it does not block.
