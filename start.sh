#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

if ! command -v node >/dev/null 2>&1; then
  echo "node is required. Install Node.js 18 or newer: https://nodejs.org" >&2
  exit 1
fi

# First run: walk through the Globus registration and write .env. Any
# arguments are passed to setup.js, e.g.
#   ./start.sh --identity-provider nersc.gov
if [[ ! -f .env ]]; then
  node setup.js "$@"
fi

exec node server.js
