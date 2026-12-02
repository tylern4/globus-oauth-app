#!/usr/bin/env python3
"""Create the .env file used by app.py."""

import argparse
import getpass
import json
import secrets
import sys
import webbrowser
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"
DEVELOPERS_URL = "https://app.globus.org/settings/developers"
DEFAULT_REDIRECT_URI = "http://localhost:8000/callback"
SAFE_ENV_CHARS = set(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~/:@"
)


def parse_env_value(raw_value):
    value = raw_value.strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value[1:-1]
    if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
        return value[1:-1]
    return value


def read_env_file(path):
    """Read simple KEY=value lines so existing values can be reused."""
    values = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = parse_env_value(value)
    return values


def format_env_value(value):
    if value == "" or all(char in SAFE_ENV_CHARS for char in value):
        return value
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def ask(label, default="", secret=False, required=True):
    while True:
        shown_default = default and not secret
        prompt = f"{label} [{default}]: " if shown_default else f"{label}: "
        value = getpass.getpass(prompt) if secret else input(prompt)
        value = value.strip()
        if value:
            return value
        if default:
            return default
        if not required:
            return ""
        print("Please enter a value.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client-id", help="Globus confidential client ID")
    parser.add_argument("--client-secret", help="Globus confidential client secret")
    parser.add_argument("--redirect-uri", help="registered OAuth redirect URI")
    parser.add_argument(
        "--identity-provider",
        help="require this Globus identity provider domain, for example nersc.gov",
    )
    parser.add_argument("--flask-secret-key", help="secret used to sign session cookies")
    parser.add_argument(
        "--force", action="store_true", help="overwrite .env without asking"
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="do not offer to open the Globus developer page",
    )
    args = parser.parse_args()

    existing = read_env_file(ENV_FILE)
    interactive = sys.stdin.isatty()

    if ENV_FILE.exists() and not args.force:
        if not interactive:
            sys.exit(f"{ENV_FILE} already exists. Use --force to overwrite it.")
        answer = input(f"{ENV_FILE} already exists. Overwrite it? [y/N]: ").strip().lower()
        if answer not in {"y", "yes"}:
            print("Leaving the existing .env unchanged.")
            return

    client_id = args.client_id or existing.get("GLOBUS_CLIENT_ID", "")
    client_secret = args.client_secret or existing.get("GLOBUS_CLIENT_SECRET", "")
    redirect_uri = (
        args.redirect_uri
        or existing.get("GLOBUS_REDIRECT_URI")
        or DEFAULT_REDIRECT_URI
    )
    identity_provider = (
        args.identity_provider
        if args.identity_provider is not None
        else existing.get("GLOBUS_IDENTITY_PROVIDER", "")
    )
    flask_secret_key = args.flask_secret_key or existing.get("FLASK_SECRET_KEY", "")

    if interactive:
        if not args.client_id or not args.client_secret:
            print("\nGlobus client setup")
            print("------------------")
            print(f"1. Open {DEVELOPERS_URL}")
            print("2. Create or select a project and add a confidential client.")
            print(f"3. Add this redirect URI to the client: {redirect_uri}")
            print("4. Copy the client ID and create a client secret.\n")
            if not args.no_browser:
                answer = input(
                    "Open the Globus developer page in your browser? [Y/n]: "
                ).strip().lower()
                if answer in {"", "y", "yes"}:
                    webbrowser.open(DEVELOPERS_URL)

        if not args.client_id:
            client_id = ask("Globus client ID", client_id)
        if not args.client_secret:
            if client_secret:
                entered = getpass.getpass(
                    "Globus client secret [leave blank to keep existing]: "
                ).strip()
                if entered:
                    client_secret = entered
            else:
                client_secret = ask("Globus client secret", secret=True)
        if not args.redirect_uri:
            redirect_uri = ask("OAuth redirect URI", redirect_uri)
        if args.identity_provider is None:
            identity_provider = ask(
                "Identity provider domain to require "
                "(for example nersc.gov, blank for no restriction)",
                identity_provider,
                required=False,
            )
    elif not client_id or not client_secret:
        sys.exit(
            "Non-interactive session: pass --client-id and --client-secret, "
            "or run this script in a terminal."
        )

    if not client_id or not client_secret:
        sys.exit("A Globus client ID and client secret are required.")

    parsed_redirect = urlparse(redirect_uri)
    if parsed_redirect.scheme not in {"http", "https"} or not parsed_redirect.netloc:
        sys.exit("The redirect URI must be an absolute http or https URL.")

    if not flask_secret_key:
        flask_secret_key = secrets.token_hex(32)

    lines = [
        "# Generated by setup_env.py. Keep this file private.",
        f"GLOBUS_CLIENT_ID={format_env_value(client_id)}",
        f"GLOBUS_CLIENT_SECRET={format_env_value(client_secret)}",
        f"GLOBUS_REDIRECT_URI={format_env_value(redirect_uri)}",
        f"GLOBUS_IDENTITY_PROVIDER={format_env_value(identity_provider)}",
        f"FLASK_SECRET_KEY={format_env_value(flask_secret_key)}",
        "",
    ]
    ENV_FILE.write_text("\n".join(lines), encoding="utf-8")
    ENV_FILE.chmod(0o600)

    print(f"\nWrote {ENV_FILE}")
    if identity_provider:
        print(f"Logins are restricted to the {identity_provider} identity provider.")
    else:
        print("Any Globus identity provider may be used.")
    print("Start the app with ./startup.sh and open http://localhost:8000")


if __name__ == "__main__":
    main()