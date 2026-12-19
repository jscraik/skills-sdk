#!/usr/bin/env bash
set -euo pipefail

repo_root="$(git rev-parse --show-toplevel)"
cd "$repo_root"
export MISE_TRUSTED_CONFIG_PATHS="$repo_root/.mise.toml"
export MISE_CEILING_PATHS="$repo_root/.."

phase="${1:-all}"
if [[ $# -gt 1 || ! "$phase" =~ ^(all|quality|baseline|docs-tests|tests|build|installed|diff)$ ]]; then
  echo "usage: bash scripts/validate-repository.sh [all|quality|baseline|docs-tests|tests|build|installed|diff]" >&2
  exit 2
fi

# Full local runs must not inherit a test selector from the calling shell.
if [[ "$phase" == all || "$phase" == baseline || "$phase" == tests ]]; then
  unset PYTEST_ADDOPTS
fi
sdk_results=test-results
sdk_audit_cache=.tmp/pip-audit
sdk_python_env=.venv
if [[ "$phase" =~ ^(all|quality|baseline|docs-tests|tests)$ && -n "${SKILLS_SDK_VALIDATION_DIR:-}" ]]; then
  source scripts/validation-environment.sh
fi

# Run the labeled command, report elapsed seconds, and return its exit status.
run_timed() {
  local label="$1" started="$SECONDS" result=0
  shift
  echo "validation: start $label"
  "$@" || result=$?
  echo "validation: finish $label status=$result elapsed_seconds=$((SECONDS - started))"
  return "$result"
}

if [[ "$phase" == all || "$phase" == quality || "$phase" == baseline ]]; then
  if [[ -z "${SKILLS_SDK_VALIDATION_DIR:-}" ]]; then unset UV_PROJECT_ENVIRONMENT; fi
  run_timed locked-sync mise exec -- uv sync --locked --extra images
  run_timed interpreter mise exec -- uv run --frozen --extra images python -c '
import platform
import sys
actual = (platform.python_implementation(), platform.python_version())
if actual != ("CPython", "3.12.16"):
    sys.exit(f"Expected CPython 3.12.16, got {actual}")
print(*actual)'
fi
if [[ "$phase" == all || "$phase" == quality ]]; then
  run_timed revision git rev-parse --verify HEAD
  # The separately timed codestyle step runs the same script as sdk-codestyle.
  run_timed hooks mise exec -- prek run --all-files staged-whitespace skills-sdk-python
  run_timed schemas mise exec -- uv run --frozen python scripts/generate_schemas.py --check
  run_timed codestyle bash scripts/validate-codestyle.sh
  run_timed secrets-worktree mise exec -- gitleaks dir --config .gitleaks.toml \
    --no-banner --redact=100 --log-level error --exit-code 23 .
  if [[ "$(git rev-parse --is-shallow-repository)" != false ]]; then
    echo "validation: secrets-history requires complete history reachable from HEAD" >&2
    exit 1
  fi
  run_timed secrets-history mise exec -- gitleaks git --config .gitleaks.toml \
    --no-banner --redact=100 --log-level error --exit-code 23 --log-opts=HEAD .
  run_timed diagnostic-contract mise exec -- uv run --frozen pytest tests/test_package_validation_capture.py
fi
if [[ "$phase" == all || "$phase" == baseline ]]; then
  run_timed ty mise exec -- uv tool run ty@1.4.0 check --python "$sdk_python_env"
  if [[ "${SDK_CI_SCOPE:-}" == full && -n "${SDK_CI_COLLECTION_DIR:-}" ]]; then
    run_timed collection mise exec -- uv run --frozen --extra images python scripts/ci_test_shards.py collect \
      --output "$SDK_CI_COLLECTION_DIR"
  else
    run_timed collection mise exec -- uv run --frozen --extra images pytest --collect-only -q
  fi
  run_timed baseline-tests mise exec -- uv run --frozen --extra images pytest -q \
    tests/test_python_shape.py tests/test_ci_supply_chain.py
  run_timed dependency-audit mise exec -- uv tool run pip-audit@2.10.1 \
    --cache-dir "$sdk_audit_cache" --path "$sdk_python_env/lib/python3.12/site-packages"
  mkdir -p "$sdk_results"
  sdk_osv_parent="$(mktemp -d "$sdk_results/osv.XXXXXX")"
  run_timed osv-audit mise exec -- python -I -B scripts/osv_audit.py scan \
    "${SDK_CI_OSV_EVIDENCE:-$sdk_osv_parent/evidence}"
fi
if [[ "$phase" == docs-tests ]]; then
  run_timed docs-tests mise exec -- uv run --frozen pytest \
    tests/test_public_repository_boundary.py tests/test_skill_validation_architecture.py --durations=10 \
    --junitxml="$sdk_results/docs.xml" -o junit_family=xunit1
fi
if [[ "$phase" == all || "$phase" == tests ]]; then
  if [[ -n "${CIRCLE_NODE_TOTAL:-}" && "${CIRCLE_NODE_TOTAL}" != 1 ]]; then
    run_timed tests mise exec -- uv run --frozen --extra images python -m scripts.ci_dynamic run
  else
    run_timed tests mise exec -- uv run --frozen --extra images pytest -n 4 --dist load --durations=25 \
      --durations-min=0.1 --junitxml="$sdk_results/full.xml" -o junit_family=xunit1
    run_timed full-results mise exec -- uv run --frozen --extra images python -m scripts.ci_test_shards full --output "$sdk_results"
  fi
fi
if [[ "$phase" == all || "$phase" == build ]]; then
  run_timed build mise exec -- uv build
fi
if [[ "$phase" == all || "$phase" == installed ]]; then
  run_timed installed bash scripts/validate-installed.sh
fi
if [[ "$phase" == all || "$phase" == diff ]]; then
  # Main checks the entire tree so multi-commit pushes cannot hide earlier damage.
  if [[ -n "${SDK_CI_BASE_SHA:-}" ]]; then
    diff_base="$SDK_CI_BASE_SHA"
    git rev-parse --verify "$diff_base^{commit}" >/dev/null
  elif [[ "${CIRCLE_BRANCH:-}" != main ]] && git rev-parse --verify HEAD^ >/dev/null 2>&1; then
    diff_base=HEAD^
  else
    diff_base="$(git hash-object -t tree /dev/null)"
  fi
  run_timed committed-diff git diff --check "$diff_base" HEAD
  run_timed staged-diff git diff --cached --check
  run_timed diff git diff --check
fi
