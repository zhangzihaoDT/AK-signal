#!/bin/bash
# Launch the AKsignal V2.1 read-only local web service from the delivery root.
# launchd resolves a symlinked interpreter path to the base Python, which loses
# the venv sys.prefix; going through this script keeps the venv interpreter.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
exec "$ROOT/.venv/bin/python" -m src.webapp --host 127.0.0.1 --port 8765 "$@"
