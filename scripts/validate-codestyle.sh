#!/usr/bin/env bash
set -euo pipefail

repo_root="$(git rev-parse --show-toplevel)"
cd "$repo_root"
if [[ -n "${SKILLS_SDK_VALIDATION_DIR:-}" ]]; then
  source scripts/validation-environment.sh
fi
export MISE_TRUSTED_CONFIG_PATHS="$repo_root/.mise.toml"
export MISE_CEILING_PATHS="$repo_root/.."

mise exec -- uv run --frozen ruff format --check --no-cache .
mise exec -- uv run --frozen ruff check --no-cache .
mise exec -- uv run --frozen ruff check --no-cache --preview --select RUF055 .
mise exec -- uv run --frozen --extra images mypy
mise exec -- uv run --frozen python scripts/check_repository_standards.py
prose_files=()
while IFS= read -r prose_file; do
  prose_files+=("$prose_file")
done < <(git ls-files -- '*.md' '*.mdx' '*.adoc' '*.rst')

if [[ ${#prose_files[@]} -eq 0 ]]; then
  echo "codestyle validation requires tracked repository prose" >&2
  exit 1
fi

mise exec -- vale --config .vale.ini "${prose_files[@]}"
