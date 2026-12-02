#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required but was not found." >&2
  echo "Install it with: curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
  echo "Other options: https://docs.astral.sh/uv/getting-started/installation/" >&2
  exit 1
fi

uv sync

if [[ ! -f .env ]]; then
  uv run --no-sync python setup_env.py
elif [[ "${1:-}" == "--reconfigure" ]]; then
  uv run --no-sync python setup_env.py --force
fi

exec uv run --no-sync python app.py