#!/usr/bin/env bash
set -euo pipefail

# Keep the reviewed Dots source and the installation under administrator
# ownership. Only this repository and checkout are bound to the profile.
dots_revision='dba4ffaf214e83a7eee495ba7e09115bc56a9925'
repo_root="$(pwd -P)"
source_root="$(sudo -n /usr/bin/mktemp -d /opt/sdk-dots-source.XXXXXXXX)"
trap 'sudo -n /usr/bin/rm -rf -- "$source_root"' EXIT

sudo -n /usr/bin/git -C "$source_root" init -q
sudo -n /usr/bin/timeout --kill-after=5s 120s /usr/bin/git -C "$source_root" fetch --quiet --depth 1 \
  https://github.com/jscraik/dots.git "$dots_revision" || {
  fetch_status=$?
  printf 'SDK Tessl could not fetch the pinned Dots source (exit %s).\n' "$fetch_status" >&2
  exit "$fetch_status"
}
sudo -n /usr/bin/git -C "$source_root" checkout --quiet --detach FETCH_HEAD
if [[ "$(sudo -n /usr/bin/git -C "$source_root" rev-parse HEAD)" != "$dots_revision" ]]; then
  printf '%s\n' 'SDK Tessl could not verify its pinned Dots source.' >&2
  exit 1
fi

profile_scripts="$source_root/codex/scripts"
# Reuse the existing selection on repeat. The Dots installer verifies its
# identity and compares the installed profile with this reviewed source.
if [[ ! -e /opt/dots-pr-create ]]; then
  payload="$source_root/hook-toolchain"
  sudo -n /usr/bin/python3 -I -B "$profile_scripts/prepare-hook-toolchain.py" \
    --platform linux-amd64 --output "$payload"
  digest="$(sudo -n /usr/bin/python3 -I -S -B "$profile_scripts/install-hook-toolchain.py" --payload "$payload" --inspect)"
  sudo -n /usr/bin/python3 -I -S -B "$profile_scripts/install-hook-toolchain.py" \
    --payload "$payload" --reviewed-sha256 "$digest" --select
fi
launcher="$(sudo -n /usr/bin/python3 -I -B "$profile_scripts/install-worker-pr-create.py" \
  --worker-uid "$(id -u)" --checkout "$repo_root" --repository jscraik/skills-sdk)"

helper="$HOME/.codex/scripts/pr-readiness.py"
mkdir -p "$(dirname "$helper")"
if [[ ! -L "$helper" || "$(readlink "$helper")" != "$launcher" ]]; then
  # A conflicting helper is a failed preparation. Never overwrite another profile.
  ln -sT -- "$launcher" "$helper"
fi
mkdir -p -m 0700 "$repo_root/.tmp"
/usr/bin/python3 -I -B "$helper" --check-installation
printf 'SDK Tessl projected the PR-create profile from Dots %s.\n' "$dots_revision"
