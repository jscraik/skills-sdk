#!/usr/bin/env bash
set -euo pipefail

stop() {
  printf 'Publisher preflight failed: %s\n' "$1" >&2
  exit 1
}

[[ $# == 0 && -O . && ! -L .tmp && ! -L .git && -d .git ]] || stop "unexpected arguments, checkout ownership or link"
[[ ! -e .tmp || ( -d .tmp && -O .tmp ) ]] || stop "unsafe temporary directory"
[[ "$(/usr/bin/git rev-parse --show-toplevel)" == "$(pwd -P)" ]] || stop "run from the repository root"
[[ ! -L .tmp/publisher-result.json && ! -L .tmp/publisher-cleanup.json ]] || stop "linked publisher output"
case "$(/usr/bin/git remote get-url origin)" in
  https://github.com/jscraik/skills-sdk | https://github.com/jscraik/skills-sdk.git | git@github.com:jscraik/skills-sdk.git) ;;
  *) stop "unexpected repository origin" ;;
esac
for binary in git python3 ssh-keygen openssl; do
  [[ -x /usr/bin/$binary ]] || stop "missing executable /usr/bin/$binary"
done
/usr/bin/python3 -I -B -c 'import os, sys
if sys.version_info < (3, 10) or os.stat(".").st_mode & 0o022:
    raise SystemExit("Unsupported interpreter or writable checkout")'
