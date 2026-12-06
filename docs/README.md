# Skills SDK documentation

Start with the [quick start](../README.md#quick-start) to run a local check,
or the [agent entrypoint](agent-entrypoint.md) to interpret the result and
recover from a blocker.

## Use the SDK

| Task | Guide |
| --- | --- |
| Check a package or build a receipt from the shell | [CLI reference](cli.md) |
| Integrate a service or validate a receipt from Python | [Python API](api.md) and [compatibility](compatibility.md) |
| Prepare a candidate for a managed release | [Workflow](workflow.md), [acceptance gates](product-acceptance.md), and [migration status](migration-map.md) |
| Write or assess evaluation cases | [Scenario quality](scenario-quality.md) |
| Maintain or compare an existing runtime copy | [Runtime copy integration](runtime-copy-integration.md) |
| Set up a worker for Tessl | [Tessl worker setup](tessl-worker-setup.md) |
| Run an optional local Apple Foundation Models advisory | [Apple FM advisory](fm-advisory.md) |

## Follow a workflow delivery slice

The [stage checklist](projects/sdk-workflow/tasks.md#ordered-checklist)
records delivery status. The [root algorithm](../ALGORITHM.md) shows the
handoffs between slices and indexes the
[nine pipeline algorithms and state maps](../ALGORITHM.md#nine-pipeline-responsibilities).

| Delivery slice | Algorithm | State maps |
| --- | --- | --- |
| S1 | [Algorithm](projects/sdk-workflow/stages/s1/ALGORITHM.md) | [Candidate intake and identity](projects/sdk-workflow/stages/s1/s1-candidate-intake-state-map.md) |
| S2 | [Algorithm](projects/sdk-workflow/stages/s2/ALGORITHM.md) | [Package validation and quality](projects/sdk-workflow/stages/s2/s2-package-quality-state-map.md) |
| S3 | [Algorithm](projects/sdk-workflow/stages/s3/ALGORITHM.md) | [Pre-execution admission](projects/sdk-workflow/stages/s3/s3-pre-execution-admission-state-map.md) |
| S4 | [Algorithm](projects/sdk-workflow/stages/s4/ALGORITHM.md) | [Matched evaluation](projects/sdk-workflow/stages/s4/matched-evaluation-state-map.md) |
| S5 | [Algorithm](projects/sdk-workflow/stages/s5/ALGORITHM.md) | [Publication](projects/sdk-workflow/stages/s5/s5-publication-state-map.md) and [installation](projects/sdk-workflow/stages/s5/s5-installation-state-map.md) |
| S6 | [Algorithm](projects/sdk-workflow/stages/s6/ALGORITHM.md) | [Regression reruns](projects/sdk-workflow/stages/s6/s6-regression-state-map.md) and [consumer cutover and retirement](projects/sdk-workflow/stages/s6/s6-consumer-cutover-state-map.md) |

## Contribute and maintain

- [Contributor steps](../CONTRIBUTING.md) and [repository checks](standards.md)
  cover changes and validation.
- [Architecture](../ARCHITECTURE.md), [glossary](../GLOSSARY.md), and
  [security policy](../SECURITY.md) describe the code and its boundaries.
- [CircleCI Cloud publisher](circleci-publisher.md) covers draft submission and runner setup.
- [Documentation agent guidance](AGENTS.md) covers edits within this directory.

## Project records

- [SDK workflow delivery ledger](projects/sdk-workflow/tasks.md#accepted-delivery-ledger)
- [Agentic review pilot](projects/agentic-review-pilot.md), with the
  [baseline](projects/agentic-review-p0-baseline.md),
  [results](projects/agentic-review-p1-results.md), and
  [findings ledger](projects/agentic-review-p4-ledger.json)
- [Workflow remediation and historical evidence](workflow-remediation.md)
