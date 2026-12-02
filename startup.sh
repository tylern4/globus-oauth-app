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
  if [[ "${1:-}" == "--reconfigure" ]]; then
    shift
  fi
  uv run --no-sync python setup_env.py "$@"
elif [[ "${1:-}" == "--reconfigure" ]]; then
  shift
  uv run --no-sync python setup_env.py --force "$@"
elif [[ $# -gt 0 ]]; then
  echo ".env already exists. Use ./startup.sh --reconfigure [options] to change it." >&2
  exit 1
fi

exec uv run --no-sync python app.py
