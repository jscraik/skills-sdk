#!/usr/bin/env bash
set -euo pipefail
[[ $# == 0 && -O . && ! -L .tmp && ! -L .git && -d .git ]] || exit 1
[[ ! -e .tmp || ( -d .tmp && -O .tmp ) ]] || exit 1
[[ "$(/usr/bin/git rev-parse --show-toplevel)" == "$(pwd -P)" ]] || exit 1
[[ ! -L .tmp/publisher-result.json && ! -L .tmp/publisher-cleanup.json ]] || exit 1
case "$(/usr/bin/git remote get-url origin)" in
  https://github.com/jscraik/skills-sdk | https://github.com/jscraik/skills-sdk.git | git@github.com:jscraik/skills-sdk.git) ;;
  *) exit 1 ;;
esac
for binary in git python3 ssh-keygen openssl; do
  [[ -x /usr/bin/$binary ]] || exit 1
done
/usr/bin/python3 -I -B -c 'import os, sys
if sys.version_info < (3, 10) or os.stat(".").st_mode & 0o022:
    raise SystemExit("Unsupported interpreter or writable checkout")'
