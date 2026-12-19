# What can I run?

The [route registry](https://github.com/jscraik/skills-sdk/blob/5b1f0ab09b55/src/skills_sdk/cli/routes.py) declares 34 routes. “Implemented” means a handler exists. It says nothing about the outcome of a particular run. A write can occur even on an implemented route. Check the note for `normalize-plugin`.

Use the [CLI reference](https://github.com/jscraik/skills-sdk/blob/5b1f0ab09b55/docs/cli.md) for required arguments and the [Python API](https://github.com/jscraik/skills-sdk/blob/5b1f0ab09b55/docs/api.md) for library contracts. The [registry test](https://github.com/jscraik/skills-sdk/blob/5b1f0ab09b55/tests/test_cli_route_capabilities.py) checks classification. This snapshot comes from source inspection.

| After skills-sdk                 | Classification | Limit                                                                                               |
| -------------------------------- | -------------- | --------------------------------------------------------------------------------------------------- |
| `advise-fm`                      | implemented    | Check inputs and result limits in the CLI reference.                                                |
| `build`                          | implemented    | Candidate receipt only. No publication.                                                             |
| `check-developer-metadata`       | implemented    | Check inputs and result limits in the CLI reference.                                                |
| `check-local`                    | implemented    | Check inputs and result limits in the CLI reference.                                                |
| `check-plugin-presentation`      | implemented    | Check inputs and result limits in the CLI reference.                                                |
| `check-plugin-quality`           | implemented    | Read-only. Local updates need a v4 request and `--baseline-root` pointing to the prior plugin tree. |
| `check-quality`                  | implemented    | Check inputs and result limits in the CLI reference.                                                |
| `compare-copy`                   | implemented    | Compare content. Verify runtime behaviour separately.                                               |
| `eval matched-assessment`        | implemented    | Supplied evidence or offline callbacks. No live provider proof.                                     |
| `eval matched-calibration`       | implemented    | Supplied evidence or offline callbacks. No live provider proof.                                     |
| `eval matched-cloud`             | implemented    | Supplied evidence or offline callbacks. No live provider proof.                                     |
| `eval matched-cloud-regression`  | implemented    | Supplied evidence or offline callbacks. No live provider proof.                                     |
| `eval matched-handoff`           | implemented    | Supplied evidence or offline callbacks. No live provider proof.                                     |
| `eval matched-local`             | implemented    | Supplied evidence or offline callbacks. No live provider proof.                                     |
| `eval matched-regression`        | implemented    | Supplied evidence or offline callbacks. No live provider proof.                                     |
| `eval observed-calibration`      | implemented    | Check inputs and result limits in the CLI reference.                                                |
| `eval scenario-coverage`         | implemented    | Check open gaps even on exit 0.                                                                     |
| `eval scenario-quality`          | implemented    | Checks `expected_outcome` in the definition. Does not run the case.                                 |
| `eval scorer-calibration`        | implemented    | Check inputs and result limits in the CLI reference.                                                |
| `eval scorer-quality`            | implemented    | Check inputs and result limits in the CLI reference.                                                |
| `eval selected-case`             | implemented    | Checks supplied output. Text needs a positive assertion and a non-blank answer.                     |
| `intake`                         | implemented    | Check inputs and result limits in the CLI reference.                                                |
| `inventory`                      | discovery only | Reserved. Exit 3. No lifecycle work.                                                                |
| `maintain-entrypoint`            | write gated    | Preview first. Applying can change an existing host file.                                           |
| `normalize-plugin`               | implemented    | Writes a new destination. Refuses an occupied path.                                                 |
| `package`                        | discovery only | Reserved. Exit 3. No lifecycle work.                                                                |
| `project`                        | discovery only | Reserved. Exit 3. No lifecycle work.                                                                |
| `review-content`                 | implemented    | Check inputs and result limits in the CLI reference.                                                |
| `tessl prepare`                  | discovery only | Reserved. Exit 3. No lifecycle work.                                                                |
| `tessl verify`                   | discovery only | Reserved. Exit 3. No lifecycle work.                                                                |
| `validate`                       | implemented    | Structure only. No skill execution.                                                                 |
| `validate-plugin`                | implemented    | Structure only. No skill execution.                                                                 |
| `verify pr-sweep-dirty-closeout` | implemented    | Review the evidence. Merge authority stays separate.                                                |
| `verify recurring-findings`      | implemented    | Review the evidence. Merge authority stays separate.                                                |

For `eval selected-case`, `expected_outcome` defaults to `text`. If a case only lists what the answer must exclude, it won’t load under that default. Use `diagnostic` to check exclusions alone or `silence` to require exactly zero characters. Neither control proves that files stayed unchanged.
