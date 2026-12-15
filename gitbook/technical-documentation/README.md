# Integrate Skills SDK

Choose the interface that fits your caller. Use the [command line](https://github.com/jscraik/skills-sdk/blob/main/docs/cli.md) for a shell or CI job. Use the [Python API](https://github.com/jscraik/skills-sdk/blob/main/docs/api.md) if your application needs to inspect individual findings.

## Decide what the result proves

| Question                                   | Evidence to inspect                                                        |
| ------------------------------------------ | -------------------------------------------------------------------------- |
| Did the package meet the structural rules? | A passing validation result for the intended package and source revision   |
| Did the new version improve behaviour?     | Comparable observations for the baseline and candidate, including failures |
| Was the intended version published?        | A readback from the approved destination with the expected visibility      |
| Does that version work on the target host? | The installed identity and an observed task result on that host            |

## Handle an unexpected result

Keep stdout, stderr and the exit code separate. A usage error and a blocked validation can both exit with code 2. Check whether a versioned result exists before reading its findings. If the identity differs from the package you supplied, stop and inspect the source.

For example, a successful scenario coverage check can still report gaps. Read `coverage_complete` and `open_gap_ids` before deciding whether the plan is complete.

See the [architecture](https://github.com/jscraik/skills-sdk/blob/main/ARCHITECTURE.md) for component ownership and [matched evaluation](https://github.com/jscraik/skills-sdk/blob/main/docs/cli.md#matched-evaluation) for the limits of supplied offline evidence.
