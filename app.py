"""A small Flask app that logs in with Globus Auth and shows the user's claims."""

import json
import logging
import os
import secrets
import time
from urllib.parse import urlsplit, urlunsplit

import globus_sdk
from dotenv import load_dotenv
from flask import Flask, redirect, render_template_string, request, session, url_for

load_dotenv()

LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("globus_oauth_app")
logger.setLevel(getattr(logging, LOG_LEVEL, logging.INFO))
# The SDK logs full OAuth state values at DEBUG, so keep its logger quieter.
logging.getLogger("globus_sdk").setLevel(logging.WARNING)

SCOPES = "openid profile email"

CLIENT_ID = os.environ.get("GLOBUS_CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("GLOBUS_CLIENT_SECRET", "").strip()
REDIRECT_URI = os.environ.get(
    "GLOBUS_REDIRECT_URI", "http://localhost:8000/callback"
).strip()
IDENTITY_PROVIDER = os.environ.get("GLOBUS_IDENTITY_PROVIDER", "").strip()
REDIRECT_HOST = urlsplit(REDIRECT_URI).hostname or "localhost"

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)

# Claims can be larger than a browser cookie allows, so keep them in memory and
# store only a random key in the session cookie.
claims_store = {}

PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Globus login</title>
  <style>
    body { font-family: sans-serif; max-width: 60rem; margin: 2rem auto; padding: 0 1rem; }
    table { border-collapse: collapse; width: 100%; margin-top: 1rem; }
    th, td { border: 1px solid #ccc; padding: 0.5rem; text-align: left; vertical-align: top; }
    th { width: 18rem; }
    td { white-space: pre-wrap; overflow-wrap: anywhere; font-family: monospace; }
    .error { color: #8b0000; }
  </style>
</head>
<body>
  <h1>Globus login</h1>
  {% if error %}
    <p class="error">{{ error }}</p>
    <p><a href="{{ url_for('index') }}">Back to the start</a></p>
  {% elif claims %}
    <p>Logged in as <strong>{{ display_name }}</strong>.</p>
    <table>
      <tbody>
        {% for key, value in claims %}
          <tr><th>{{ key }}</th><td>{{ value }}</td></tr>
        {% endfor %}
      </tbody>
    </table>
    <p><a href="{{ url_for('logout') }}">Log out</a></p>
  {% elif not configured %}
    <p>This app has no Globus client configured.</p>
    <p>Run <code>python setup_env.py</code> or <code>./startup.sh</code>, then restart the app.</p>
  {% else %}
    <p><a href="{{ url_for('login') }}">Log in with Globus</a></p>
    {% if identity_provider %}
      <p>Login is restricted to the <strong>{{ identity_provider }}</strong> identity provider.</p>
    {% endif %}
  {% endif %}
</body>
</html>
"""

logger.info("Loaded configuration")
logger.info("  client ID: %s", CLIENT_ID or "<not set>")
logger.info("  client secret: %s", "set" if CLIENT_SECRET else "<not set>")
logger.info("  redirect URI: %s", REDIRECT_URI)
logger.info("  identity provider restriction: %s", IDENTITY_PROVIDER or "<none>")
logger.info("  log level: %s", LOG_LEVEL)
if not os.environ.get("FLASK_SECRET_KEY"):
    logger.warning(
        "FLASK_SECRET_KEY is not set; using a random key. "
        "Sessions will not survive a restart."
    )


def configured():
    return bool(CLIENT_ID and CLIENT_SECRET)


def load_app_client():
    """Build the SDK client for this app's confidential-client OAuth flow."""
    return globus_sdk.ConfidentialAppAuthClient(
        CLIENT_ID,
        CLIENT_SECRET,
        app_name="globus-oauth-app",
    )


def format_claim(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, indent=2, sort_keys=True)
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return ""
    return str(value)


def render_page(**overrides):
    context = {
        "claims": None,
        "configured": configured(),
        "display_name": None,
        "error": None,
        "identity_provider": IDENTITY_PROVIDER,
    }
    context.update(overrides)
    logger.debug(
        "Rendering page (has_claims=%s, has_error=%s)",
        bool(context["claims"]),
        bool(context["error"]),
    )
    return render_template_string(PAGE, **context)


@app.before_request
def log_request():
    logger.info("--> %s %s (host=%s)", request.method, request.path, request.host)
    if request.args:
        safe_args = {
            key: "<redacted>" if key in {"code", "state"} else value
            for key, value in request.args.items()
        }
        logger.debug("Query parameters: %s", safe_args)


@app.after_request
def log_response(response):
    logger.info(
        "<-- %s %s %s", request.method, request.path, response.status_code
    )
    return response


@app.before_request
def use_redirect_uri_host():
    """Keep the session cookie on the same host as the OAuth redirect URI."""
    request_host = urlsplit(request.url).hostname
    if (
        REDIRECT_HOST in {"localhost", "127.0.0.1"}
        and request_host in {"localhost", "127.0.0.1"}
        and request_host != REDIRECT_HOST
    ):
        parts = urlsplit(request.url)
        netloc = REDIRECT_HOST
        if parts.port:
            netloc = f"{netloc}:{parts.port}"
        target = urlunsplit((parts.scheme, netloc, parts.path, parts.query, ""))
        logger.info("Redirecting %s to %s to match redirect URI", request.url, target)
        return redirect(target)
    return None


@app.get("/")
def index():
    claims_id = session.get("claims_id")
    claims = claims_store.get(claims_id)
    logger.info(
        "Index requested (session=%s, logged_in=%s)",
        f"{claims_id[:8]}..." if claims_id else "<none>",
        bool(claims),
    )

    display_name = None
    if claims:
        display_name = (
            claims.get("preferred_username")
            or claims.get("email")
            or claims.get("sub")
        )
        logger.debug(
            "Rendering claims for sub=%s (keys=%s)",
            claims.get("sub"),
            sorted(claims.keys()),
        )
        claims = [(key, format_claim(value)) for key, value in sorted(claims.items())]
    return render_page(claims=claims, display_name=display_name)


@app.get("/login")
def login():
    logger.info("Login flow started")
    if not configured():
        logger.error(
            "Cannot start login: GLOBUS_CLIENT_ID or GLOBUS_CLIENT_SECRET is missing"
        )
        return (
            render_page(error="GLOBUS_CLIENT_ID and GLOBUS_CLIENT_SECRET must be set."),
            500,
        )

    state = secrets.token_urlsafe(32)
    session["oauth_state"] = state

    client = load_app_client()
    client.oauth2_start_flow(
        redirect_uri=REDIRECT_URI,
        requested_scopes=SCOPES,
        state=state,
    )
    if IDENTITY_PROVIDER:
        authorize_url = client.oauth2_get_authorize_url(
            session_required_single_domain=IDENTITY_PROVIDER
        )
    else:
        authorize_url = client.oauth2_get_authorize_url()

    logger.info(
        "Redirecting to Globus authorize (client_id=%s, redirect_uri=%s, "
        "scope=%s, identity_provider=%s)",
        CLIENT_ID,
        REDIRECT_URI,
        SCOPES,
        IDENTITY_PROVIDER or "<none>",
    )
    return redirect(authorize_url)


@app.get("/callback")
def callback():
    logger.info("OAuth callback received")

    error = request.args.get("error")
    if error:
        description = request.args.get("error_description") or error
        logger.warning("Globus returned an OAuth error: %s", description)
        return render_page(error=f"Globus returned an error: {description}"), 400

    state = request.args.get("state", "")
    expected_state = session.pop("oauth_state", "")
    logger.debug(
        "State check (received=%s, expected=%s)",
        bool(state),
        bool(expected_state),
    )
    if (
        not state
        or not expected_state
        or not secrets.compare_digest(state, expected_state)
    ):
        logger.warning(
            "OAuth state validation failed (received=%s, expected=%s)",
            bool(state),
            bool(expected_state),
        )
        return (
            render_page(error="The OAuth state did not match. Start the login again."),
            400,
        )
    logger.info("OAuth state validated")

    code = request.args.get("code")
    if not code:
        logger.warning("Callback did not include an authorization code")
        return render_page(error="Globus did not return an authorization code."), 400
    logger.debug("Authorization code received (length=%d)", len(code))

    try:
        client = load_app_client()
        client.oauth2_start_flow(
            redirect_uri=REDIRECT_URI,
            requested_scopes=SCOPES,
            state=expected_state,
        )

        logger.info("Exchanging authorization code with the Globus SDK")
        started = time.monotonic()
        tokens = client.oauth2_exchange_code_for_tokens(code)
        logger.info(
            "Token exchange completed in %.2fs (HTTP %s)",
            time.monotonic() - started,
            tokens.http_status,
        )
        logger.debug(
            "Token response resource servers: %s",
            sorted(tokens.by_resource_server.keys()),
        )

        token_data = tokens.by_resource_server.get("auth.globus.org")
        if token_data:
            access_token = token_data["access_token"]
        else:
            access_token = tokens.data["access_token"]
        logger.debug("Access token received (length=%d)", len(access_token))

        logger.info("Fetching userinfo with the Globus SDK")
        started = time.monotonic()
        userinfo_client = globus_sdk.AuthClient(
            authorizer=globus_sdk.AccessTokenAuthorizer(access_token),
            app_name="globus-oauth-app",
        )
        claims = userinfo_client.userinfo().data
        logger.info(
            "Userinfo request completed in %.2fs", time.monotonic() - started
        )
        logger.info(
            "Userinfo received (sub=%s, identity_provider=%s)",
            claims.get("sub"),
            claims.get("identity_provider"),
        )
        logger.debug("Userinfo claim keys: %s", sorted(claims.keys()))
    except globus_sdk.GlobusAPIError as exc:
        logger.error(
            "Globus API error (status=%s, code=%s): %s",
            exc.http_status,
            exc.code,
            exc,
        )
        return render_page(error=f"Globus request failed: {exc}"), 502
    except globus_sdk.GlobusError as exc:
        logger.exception("Globus SDK error: %s", exc)
        return render_page(error=f"Could not complete the Globus login: {exc}"), 502
    except (KeyError, ValueError) as exc:
        logger.exception("Unexpected response from Globus: %s", exc)
        return render_page(error=f"Could not complete the Globus login: {exc}"), 502

    claims_id = secrets.token_urlsafe(24)
    claims_store[claims_id] = claims
    session["claims_id"] = claims_id
    logger.info(
        "Login complete for sub=%s (session=%s..., claims=%d, store_size=%d)",
        claims.get("sub"),
        claims_id[:8],
        len(claims),
        len(claims_store),
    )
    return redirect(url_for("index"))


@app.get("/logout")
def logout():
    claims_id = session.get("claims_id")
    removed = claims_store.pop(claims_id, None) is not None
    session.clear()
    logger.info(
        "Logout complete (session=%s, claims_removed=%s, store_size=%d)",
        f"{claims_id[:8]}..." if claims_id else "<none>",
        removed,
        len(claims_store),
    )
    return redirect(url_for("index"))


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    logger.info("Starting Flask development server on http://%s:%s", host, port)
    app.run(host=host, port=port)