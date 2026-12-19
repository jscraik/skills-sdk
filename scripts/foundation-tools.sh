#!/usr/bin/env bash
# Use checkout pins for tools whose version text includes host-specific build details.
set -euo pipefail
export MISE_CEILING_PATHS="$PWD/.."
export MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml"
source scripts/validation-environment.sh
case "${1:-}" in
  sync) mise exec -- uv sync --locked --extra images ;;
  python|ruff|pytest)
    tool="$1"
    shift
    tool_dir="$(CDPATH= cd "$sdk_python_env/bin" && pwd -P)"
    PATH="$tool_dir:$PATH" "$tool_dir/$tool" "$@"
    ;;
  git) git --version | grep -E '^git version [2-9][.][0-9]+[.][0-9]+' ;;
  uv) mise exec -- uv --version | awk '{print $1, $2}' ;;
  prek) mise exec -- prek --version | awk '{print $1, $2}' ;;
  ty) mise exec -- uv tool run ty@1.4.0 --version | awk '{print $1, $2}' ;;
  pip-audit) mise exec -- uv tool run pip-audit@2.10.1 --version ;;
  types) mise exec -- uv tool run ty@1.4.0 check --python "$sdk_python_env" ;;
  audit) mise exec -- uv tool run pip-audit@2.10.1 --cache-dir "$sdk_audit_cache" --path "$sdk_python_env/lib/python3.12/site-packages" ;;
  *) echo "Unknown foundation tool or check" >&2; exit 2 ;;
esac
