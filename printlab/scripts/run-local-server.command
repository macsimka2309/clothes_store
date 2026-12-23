#!/bin/zsh
set -e
cd "$(dirname "$0")/.."
export NEXT_TELEMETRY_DISABLED=1
exec /opt/homebrew/bin/node node_modules/next/dist/bin/next start -H 127.0.0.1 -p 3080
