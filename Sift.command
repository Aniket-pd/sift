#!/bin/sh
# Open the local report for the checkout that contains this launcher.
set -eu
cd "$(dirname "$0")"
if [ -x "$HOME/.local/bin/codex-sift" ]; then
  exec "$HOME/.local/bin/codex-sift" report --open
fi
exec python3 ./sift report --open
