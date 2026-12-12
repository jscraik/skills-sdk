#!/usr/bin/env bash
# Read-only. Run from the SDK root with a trusted Codestyle installation.
set -euo pipefail

mode="${1:-audit}"
if [[ $# -gt 1 || ! "$mode" =~ ^(audit|check)$ ]]; then
  echo "usage: bash scripts/verify-community.sh [audit|check]" >&2
  exit 2
fi

root="$(git rev-parse --show-toplevel)"
cd "$root"
case "$(git remote get-url origin)" in
  https://github.com/jscraik/skills-sdk.git|https://github.com/jscraik/skills-sdk|git@github.com:jscraik/skills-sdk.git) ;;
  *) echo "Community verification requires the Skills SDK origin" >&2; exit 2 ;;
esac

shared="$(gh api repos/jscraik/.github/commits/main --jq .sha)"
conduct="$(gh api repos/jscraik/skills-sdk/community/profile --jq .files.code_of_conduct_file.html_url)"
if [[ ! "$shared" =~ ^[0-9a-f]{40}$ || "$conduct" != https://github.com/jscraik/.github/blob/main/CODE_OF_CONDUCT.md ]]; then
  echo "Cannot confirm the shared revision and inherited code of conduct" >&2
  exit 2
fi

# Observations do not grant review. Both attestations must come from the caller.
export GITHUB_REPOSITORY=jscraik/skills-sdk
export CODESTYLE_GITHUB_ROOT="$root"
export CODESTYLE_GITHUB_DEFAULTS_SHA="$shared"
export CODESTYLE_SHARED_CODE_OF_CONDUCT="https://github.com/jscraik/.github/blob/$shared/CODE_OF_CONDUCT.md"
unset CODESTYLE_SHARED_SECURITY CODESTYLE_SHARED_CONTRIBUTING
echo "Shared defaults at $shared" >&2
exec python3 "${CODESTYLE_SKILL:?Set the trusted Codestyle 0.14.0 skill directory}/scripts/codestyle.py" \
  "$mode" --root "$root" --policy .codestyle-policy.json --require-community
