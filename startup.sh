#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

# Run Python through uv (preferred: it also installs Python 3.13 and the
# locked dependencies) or, when uv is not installed, through a regular
# virtual environment created from the system python3.
if command -v uv >/dev/null 2>&1; then
  uv sync
  PYRUN=(uv run --no-sync python)
else
  echo "uv not found; falling back to a regular Python virtual environment." >&2

  PY_MIN='import sys; sys.exit(0 if sys.version_info >= (3, 13) else 1)'

  if ! command -v python3 >/dev/null 2>&1; then
    echo "python3 is required. Install Python 3.13 or newer, or install uv:" >&2
    echo "  curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
    exit 1
  fi
  if ! python3 -c "$PY_MIN"; then
    actual="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    echo "Python 3.13+ is required, but python3 is $actual." >&2
    echo "Install Python 3.13 or newer, or install uv (it downloads Python for you):" >&2
    echo "  curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
    exit 1
  fi

  if [[ ! -x .venv/bin/python ]]; then
    python3 -m venv .venv
  fi
  # A stale .venv from an older Python can still exist even if python3 is new.
  if ! .venv/bin/python -c "$PY_MIN"; then
    actual="$(
      .venv/bin/python -c 'import sys; print("%d.%d" % sys.version_info[:2])'
    )"
    echo "Python 3.13+ is required, but .venv uses Python $actual." >&2
    echo "Remove it with 'rm -rf .venv' and run this script again." >&2
    exit 1
  fi

  # Install or refresh the dependencies; skips downloads when satisfied.
  .venv/bin/python -m pip install --quiet --disable-pip-version-check \
    -r requirements.txt

  PYRUN=("$PWD/.venv/bin/python")
fi

if [[ ! -f .env ]]; then
  if [[ "${1:-}" == "--reconfigure" ]]; then
    shift
  fi
  "${PYRUN[@]}" setup_env.py "$@"
elif [[ $# -gt 0 ]]; then
  # Setup options (with or without --reconfigure) update the saved
  # configuration, e.g. --redirect-uri, --identity-provider, --rotate-secret.
  if [[ "${1:-}" == "--reconfigure" ]]; then
    shift
  fi
  "${PYRUN[@]}" setup_env.py --force "$@"
fi

exec "${PYRUN[@]}" app.py
