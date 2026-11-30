#!/usr/bin/env bash
set -euo pipefail

# Tessl runs this from the selected checkout before starting the agent.
if [[ "$(uname -s)" != Linux || "$(uname -m)" != x86_64 ]]; then
  printf '%s\n' 'SDK cloud setup requires Linux x86_64' >&2
  exit 1
fi
repo_root="$(pwd -P)"
if [[ ! -f "$repo_root/.mise.toml" || ! -f "$repo_root/uv.lock" ||
      ! -f "$repo_root/scripts/circleci-mise-bootstrap.sh" ]]; then
  printf '%s\n' 'SDK cloud setup requires the checkout tool pins, lockfile and CI bootstrap' >&2
  exit 1
fi

# Reuse CI's pinned download and SHA-256 verification. No credential is needed
# to download tools or public dependencies.
unset GH_TOKEN GITHUB_TOKEN GITHUB_PERSONAL_ACCESS_TOKEN
signing_material="${SDK_TESSL_SIGNING_KEY_B64:-}"
unset SDK_TESSL_SIGNING_KEY_B64
require_signed_pr="${SDK_TESSL_REQUIRE_SIGNED_PR:-0}"
if [[ "$require_signed_pr" != 0 && "$require_signed_pr" != 1 ]] ||
   [[ "$require_signed_pr" == 0 && -n "$signing_material" ]]; then
  printf '%s\n' 'SDK Tessl signing settings require SDK_TESSL_REQUIRE_SIGNED_PR=0 or 1, and 1 when supplying a key.' >&2
  exit 1
fi

scratch="$(mktemp -d /var/tmp/sdk-cloud-setup.XXXXXXXX)"
signing_dir=
keep_signing_key=0
cleanup() {
  rm -rf -- "$scratch"
  if [[ "$keep_signing_key" == 0 && -n "$signing_dir" ]]; then
    rm -rf -- "$signing_dir"
  fi
}
trap cleanup EXIT

if [[ "$require_signed_pr" == 1 ]]; then
  if [[ -n "$signing_material" ]]; then
    if [[ -z "${SDK_TESSL_SIGNING_NAME:-}" || -z "${SDK_TESSL_SIGNING_EMAIL:-}" ]]; then
      printf '%s\n' 'SDK Tessl signing key requires a configured Git name and email.' >&2
      exit 1
    fi
    # Keep signing material outside the project, its artifacts and saved workspace.
    signing_dir="$(mktemp -d /var/tmp/sdk-cloud-signing.XXXXXXXX)"
    signing_key="$signing_dir/signing-key"
    (umask 077; printf '%s' "$signing_material" | base64 -d > "$signing_key")
    unset signing_material
    git config --local user.name "$SDK_TESSL_SIGNING_NAME"
    git config --local user.email "$SDK_TESSL_SIGNING_EMAIL"
    git config --local gpg.format ssh
    git config --local gpg.ssh.program ssh-keygen
    git config --local user.signingKey "$signing_key"
    git config --local commit.gpgsign true
  fi
  # Test the configured signer without writing a commit into the checkout
  # object store, moving any ref, or touching the index.
  if [[ "$(git config --bool --get commit.gpgsign)" != true ]] || ! (
    export GIT_OBJECT_DIRECTORY="$scratch/signing-objects"
    mkdir -p "$GIT_OBJECT_DIRECTORY"
    tree="$(git hash-object -t tree -w --stdin </dev/null)" || exit 1
    printf '%s\n' 'SDK Tessl signing preflight' | git commit-tree -S "$tree" >/dev/null
  ); then
    printf '%s\n' 'SDK Tessl PR delivery requires a working native Git signer.' >&2
    exit 1
  fi
fi

bash scripts/circleci-mise-bootstrap.sh
tar -xzf /tmp/mise.tar.gz -C "$scratch"
mkdir -p "$HOME/.local/bin"
install -m 0755 "$scratch/mise/bin/mise" "$HOME/.local/bin/mise"

# Child-process PATH changes do not reach the agent. Tessl already exposes
# ~/.local/bin; put mise there and resolve SDK commands through mise exec.
export PATH="$HOME/.local/bin:$PATH"
export MISE_CEILING_PATHS="$(cd "$repo_root/.." && pwd -P)"
export MISE_TRUSTED_CONFIG_PATHS="$repo_root/.mise.toml"
# Trusted paths grant trust, not config isolation. Exclude worker-owned configs.
export MISE_CONFIG_DIR="$scratch/config"
export MISE_SYSTEM_CONFIG_DIR="$scratch/system-config"
export MISE_GLOBAL_CONFIG_FILE="$scratch/global.toml"
export MISE_SYSTEM_CONFIG_FILE="$scratch/system.toml"
: > "$MISE_GLOBAL_CONFIG_FILE"
: > "$MISE_SYSTEM_CONFIG_FILE"
# mise install may persist trust; discard preparation state on every exit.
export MISE_STATE_DIR="$scratch/mise-state"
mise install python uv ruff vale
mise exec -- uv sync --frozen --extra images
mise exec -- python --version
mise exec -- uv --version
keep_signing_key=1
printf '%s\n' 'SDK dependency preparation completed; validation has not run.'
