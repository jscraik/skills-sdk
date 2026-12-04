# Skills SDK source

This directory contains the Python package behind the Skills SDK CLI and
public API. Use the [project quick start](../../README.md#quick-start) to run a
local check, or use the table to find the code that owns a change.

| To change | Start in |
| --- | --- |
| A command, its arguments, output or exit status | [CLI](cli/) |
| Candidate identities, receipts, portable paths or schema validation | [Models](models/), [core](core/) and [schema resources](schemas/) |
| Package intake or standalone-to-plugin preparation | [Intake](intake/) |
| Source capture, package structure or typed findings | [Validation](validation/) |
| Package manifests, build receipts or archives | [Packaging](packaging/) |
| Scenarios, admission checks or matched evaluation | [Evaluation](evaluation/) and [provider integration](providers/) |
| Registry preparation, runtime-lock planning or existing host entrypoints | [Distribution](distribution/), [lifecycle](lifecycle/) and [host](host/) |

Follow the [architecture and dependency rules](../../ARCHITECTURE.md#dependency-direction-and-boundaries)
when a change crosses packages. Use the [CLI reference](../../docs/cli.md)
and [Python API reference](../../docs/api.md) for public behaviour.

## Check a change

From the repository root, use the [contributor setup](../../CONTRIBUTING.md)
and run the focused tests for the affected entrypoint in [tests](../../tests/).
Run `bash scripts/validate-codestyle.sh` and `git diff --check` before committing.
The [repository standards](../../docs/standards.md#required-checks) list the
remaining checks for your scope.
