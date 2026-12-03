"""A tiny Flask app that logs users in with Globus and shows their claims.

Everything is in this one file so it is easy to copy and adapt. The flow:

1. ``/login``    sends the browser to Globus to sign in.
2. ``/callback`` is where Globus sends the user back. It checks the ``state``
   parameter, trades the one-time ``code`` for tokens, and fetches the user's
   claims (who they are) from the userinfo endpoint.
3. ``/``         shows the claims in a table, or a login link when signed out.
4. ``/private``  is an example page only logged-in users can see.

To protect pages in your own app you only need the ``login_required``
decorator and the ``current_claims()`` helper below. The README's
"Adapt it to your app" section has ready-made recipes.
"""

import functools
import json
import logging
import os
import secrets
import time
from urllib.parse import urlsplit, urlunsplit

import globus_sdk
from dotenv import load_dotenv
from flask import Flask, redirect, render_template_string, request, session, url_for
from markupsafe import escape

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

# Read .env if it exists. Real environment variables win over .env values.
load_dotenv()

LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("globus_oauth_app")
logger.setLevel(getattr(logging, LOG_LEVEL, logging.INFO))
# The SDK's own DEBUG log prints the full OAuth state value, so keep its
# logger at WARNING even when this app logs at DEBUG.
logging.getLogger("globus_sdk").setLevel(logging.WARNING)

# ---------------------------------------------------------------------------
# Configuration -- from the environment or .env (see .env.example)
# ---------------------------------------------------------------------------

# What the user is asked to consent to. "openid profile email" is enough to
# identify someone. Add more scopes to call other Globus APIs; see
# "Call other Globus APIs" in the README.
SCOPES = "openid profile email"

# Credentials of the confidential client created by setup_env.py.
CLIENT_ID = os.environ.get("GLOBUS_CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("GLOBUS_CLIENT_SECRET", "").strip()

# Where Globus sends the user back after login. Must match a redirect URI
# registered on the client exactly.
REDIRECT_URI = os.environ.get(
    "GLOBUS_REDIRECT_URI", "http://localhost:8000/callback"
).strip()

# Optional: only allow logins from one identity provider, e.g. "nersc.gov".
IDENTITY_PROVIDER = os.environ.get("GLOBUS_IDENTITY_PROVIDER", "").strip()

# Browsers keep cookies per host, and Globus redirects to REDIRECT_HOST, so
# the app keeps the user on that host (see the before_request handler below).
REDIRECT_HOST = urlsplit(REDIRECT_URI).hostname or "localhost"

# ---------------------------------------------------------------------------
# Flask app and login storage
# ---------------------------------------------------------------------------

app = Flask(__name__)
app.config.update(
    # SECRET_KEY signs the session cookie. Set FLASK_SECRET_KEY so sessions
    # survive a restart; otherwise a random key is used and they do not.
    SECRET_KEY=os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True,  # JavaScript cannot read the cookie
    SESSION_COOKIE_SAMESITE="Lax",
)

# Each login is kept in memory, keyed by a random id stored in the session
# cookie (the claims can be bigger than a cookie may hold):
#
#     logins[claims_id] = {
#         "claims": {...},  # what / displays
#         "tokens": {...},  # access token(s) for Globus APIs, by resource server
#     }
#
# Memory-only storage means a restart signs everyone out. For anything real,
# replace this dict with a database (or store small claims in the session).
logins = {}

# ---------------------------------------------------------------------------
# The one HTML page this demo renders
# ---------------------------------------------------------------------------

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
    <p>
      <a href="{{ url_for('private') }}">Members-only example page</a> &middot;
      <a href="{{ url_for('logout') }}">Log out</a>
    </p>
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

# Startup banner. The secret itself is never printed.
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


# ---------------------------------------------------------------------------
# Helpers your own routes will use
# ---------------------------------------------------------------------------

def current_login():
    """The logged-in user's record ({"claims": ..., "tokens": ...}), or None."""
    return logins.get(session.get("claims_id"))


def current_claims():
    """The logged-in user's Globus claims (a dict), or None if signed out.

    Keys include ``sub`` (a stable identity id), ``preferred_username``,
    ``email``, and ``identity_provider``.
    """
    login = current_login()
    return login["claims"] if login else None


def current_token(resource_server="auth.globus.org"):
    """An access token for calling Globus APIs, or None if signed out.

    The default is the token for Globus Auth itself. If you request more
    scopes (see the README), pass the API's resource server instead, e.g.
    ``current_token("transfer.api.globus.org")``.
    """
    login = current_login()
    if login is None:
        return None
    return login["tokens"].get(resource_server, {}).get("access_token")


def login_required(view):
    """Make a page members-only: signed-out visitors are sent to Globus.

    After signing in they come back to the page they wanted. Usage:

        @app.get("/members")
        @login_required
        def members():
            claims = current_claims()
            return f"Hello, {claims['preferred_username']}!"
    """

    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if current_claims() is None:
            # Remember where the user was heading so /callback can send them
            # back here after the login completes.
            session["next_path"] = request.path
            logger.info("Login required; redirecting to /login (from %s)", request.path)
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


def display_name(claims):
    """Pick the friendliest available name from a claims dict."""
    return claims.get("preferred_username") or claims.get("email") or claims.get("sub")


def configured():
    """True when the Globus client credentials are present."""
    return bool(CLIENT_ID and CLIENT_SECRET)


def load_app_client():
    """Build the SDK client that performs the OAuth flow for this app.

    A "confidential" client is a server-side app that keeps a secret. Token
    exchanges happen server to server; the secret never reaches the browser.
    """
    return globus_sdk.ConfidentialAppAuthClient(
        CLIENT_ID,
        CLIENT_SECRET,
        app_name="globus-oauth-app",
    )


def format_claim(value):
    """Render one claim value as text for the table."""
    if isinstance(value, (dict, list)):
        return json.dumps(value, indent=2, sort_keys=True)
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return ""
    return str(value)


def render_page(**overrides):
    """Render the page with the given template variables."""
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


# ---------------------------------------------------------------------------
# Request logging and host handling
# ---------------------------------------------------------------------------

@app.before_request
def log_request():
    """Log every request. OAuth values in the query string are redacted."""
    logger.info("--> %s %s (host=%s)", request.method, request.path, request.host)
    if request.args:
        safe_args = {
            key: "<redacted>" if key in {"code", "state"} else value
            for key, value in request.args.items()
        }
        logger.debug("Query parameters: %s", safe_args)


@app.after_request
def log_response(response):
    logger.info("<-- %s %s %s", request.method, request.path, response.status_code)
    return response


@app.before_request
def use_redirect_uri_host():
    """Keep the user on REDIRECT_HOST so the session cookie survives login.

    Globus sends the user back to REDIRECT_URI's host (e.g. localhost). If
    they opened the app on 127.0.0.1 instead, their cookie would not be
    visible on the callback host and the state check would fail. Redirecting
    up front avoids that whole class of problem.
    """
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


# ---------------------------------------------------------------------------
# The OAuth flow: /login, /callback, /logout
# ---------------------------------------------------------------------------

@app.get("/login")
def login():
    """Step 1: send the browser to Globus to sign in."""
    logger.info("Login flow started")
    if not configured():
        logger.error(
            "Cannot start login: GLOBUS_CLIENT_ID or GLOBUS_CLIENT_SECRET is missing"
        )
        return (
            render_page(error="GLOBUS_CLIENT_ID and GLOBUS_CLIENT_SECRET must be set."),
            500,
        )

    # A random "state" value ties this login attempt to this browser session.
    # Globus echoes it back at /callback, and we compare before doing anything
    # else, which prevents forged logins (login CSRF).
    state = secrets.token_urlsafe(32)
    session["oauth_state"] = state

    # Ask the SDK for the authorize URL and send the user to it.
    client = load_app_client()
    client.oauth2_start_flow(
        redirect_uri=REDIRECT_URI,
        requested_scopes=SCOPES,
        state=state,
    )
    if IDENTITY_PROVIDER:
        # Ask Globus to make the user authenticate with this domain.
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
    """Step 2: Globus sends the user back here; finish the login."""
    logger.info("OAuth callback received")

    # On success Globus redirects here with ?code=...&state=...; on failure
    # (for example the user cancelled) it redirects with ?error=... instead.
    error = request.args.get("error")
    if error:
        description = request.args.get("error_description") or error
        logger.warning("Globus returned an OAuth error: %s", description)
        return render_page(error=f"Globus returned an error: {description}"), 400

    # Check the state before spending the code. compare_digest avoids leaking
    # timing information.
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
        # Recreate the flow with the same parameters, then trade the one-time
        # code for tokens. This is a server-to-server call: the client secret
        # and the code never touch the browser.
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

        # This app only talks to Globus Auth, so use its token for userinfo.
        token_data = tokens.by_resource_server.get("auth.globus.org")
        if token_data:
            access_token = token_data["access_token"]
        else:
            access_token = tokens.data["access_token"]
        logger.debug("Access token received (length=%d)", len(access_token))

        # Ask Globus Auth who the user is. All tokens are kept in the login
        # record so your own routes can call other APIs via current_token().
        logger.info("Fetching userinfo with the Globus SDK")
        started = time.monotonic()
        userinfo_client = globus_sdk.AuthClient(
            authorizer=globus_sdk.AccessTokenAuthorizer(access_token),
            app_name="globus-oauth-app",
        )
        claims = userinfo_client.userinfo().data
        logger.info("Userinfo request completed in %.2fs", time.monotonic() - started)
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

    # Remember the login for this browser: a random id goes in the session
    # cookie, and the record goes in the in-memory store.
    claims_id = secrets.token_urlsafe(24)
    logins[claims_id] = {"claims": claims, "tokens": tokens.by_resource_server}
    session["claims_id"] = claims_id
    logger.info(
        "Login complete for sub=%s (session=%s..., claims=%d, store_size=%d)",
        claims.get("sub"),
        claims_id[:8],
        len(claims),
        len(logins),
    )

    # Send the user to the page they originally wanted (saved by
    # login_required), or to the home page. Only allow paths within this app.
    next_path = session.pop("next_path", None)
    if not next_path or not next_path.startswith("/") or next_path.startswith("//"):
        next_path = url_for("index")
    return redirect(next_path)


@app.get("/logout")
def logout():
    """Forget the login for this browser. Globus itself is not signed out."""
    claims_id = session.get("claims_id")
    removed = logins.pop(claims_id, None) is not None
    session.clear()
    logger.info(
        "Logout complete (session=%s, claims_removed=%s, store_size=%d)",
        f"{claims_id[:8]}..." if claims_id else "<none>",
        removed,
        len(logins),
    )
    return redirect(url_for("index"))


# ---------------------------------------------------------------------------
# Demo pages -- replace these with the pages of your own app
# ---------------------------------------------------------------------------

@app.get("/")
def index():
    """Show the user's claims, or a login link when signed out."""
    claims_id = session.get("claims_id")
    claims = current_claims()
    logger.info(
        "Index requested (session=%s, logged_in=%s)",
        f"{claims_id[:8]}..." if claims_id else "<none>",
        bool(claims),
    )

    if claims:
        logger.debug(
            "Rendering claims for sub=%s (keys=%s)",
            claims.get("sub"),
            sorted(claims.keys()),
        )
        rows = [(key, format_claim(value)) for key, value in sorted(claims.items())]
        return render_page(claims=rows, display_name=display_name(claims))
    return render_page()


@app.get("/private")
@login_required
def private():
    """An example members-only page. Copy this pattern for your own pages."""
    name = display_name(current_claims())
    return (
        "<!doctype html><html><body style=\"font-family: sans-serif\">"
        "<h1>Members only</h1>"
        f"<p>Hello, {escape(name)}! Only logged-in users can see this page.</p>"
        f"<p><a href=\"{url_for('index')}\">Back to the claims table</a></p>"
        "</body></html>"
    )


if __name__ == "__main__":
    # Flask's built-in server is fine for a demo. For anything real, run a
    # production WSGI server behind HTTPS (see the README).
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    logger.info("Starting Flask development server on http://%s:%s", host, port)
    app.run(host=host, port=port)
