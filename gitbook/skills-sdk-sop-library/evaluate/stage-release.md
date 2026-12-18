# SOP-07: Stage and publish an authorised release

**Edition:** 0.1 · **Status:** Editorial/source-reviewed draft · **Prepared:** 22 October 2026 · **Revised:** 18 December 2026

**Form:** How-to

## At a glance <a href="#at-a-glance" id="at-a-glance"></a>

Each step and the result it should produce. The [procedure](#procedure) below has the full detail.

1. **Reconcile prerequisites.** A list of every gate with its status, where skill-level evidence is not counted as plugin clearance.
2. **Prepare the archive through a supported route.** An artefact with a recorded digest, or a named preparation blocker.
3. **Review final distribution contents.** Every file in the archive listed and compared with the expected contents.
4. **Separate the publication decision.** A recorded publication grant, or the outcome recorded as staged only.
5. **Publish only through a verified supported operation when authorised.** Destination evidence for the publish, or the outcome recorded as uncertain and needing reconciliation.
6. **Read back the destination and export.** A readback of the destination, with access and privacy recorded separately from staging and runtime.
7. **Close or hand off.** A closing record that names what was published and what was not verified.

## It's working if <a href="#its-working-if" id="its-working-if"></a>

Signs you can check without reading the procedure:

* The archive digest in the record matches the artefact that was published.
* A readback of the destination exists for every publish.
* Nothing in the closing record claims installation or runtime success.

## Purpose and scope

Prepare the exact complete-plugin artefact and, only with separate explicit authority and supported capability, publish it to the intended destination. Preparation alone grants no publication authority.

## Before you start

Have the selected candidate, applicable evidence, rights/artwork approval, destination/version/visibility, required security review and supported recovery plan. Jamie-owned managed packages use the applicable plugin-first/plugin-only policy, including one-skill releases; preserve documented provider and third-party exceptions.

## Procedure

1. **Reconcile prerequisites.** Identify required and inapplicable gates from the current governing contract. **Result:** a list of every gate with its status, where skill-level evidence is not counted as plugin clearance.
2. **Prepare the archive through a supported route.** Complete [SOP-03’s source-to-archive closure checks](../author/check-package.md#candidate-and-archive-closure-checks) for the advertised skills and targets, including contents, paths, modes, dependencies and source binding. Do not execute contents merely to inspect them. **Result:** an artefact with a recorded digest, or a named preparation blocker.
3. **Review final distribution contents.** Apply SOP-04 to all files, metadata, licences and personal-data exposure. Confirm required final security evidence binds to this exact artefact. Require a passing [plugin icon acceptance check](../author/check-package.md#plugin-icon-acceptance) for the final plugin package before release. Where the host controls branding, retain evidence of that boundary. Hold the affected release if required checks fail or remain unverified. **Result:** every file in the archive listed and compared with the expected contents.
4. **Separate the publication decision.** Verify that the publication grant covers the exact artefact, version, destination and intended visibility; reuse an existing valid grant within its scope. **Result:** a recorded publication grant, or the outcome recorded as staged only.
5. **Publish only through a verified supported operation when authorised.** [Consume the current release decision before the write](../reference/release-runtime-details.md#consume-the-release-decision-before-the-write), through the maintained route for this destination. Record the returned state without assuming success. **Result:** destination evidence for the publish, or the outcome recorded as uncertain and needing reconciliation.
6. **Read back the destination and export.** Verify exact version, effective access, artefact identity, applicable author/developer fields and service-added metadata; record comparison coverage and omissions. Compare stored icon references and asset identity with the accepted package. Record any transformation or limits on binary readback. **Result:** a readback of the destination, with access and privacy recorded separately from staging and runtime.
7. **Close or hand off.** Supply the checked artefact reference and unresolved gates. Installation belongs to SOP-08 and needs its own authority. **Result:** a closing record that names what was published and what was not verified.

Carry unresolved findings into the existing release decision with their affected claims. A missing mandatory result blocks the dependent action. A suggested optimisation alone does not create a release gate.

## Release preparation and branch records

For the selected staging, private-distribution or public-release branch, follow the [preparation and authority requirements](../reference/release-runtime-details.md#release-preparation-and-branch-records) before its dependent action.

## Check the final assembled artefact and describe readback coverage

Before claiming release readiness or readback, apply the [final-assembly and comparison rules](../reference/release-runtime-details.md#check-the-final-assembled-artefact-and-describe-readback-coverage), including delegated changes, recipient-facing evidence, comparison coverage and service transformations.

### Read back developer details and category

For an authorised distribution, verify the [developer, author and listing fields](../reference/release-runtime-details.md#read-back-developer-details-and-category) for the exact version and documented roles.

## Read back a CircleCI publisher draft

For an authorised SDK draft PR submission, use the [CircleCI readback and interrupted-publication route](../reference/release-runtime-details.md#read-back-a-circleci-publisher-draft) before retrying an uncertain result.

## Tessl Registry: final approved distribution handoff

When the governing workflow selects Tessl as its final destination, use the [approved distribution handoff](../reference/release-runtime-details.md#tessl-registry-final-approved-distribution-handoff); the route retains separate upload, availability, readback and installation evidence.

## Completion evidence

Record archive identity, required evidence, authorised publication scope, destination version and actual visibility/readback. If only staging was completed, say so.

## Recovery and stop points

If publication returns an uncertain result, inspect the destination before repeating the operation. Preserve the previous valid artefact. If effective privacy is wrong or sensitive metadata appears, stop further distribution and follow authorised containment; deleted or restricted content may remain in downloads or caches.

## Related guidance

[Principles and requirements](../reference/active-rules.md): R5/R20/R21/R23/R24/R42/R48/R50. [SOP-04](../author/review-risks.md); [SOP-08](verify-runtime.md).
