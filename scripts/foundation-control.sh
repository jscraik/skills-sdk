#!/usr/bin/env bash
# Exercise the SDK's actual phase dispatch without installing tools or touching Git state.
set -euo pipefail
case "${1:-}" in
  reject) expected=17 ;;
  repair) expected=0 ;;
  *) echo "usage: bash scripts/foundation-control.sh reject|repair" >&2; exit 2 ;;
esac

fixture="$(mktemp -d)"
trap 'rm -rf -- "$fixture"' EXIT
mkdir "$fixture/scripts" "$fixture/bin"
cp scripts/validate-repository.sh scripts/validate-codestyle.sh "$fixture/scripts/"
cd "$fixture"
export PATH="$PWD/bin:$PATH"
unset CIRCLE_NODE_TOTAL UV_PROJECT_ENVIRONMENT SKILLS_SDK_VALIDATION_DIR

# Only the copied wrappers see these test doubles. Unknown Git operations fail.
cat > bin/git <<'GIT'
#!/usr/bin/env bash
case "$*" in
  'rev-parse --show-toplevel') echo "$PWD" ;;
  'rev-parse --verify HEAD')
    if [[ "$target" == revision ]]; then
      echo reached >> "$marker"
      exit "$expected"
    fi ;;
  'rev-parse --is-shallow-repository') echo false ;;
  'ls-files -- '*) echo README.md ;;
  *) exit 91 ;;
esac
GIT
cat > bin/mise <<'MISE'
#!/usr/bin/env bash
if [[ "$*" == *"$target"* ]]; then
  echo reached >> "$marker"
  exit "$expected"
fi
exit 0
MISE
chmod +x bin/git bin/mise
export target expected marker="$PWD/observed"

check_phase() {
  local phase="$1" status=0
  target="$2"
  : > "$marker"
  bash scripts/validate-repository.sh "$phase" > phase.log 2>&1 || status=$?
  if [[ "$status" != "$expected" || ! -s "$marker" ]]; then
    echo "Unexpected $phase result for $target (status $status)" >&2
    exit 1
  fi
}

check_phase quality revision
check_phase quality 'uv sync --locked --extra images'
check_phase quality 'python -c'
check_phase quality 'prek run --all-files'
check_phase quality 'ruff format --check'
check_phase quality 'ruff check --no-cache .'
check_phase quality 'vale --config .vale.ini'
check_phase quality 'gitleaks dir'
check_phase quality 'gitleaks git'
check_phase baseline 'ty@1.4.0 check'
check_phase baseline 'pip-audit@2.10.1'
check_phase baseline 'scripts/osv_audit.py scan'
check_phase tests 'pytest -n 4'
echo "SDK phase checks observed status $expected"
exit "$expected"
