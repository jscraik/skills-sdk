#!/usr/bin/env bash
set -euo pipefail

# Prepare metadata outside the validation tree and test GitHub's merge result.
scope=full
if [[ -z "${CIRCLE_PULL_REQUEST:-}" ]]; then
  if [[ "$CIRCLE_BRANCH" != main ]]; then
    echo "PR metadata required for non-main validation" >&2
    exit 1
  fi
else
  PR_NUMBER="${CIRCLE_PULL_REQUEST##*/}"
  [[ "$PR_NUMBER" =~ ^[0-9]+$ ]]
  repo="$CIRCLE_PROJECT_USERNAME/$CIRCLE_PROJECT_REPONAME"
  # Public metadata needs no reusable credential in the candidate project.
  pr_metadata() {
    curl --fail --silent --show-error --retry 3 --connect-timeout 10 --max-time 30 \
      --header 'Accept: application/vnd.github+json' "https://api.github.com/repos/$repo/pulls/$PR_NUMBER"
  }
  ref_metadata() {
    curl --fail --silent --show-error --retry 3 --connect-timeout 10 --max-time 30 \
      --header 'Accept: application/vnd.github+json' "https://api.github.com/repos/$repo/git/ref/heads/$1"
  }
  ref_sha() {
    jq -ser --arg ref "refs/heads/$2" \
      'select(length == 1 and .[0].ref == $ref and .[0].object.type == "commit") | .[0].object.sha' "$1"
  }
  verify_pr_identity() {
    jq -se --arg head "$HEAD_SHA" --arg repo "$repo" --arg branch "$BASE_BRANCH" \
      'length == 1 and .[0].head.sha == $head and .[0].state == "open" and .[0].base.ref == $branch and
       ((.[0].base.repo.full_name | ascii_downcase) == ($repo | ascii_downcase))' "$1"
  }
  metadata="$(mktemp -d)"
  trap 'rm -rf -- "$metadata"' EXIT
  HEAD_SHA="$CIRCLE_SHA1"
  [[ "$HEAD_SHA" =~ ^[0-9a-f]{40}$ ]]
  pr_metadata > "$metadata/pr.json"
  BASE_BRANCH="$(jq -er '.base.ref' "$metadata/pr.json")"
  case "$BASE_BRANCH" in
    main|gitbook-sync) ;;
    *) echo "Unsupported SDK PR target" >&2; exit 1 ;;
  esac
  # GitHub may calculate its test merge asynchronously after the PR lookup.
  for attempt in 1 2 3 4; do
    if [[ "$attempt" != 1 ]]; then pr_metadata > "$metadata/pr.json"; fi
    verify_pr_identity "$metadata/pr.json"
    if jq -e '.mergeable == true and (.merge_commit_sha | type == "string" and test("^[0-9a-f]{40}$"))' \
      "$metadata/pr.json" >/dev/null; then
      break
    fi
    if [[ "$(jq -r '.mergeable' "$metadata/pr.json")" != null || "$attempt" == 4 ]]; then
      echo "GitHub has not supplied a usable test merge" >&2
      exit 1
    fi
    sleep 2
  done
  canonical_merge="$(jq -r .merge_commit_sha "$metadata/pr.json")"
  ref_metadata "$BASE_BRANCH" > "$metadata/base.json"
  canonical_base="$(ref_sha "$metadata/base.json" "$BASE_BRANCH")"
  [[ "$canonical_base" =~ ^[0-9a-f]{40}$ ]]
  git fetch --no-tags origin "$HEAD_SHA" \
    "+refs/heads/$BASE_BRANCH:refs/remotes/origin/$BASE_BRANCH" "+refs/pull/$PR_NUMBER/merge:refs/ci/pr-merge"
  BASE_SHA="$(git rev-parse --verify "refs/remotes/origin/$BASE_BRANCH^{commit}")"
  merge_sha="$(git rev-parse --verify 'refs/ci/pr-merge^{commit}')"
  [[ "$BASE_SHA" =~ ^[0-9a-f]{40}$ && "$merge_sha" =~ ^[0-9a-f]{40}$ ]]
  if ! merge_base="$(git rev-parse --verify refs/ci/pr-merge^1)"; then exit 1; fi
  if ! merge_head="$(git rev-parse --verify refs/ci/pr-merge^2)"; then exit 1; fi
  if [[ "$BASE_SHA" != "$canonical_base" ]]; then
    echo "Fetched $BASE_BRANCH does not match GitHub $BASE_BRANCH" >&2
    exit 1
  fi
  if [[ "$merge_sha" != "$canonical_merge" ]]; then
    echo "Fetched merge does not match GitHub test merge" >&2
    exit 1
  fi
  if [[ "$merge_base" != "$BASE_SHA" || "$merge_head" != "$HEAD_SHA" ]] || \
    git rev-parse --verify 'refs/ci/pr-merge^3' >/dev/null 2>&1; then
    echo "PR merge parents do not match live base and head" >&2
    exit 1
  fi
  if [[ "$BASE_BRANCH" == gitbook-sync ]]; then
    sop_markdown=':(top,glob,exclude)gitbook/skills-sdk-sop-library/**/*.md'
    # The guard has to reach the publication branch once. Permit only an
    # exact main-reviewed copy of its own controls, never general SDK changes.
    # The authoring skill restates the SOP checklist rows, so a publication copy must carry it too.
    sync_controls=(
      AGENTS.md
      plugins/skills-sdk-authoring/skills/author-managed-plugin/SKILL.md
      scripts/circleci_pr_contract.sh
      scripts/repository_config_standards.py
      tests/test_circleci_gitbook_contract.py
      tests/test_circleci_pr_contract.py
    )
    outside_scope=(. "$sop_markdown")
    for control in "${sync_controls[@]}"; do
      outside_scope+=(":(top,exclude,literal)$control")
    done
    # A PR that changes any control must leave the whole set matching main on both revisions,
    # even when its test merge only keeps a control from the base.
    controls_changed=false
    if ! git diff --no-renames --quiet "$BASE_SHA" "$HEAD_SHA" -- "${sync_controls[@]}"; then
      controls_changed=true
    fi
    for revision in "$HEAD_SHA" "$merge_sha"; do
      differs=false
      if ! git diff --no-renames --quiet "$BASE_SHA" "$revision" -- . "$sop_markdown"; then
        differs=true
        if ! git diff --no-renames --quiet "$BASE_SHA" "$revision" -- "${outside_scope[@]}"; then
          echo "GitBook SOP publication changes paths outside its Markdown scope" >&2
          exit 1
        fi
      fi
      if [[ "$differs" == true || "$controls_changed" == true ]]; then
        if [[ -z "${sync_main:-}" ]]; then
          ref_metadata main > "$metadata/sync-main.json"
          sync_main="$(ref_sha "$metadata/sync-main.json" main)"
          [[ "$sync_main" =~ ^[0-9a-f]{40}$ ]]
          git fetch --no-tags origin "+refs/heads/main:refs/ci/sync-main"
          [[ "$(git rev-parse --verify 'refs/ci/sync-main^{commit}')" == "$sync_main" ]]
        fi
        # All controls must match main, not only the ones this PR changed, so they move together.
        # A partial copy is rejected on purpose; tests/test_circleci_gitbook_contract.py pins that.
        if ! git diff --no-renames --quiet "$sync_main" "$revision" -- "${sync_controls[@]}"; then
          echo "GitBook validation controls must match accepted main" >&2
          exit 1
        fi
      fi
      if ! git diff --raw --no-renames "$BASE_SHA" "$revision" |
          awk '($1 != ":100644" && $1 != ":000000") || ($2 != "100644" && $2 != "000000") { failed=1 } END { exit failed }'; then
        echo "GitBook SOP publication requires regular Markdown or exact main controls" >&2
        exit 1
      fi
    done
  fi
  validator="$metadata/validator.py"
  template="$metadata/template.md"
  body_file="$metadata/body.md"
  git show "$BASE_SHA:.github/scripts/validate_pr_template_body.py" > "$validator"
  git show "$BASE_SHA:.github/PULL_REQUEST_TEMPLATE.md" > "$template"
  for attempt in 1 2 3 4; do
    pr_metadata > "$metadata/body.json"
    jq -r '.body // ""' "$metadata/body.json" > "$body_file"
    if python3 "$validator" --template "$template" --body-file "$body_file"; then
      break
    fi
    if [[ "$attempt" == 4 ]]; then exit 1; fi
    sleep 10
  done
  classifier="$metadata/validation_scope.py"
  if [[ "$BASE_BRANCH" == main ]] && git cat-file -e "$BASE_SHA:scripts/validation_scope.py"; then
    git show "$BASE_SHA:scripts/validation_scope.py" > "$classifier"
  fi
  RUNNER_TEMP="$metadata"
  if [[ -f "$classifier" ]]; then
    head_checkout="$(mktemp -d "$RUNNER_TEMP/sdk-pr-head.XXXXXX")"
    git worktree add --quiet --detach "$head_checkout" "$HEAD_SHA"
    scope="$(cd "$head_checkout" && python3 "$classifier" --base "$BASE_SHA" --head "$HEAD_SHA")"
    git worktree remove "$head_checkout"
  fi
  echo "scope=$scope"
  # Recheck live identity after fetching the merge tree and validating the body.
  pr_metadata > "$metadata/final.json"
  verify_pr_identity "$metadata/final.json"
  jq -e --arg merge "$merge_sha" \
    '.mergeable == true and .merge_commit_sha == $merge' "$metadata/final.json"
  jq -r '.body // ""' "$metadata/final.json" > "$body_file"
  # Only the final trusted validator sees the verified merge delta and fresh body.
  SDK_CHANGELOG_BASE="$BASE_SHA" SDK_CHANGELOG_HEAD="$merge_sha" \
    python3 "$validator" --template "$template" --body-file "$body_file"
  ref_metadata "$BASE_BRANCH" > "$metadata/final-base.json"
  final_base="$(ref_sha "$metadata/final-base.json" "$BASE_BRANCH")"
  if [[ "$final_base" != "$BASE_SHA" ]]; then
    echo "GitHub $BASE_BRANCH changed during validation preparation" >&2
    exit 1
  fi
  git fetch --no-tags origin "+refs/heads/$BASE_BRANCH:refs/ci/final-base" \
    "+refs/pull/$PR_NUMBER/merge:refs/ci/final-merge"
  if [[ "$(git rev-parse --verify 'refs/ci/final-base^{commit}')" != "$BASE_SHA" || \
    "$(git rev-parse --verify 'refs/ci/final-merge^{commit}')" != "$merge_sha" ]]; then
    echo "PR base or merge changed during validation preparation" >&2
    exit 1
  fi
  if [[ -n "${sync_main:-}" ]]; then
    ref_metadata main > "$metadata/final-sync-main.json"
    [[ "$(ref_sha "$metadata/final-sync-main.json" main)" == "$sync_main" ]]
    git fetch --no-tags origin "+refs/heads/main:refs/ci/final-sync-main"
    [[ "$(git rev-parse --verify 'refs/ci/final-sync-main^{commit}')" == "$sync_main" ]]
  fi
  # Require focused evidence only when the verified merge changes this entrypoint.
  route_delta="$(git diff --name-only "$BASE_SHA" "$merge_sha" -- scripts/circleci_pr_contract.sh)"
  if [[ -n "$route_delta" ]]; then
    python3 - "$validator" "$body_file" <<'PYTHON'
import runpy
import sys
from pathlib import Path

# Use the same trusted Markdown and outcome rules as the base validator.
rules = runpy.run_path(sys.argv[1])
visible = rules["_visible"](Path(sys.argv[2]).read_text(encoding="utf-8"))
sections = rules["_section_blocks"](visible)
lines = sections.get("Evidence", sections.get("Validation", "")).splitlines()
prefix = (
    'MISE_CEILING_PATHS="$PWD/.." MISE_TRUSTED_CONFIG_PATHS="$PWD/.mise.toml" '
    "mise exec -- uv run --frozen pytest "
)
for target, test in (
    ("main", "tests/test_circleci_pr_contract.py"),
    ("gitbook-sync", "tests/test_circleci_gitbook_contract.py"),
):
    command = prefix + test
    if not any(
        line.strip().startswith(f"- Command: `{command}` -> ")
        and rules["COMMAND_RE"].fullmatch(line.strip())
        for line in lines
    ):
        sys.exit(
            f"Missing CircleCI route evidence for {target} (accepted and rejected cases): "
            f"- Command: `{command}` -> pass, fail or blocked (reason)"
        )
PYTHON
  fi
  git checkout --detach refs/ci/pr-merge
fi
[[ "$scope" == full || "$scope" == docs ]]
printf 'export SDK_CI_SCOPE=%q\n' "$scope" >> "$BASH_ENV"
if [[ -n "${BASE_SHA:-}" ]]; then
  printf 'export SDK_CI_BASE_SHA=%q\n' "$BASE_SHA" >> "$BASH_ENV"
fi
printf 'Validation revision: %s; scope: %s\n' "$(git rev-parse HEAD)" "$scope"
