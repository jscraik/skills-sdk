#!/usr/bin/env bash
# Use checkout pins for tools whose version text includes host-specific build details.
set -euo pipefail
export MISE_CEILING_PATHS="$PWD/.."
export MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml"
unset UV_PROJECT_ENVIRONMENT
case "${1:-}" in
  git) git --version | grep -E '^git version [2-9][.][0-9]+[.][0-9]+' ;;
  uv) mise exec -- uv --version | awk '{print $1, $2}' ;;
  prek) mise exec -- prek --version | awk '{print $1, $2}' ;;
  ty) mise exec -- uv tool run ty@1.4.0 --version | awk '{print $1, $2}' ;;
  pip-audit) mise exec -- uv tool run pip-audit@2.10.1 --version ;;
  types) mise exec -- uv tool run ty@1.4.0 check --python .venv ;;
  audit) mise exec -- uv tool run pip-audit@2.10.1 --cache-dir .tmp/pip-audit --path .venv/lib/python3.12/site-packages ;;
  *) echo "Unknown foundation tool or check" >&2; exit 2 ;;
esac
