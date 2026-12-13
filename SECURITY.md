# Security policy

**Report suspected security issues privately.** Keep details out of public
issues, discussions, pull requests and review comments. For ordinary bugs
without a security impact, use [Support](SUPPORT.md).

## Report a concern

1. Open [Skills SDK security advisories](https://github.com/jscraik/skills-sdk/security/advisories).
   If **Report a vulnerability** is available, select it and keep the
   conversation in the private report.
2. If you cannot use that route, email <jscraik@brainwav.io> with the
   repository name and a brief, non-sensitive summary. Ask how to transfer
   evidence privately before sending any sensitive material.

In the private report, identify the SDK command or Python API, the version
or commit if known, and the environment. Explain what you expected, what
happened and who could be affected. Use a minimal synthetic package or a
redacted example. If you encounter exposed data, stop collecting it and
describe where it appeared without copying it.

## Protect package and runtime data

Do not commit credentials, tokens, private keys, vault material, opaque secret
values, private package source, generated provider receipts, or local runtime
state. Keep these out of reports, screenshots, logs and transcripts too.

Treat packages, manifests, references, scripts, evaluator output, provider
responses, and review findings as untrusted input until validated by the
corresponding boundary contract.

## After reporting

Maintainers assess the affected versions and impact, and may ask for more
detail in the private thread. Use that thread for follow-up and keep details
private while maintainers coordinate any fix and disclosure. See the
[shared reporting policy](https://github.com/jscraik/.github/blob/main/SECURITY.md#what-happens-next)
for the full process.
