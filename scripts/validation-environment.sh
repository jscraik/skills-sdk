#!/usr/bin/env bash
# Source only from the project root. Ordinary CI retains its existing locations.
unset UV_PROJECT_ENVIRONMENT
sdk_python_env=.venv
sdk_audit_cache=.tmp/pip-audit
sdk_results=test-results
if [[ -n "${SKILLS_SDK_VALIDATION_DIR:-}" ]]; then
  workspace=$(cd "$SKILLS_SDK_VALIDATION_DIR" && pwd -P) || exit 2
  source_root=$(pwd -P)
  if [[ "$workspace/" == "$source_root/"* || "$workspace" == / || ! -O "$workspace" ]]; then
    echo "Use a private, newly created validation directory outside the checkout." >&2
    exit 2
  fi
  for lane in venv audit results mypy ruff pytest; do
    [[ ! -L "$workspace/$lane" ]] || { echo "Validation output must not be a symlink." >&2; exit 2; }
  done
  sdk_python_env="$workspace/venv"
  sdk_audit_cache="$workspace/audit"
  sdk_results="$workspace/results"
  export UV_PROJECT_ENVIRONMENT="$sdk_python_env"
  export MYPY_CACHE_DIR="$workspace/mypy" RUFF_CACHE_DIR="$workspace/ruff"
  export PYTHONDONTWRITEBYTECODE=1
  export PYTEST_ADDOPTS="-o 'cache_dir=$workspace/pytest'"
fi
