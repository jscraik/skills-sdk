#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
case "${1:-}" in
  probe) printf "Bash %s\n" "${BASH_VERSINFO[0]}" ;;
  shell)
    list=$(mktemp)
    trap 'rm -f "$list"' EXIT
    git ls-files -z > "$list"
    while IFS= read -r -d '' path; do
      if [[ ! -f "$path" || ! -r "$path" || -L "$path" ]]; then
        printf "Missing or unreadable tracked file: %s\n" "$path" >&2
        exit 1
      fi
      if [[ "$path" == *.sh || "$path" == *.bash ]] || head -n 1 "$path" | grep -aE '^#!.*[ /]bash([[:space:]]|$)' >/dev/null; then
        bash -n -- "$path"
      fi
    done < "$list"
    ;;
  verify)
    bash scripts/adoption.sh shell
    bash scripts/foundation-tools.sh python scripts/check_repository_standards.py
    bash scripts/foundation-tools.sh pytest tests/test_python_shape.py
    ;;
  reject|repair)
    tree=$(mktemp -d)
    trap 'rm -rf -- "$tree"' EXIT
    git checkout-index --all --prefix="$tree/"
    git -C "$tree" init -q
    git -C "$tree" add -f .
    if [[ "$1" == reject ]]; then
      rm "$tree/scripts/AGENTS.md"
      printf 'def _over() -> int:\n' > "$tree/over.py"
      for _ in {1..14}; do echo '    # counted' >> "$tree/over.py"; done
      echo '    return 1' >> "$tree/over.py"
      git -C "$tree" add over.py
    fi
    if [[ "$1" == repair ]]; then
      bash scripts/foundation-tools.sh python scripts/check_repository_standards.py --root "$tree"
    else
      status=0
      output=$(bash scripts/foundation-tools.sh python scripts/check_repository_standards.py --root "$tree" 2>&1) || status=$?
      [[ "$status" == 1 && "$output" == *"over.py:1: function-size:"* ]] || exit 2
      [[ "$output" == *"scripts/AGENTS.md:1: missing-instructions:"* ]] || exit 2
      printf "%s\n" "$output"
      exit 1
    fi
    ;;
  *) exit 2 ;;
esac
