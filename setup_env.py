#!/usr/bin/env python3
"""Create the Globus project, client, and secret used by app.py, then write .env."""

import argparse
import getpass
import json
import os
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import globus_sdk
from globus_sdk.login_flows import (
    LocalServerEnvironmentalLoginError,
    LocalServerLoginError,
)

BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"
DEFAULT_REDIRECT_URI = "http://localhost:8000/callback"
DEFAULT_PROJECT_NAME = "Globus OAuth App"
DEFAULT_CLIENT_NAME = "globus-oauth-app"
TUTORIAL_CLIENT_ID = "61338d24-54d5-408f-a10d-66c06b59f6d2"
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


def find_or_create_project(auth_client, project_id, project_name):
    """Return (project, created), creating the project before any clients."""
    if project_id:
        try:
            return auth_client.get_project(project_id)["project"], False
        except globus_sdk.GlobusAPIError as exc:
            if exc.http_status != 404:
                raise
            print(f"Saved project {project_id} was not found; looking it up by name.")

    matches = [
        project
        for project in auth_client.get_projects()
        if project.get("display_name") == project_name
    ]
    if len(matches) > 1:
        ids = ", ".join(project["id"] for project in matches)
        sys.exit(
            f"Multiple Globus projects are named {project_name!r}: {ids}. "
            "Use --project-id to choose one."
        )
    if matches:
        return matches[0], False

    userinfo = auth_client.userinfo()
    email = userinfo.get("email")
    if not email:
        sys.exit(
            "Your Globus userinfo has no email address, so a project cannot be "
            "created. Add an email to your Globus account or use --manual."
        )
    response = auth_client.create_project(
        project_name,
        contact_email=email,
        admin_ids=[userinfo["sub"]],
    )
    return response["project"], True


def find_or_create_client(auth_client, project_id, client_name, redirect_uri):
    """Return (client, created), always inside the given project."""
    matches = [
        client
        for client in auth_client.get_clients()
        if str(client.get("project")) == str(project_id)
        and client.get("name") == client_name
    ]
    if len(matches) > 1:
        ids = ", ".join(client["id"] for client in matches)
        sys.exit(
            f"Multiple clients named {client_name!r} exist in this project: {ids}. "
            "Use --client-name to choose a different name."
        )

    if matches:
        client = matches[0]
        client_type = client.get("client_type")
        if client.get("public_client") or (
            client_type is not None and client_type != "confidential_client"
        ):
            sys.exit(
                f"The existing client {client_name!r} is not a confidential client. "
                "Use --client-name to create a different one."
            )

        redirect_uris = list(client.get("redirect_uris") or [])
        if redirect_uri not in redirect_uris:
            redirect_uris.append(redirect_uri)
            auth_client.update_client(client["id"], redirect_uris=redirect_uris)
            client["redirect_uris"] = redirect_uris
        return client, False

    response = auth_client.create_client(
        client_name,
        project_id,
        public_client=False,
        visibility="private",
        redirect_uris=[redirect_uri],
    )
    return response["client"], True


def create_client_secret(auth_client, client_id):
    name = "setup_env.py " + datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    response = auth_client.create_client_credential(client_id, name)
    return response["credential"]["secret"]


def automated_configuration(
    args, existing, redirect_uri, project_id, project_name, client_name
):
    """Log in through the SDK, create the project and client, and get a secret."""
    config = globus_sdk.GlobusAppConfig(
        login_flow_manager=args.login_flow,
        request_refresh_tokens=True,
    )
    with globus_sdk.UserApp(
        "globus-oauth-app-setup",
        client_id=args.setup_client_id,
        config=config,
    ) as app:
        with globus_sdk.AuthClient(
            app=app,
            app_scopes=[
                globus_sdk.AuthClient.scopes.manage_projects,
                globus_sdk.AuthClient.scopes.openid,
                globus_sdk.AuthClient.scopes.email,
            ],
        ) as auth_client:
            project, project_created = find_or_create_project(
                auth_client, project_id, project_name
            )
            client, client_created = find_or_create_client(
                auth_client, project["id"], client_name, redirect_uri
            )

            client_id = client["id"]
            if (
                not args.rotate_secret
                and existing.get("GLOBUS_CLIENT_ID") == client_id
                and existing.get("GLOBUS_CLIENT_SECRET")
            ):
                client_secret = existing["GLOBUS_CLIENT_SECRET"]
                secret_created = False
            else:
                client_secret = create_client_secret(auth_client, client_id)
                secret_created = True

    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "project_id": project["id"],
        "project_name": project.get("display_name", project_name),
        "client_name": client.get("name", client_name),
        "project_created": project_created,
        "client_created": client_created,
        "secret_created": secret_created,
    }


def manual_configuration(args, existing):
    """Fall back to a client ID and secret that were created elsewhere."""
    client_id = args.client_id or existing.get("GLOBUS_CLIENT_ID", "")
    client_secret = args.client_secret or existing.get("GLOBUS_CLIENT_SECRET", "")
    interactive = sys.stdin.isatty()

    if interactive:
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

    if not client_id or not client_secret:
        sys.exit("Manual setup requires both a client ID and a client secret.")
    return client_id, client_secret


def write_env(
    path,
    *,
    client_id,
    client_secret,
    redirect_uri,
    identity_provider,
    flask_secret_key,
    project_id="",
    project_name="",
    client_name="",
):
    lines = [
        "# Generated by setup_env.py. Keep this file private.",
        f"GLOBUS_CLIENT_ID={format_env_value(client_id)}",
        f"GLOBUS_CLIENT_SECRET={format_env_value(client_secret)}",
        f"GLOBUS_REDIRECT_URI={format_env_value(redirect_uri)}",
        f"GLOBUS_IDENTITY_PROVIDER={format_env_value(identity_provider)}",
        f"FLASK_SECRET_KEY={format_env_value(flask_secret_key)}",
        "",
        "# Used by setup_env.py when it runs again.",
        f"GLOBUS_PROJECT_ID={format_env_value(project_id)}",
        f"GLOBUS_PROJECT_NAME={format_env_value(project_name)}",
        f"GLOBUS_CLIENT_NAME={format_env_value(client_name)}",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    path.chmod(0o600)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--project-id",
        help="existing Globus project ID; default creates or reuses --project-name",
    )
    parser.add_argument(
        "--project-name",
        help=f"project to create or reuse (default: {DEFAULT_PROJECT_NAME})",
    )
    parser.add_argument(
        "--client-name",
        help=f"client to create or reuse inside the project (default: {DEFAULT_CLIENT_NAME})",
    )
    parser.add_argument("--redirect-uri", help="registered OAuth redirect URI")
    parser.add_argument(
        "--identity-provider",
        help="require this Globus identity provider domain, for example nersc.gov",
    )
    parser.add_argument("--flask-secret-key", help="secret used to sign session cookies")
    parser.add_argument(
        "--setup-client-id",
        default=os.environ.get("GLOBUS_SETUP_CLIENT_ID") or TUTORIAL_CLIENT_ID,
        help="native client ID used for the setup login "
        "(default: Globus SDK tutorial client, or GLOBUS_SETUP_CLIENT_ID)",
    )
    parser.add_argument(
        "--login-flow",
        choices=["local-server", "command-line"],
        help="how to log in to Globus (default: local-server)",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="use the command-line login flow instead of opening a browser",
    )
    parser.add_argument(
        "--rotate-secret",
        action="store_true",
        help="create a new client secret even if .env already has one",
    )
    parser.add_argument(
        "--force", action="store_true", help="overwrite .env without asking"
    )

    manual = parser.add_argument_group("manual setup")
    manual.add_argument(
        "--manual",
        action="store_true",
        help="skip the SDK and enter an existing client ID and secret",
    )
    manual.add_argument("--client-id", help="existing Globus client ID")
    manual.add_argument("--client-secret", help="existing Globus client secret")
    return parser.parse_args()


def main():
    args = parse_args()
    existing = read_env_file(ENV_FILE)
    interactive = sys.stdin.isatty()

    if ENV_FILE.exists() and not args.force:
        if not interactive:
            sys.exit(f"{ENV_FILE} already exists. Use --force to overwrite it.")
        answer = input(f"{ENV_FILE} already exists. Overwrite it? [y/N]: ").strip().lower()
        if answer not in {"y", "yes"}:
            print("Leaving the existing .env unchanged.")
            return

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

    parsed_redirect = urlparse(redirect_uri)
    if parsed_redirect.scheme not in {"http", "https"} or not parsed_redirect.netloc:
        sys.exit("The redirect URI must be an absolute http or https URL.")

    manual = args.manual or bool(args.client_id) or bool(args.client_secret)
    if manual:
        client_id, client_secret = manual_configuration(args, existing)
        project_id = existing.get("GLOBUS_PROJECT_ID", "")
        project_name = existing.get("GLOBUS_PROJECT_NAME", "")
        client_name = existing.get("GLOBUS_CLIENT_NAME", "")
        project_created = client_created = secret_created = False
    else:
        project_name = (
            args.project_name
            or existing.get("GLOBUS_PROJECT_NAME")
            or DEFAULT_PROJECT_NAME
        )
        client_name = (
            args.client_name
            or existing.get("GLOBUS_CLIENT_NAME")
            or DEFAULT_CLIENT_NAME
        )
        project_id = args.project_id or existing.get("GLOBUS_PROJECT_ID") or ""
        if args.project_name and args.project_name != existing.get(
            "GLOBUS_PROJECT_NAME"
        ):
            project_id = ""

        args.login_flow = args.login_flow or (
            "command-line" if args.no_browser else "local-server"
        )

        try:
            result = automated_configuration(
                args,
                existing,
                redirect_uri,
                project_id,
                project_name,
                client_name,
            )
        except LocalServerEnvironmentalLoginError:
            sys.exit(
                "A browser login is not available in this environment. "
                "Re-run with --login-flow command-line."
            )
        except LocalServerLoginError as exc:
            sys.exit(f"Globus login failed: {exc}")
        except globus_sdk.GlobusAPIError as exc:
            sys.exit(f"Globus API error: {exc}")
        except globus_sdk.GlobusError as exc:
            sys.exit(f"Globus setup failed: {exc}")

        client_id = result["client_id"]
        client_secret = result["client_secret"]
        project_id = result["project_id"]
        project_name = result["project_name"]
        client_name = result["client_name"]
        project_created = result["project_created"]
        client_created = result["client_created"]
        secret_created = result["secret_created"]

    if not flask_secret_key:
        flask_secret_key = secrets.token_hex(32)

    write_env(
        ENV_FILE,
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        identity_provider=identity_provider,
        flask_secret_key=flask_secret_key,
        project_id=project_id,
        project_name=project_name,
        client_name=client_name,
    )

    print(f"\nWrote {ENV_FILE}")
    if project_id:
        action = "Created" if project_created else "Using"
        print(f"{action} project: {project_name} ({project_id})")
    if client_name:
        action = "Created" if client_created else "Using"
        print(f"{action} client: {client_name} ({client_id})")
    if manual:
        print("Using the supplied client ID and secret.")
    elif secret_created:
        print("Created a new client secret and saved it in .env.")
    else:
        print("Kept the existing client secret.")
    if identity_provider:
        print(f"Logins are restricted to the {identity_provider} identity provider.")
    else:
        print("Any Globus identity provider may be used.")
    print("Start the app with ./startup.sh and open http://localhost:8000")


if __name__ == "__main__":
    main()