"""A tiny Flask app that logs users in with GitHub and shows their info.

Everything is in this one file so it is easy to copy and adapt. The flow:

1. ``/login``    sends the browser to GitHub to sign in.
2. ``/callback`` is where GitHub sends the user back. It checks the ``state``
   parameter, trades the one-time ``code`` for an access token, and fetches
   the user's profile from the GitHub API.
3. ``/``         shows the profile in a table, or a login link when signed out.
4. ``/private``  is an example page only logged-in users can see.

To protect pages in your own app you only need the ``login_required``
decorator and the ``current_user()`` helper below. The README's
"Adapt it to your app" section has ready-made recipes.

The OAuth calls are plain HTTPS requests to GitHub's documented endpoints:

- authorize: https://github.com/login/oauth/authorize
- token:     https://github.com/login/oauth/access_token
- user:      https://api.github.com/user
"""

import functools
import json
import logging
import os
import secrets
import time
from urllib.parse import urlencode, urlsplit, urlunsplit

import requests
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
logger = logging.getLogger("github_oauth_app")

# ---------------------------------------------------------------------------
# Configuration -- from the environment or .env (see .env.example)
# ---------------------------------------------------------------------------

# What plain OAuth Apps ask the user to consent to. GitHub Apps ignore this
# (their access is defined by the app's permissions); "read:user" identifies
# someone. See "Adapt it to your app" in the README for more scopes.
SCOPES = "read:user"

# Credentials of the OAuth app or GitHub App created by setup_env.py.
CLIENT_ID = os.environ.get("GITHUB_CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("GITHUB_CLIENT_SECRET", "").strip()

# Where GitHub sends the user back after login. Must match a callback URL
# registered on the app.
REDIRECT_URI = os.environ.get(
    "GITHUB_REDIRECT_URI", "http://localhost:8000/callback"
).strip()

# Optional: only allow members of one GitHub organization, e.g. "lbl-sis".
GITHUB_ORG = os.environ.get("GITHUB_ORG", "").strip()

# Browsers keep cookies per host, and GitHub redirects to REDIRECT_HOST, so
# the app keeps the user on that host (see the before_request handler below).
REDIRECT_HOST = urlsplit(REDIRECT_URI).hostname or "localhost"

# GitHub's OAuth and API endpoints.
AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"
USER_URL = "https://api.github.com/user"
USER_ORGS_URL = "https://api.github.com/user/orgs"
# Used at logout to revoke the app's grant, so GitHub does not silently
# re-approve the next login.
REVOKE_GRANT_URL = "https://api.github.com/applications/{client_id}/grant"
REQUEST_TIMEOUT = 30  # seconds, for every call to GitHub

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
# cookie (the user info can be bigger than a cookie may hold):
#
#     logins[claims_id] = {"user": {...}, "access_token": "..."}
#
# The user info is what / displays; the access token can be reused to call
# the GitHub API. Memory-only storage means a restart signs everyone out.
# For anything real, replace this dict with a database.
logins = {}

# ---------------------------------------------------------------------------
# The one HTML page this demo renders
# ---------------------------------------------------------------------------

PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>GitHub login</title>
  <style>
    body { font-family: sans-serif; max-width: 60rem; margin: 2rem auto; padding: 0 1rem; }
    table { border-collapse: collapse; width: 100%; margin-top: 1rem; }
    th, td { border: 1px solid #ccc; padding: 0.5rem; text-align: left; vertical-align: top; }
    th { width: 18rem; }
    td { white-space: pre-wrap; overflow-wrap: anywhere; font-family: monospace; }
    .error { color: #8b0000; }
    .avatar { width: 3rem; height: 3rem; border-radius: 50%; vertical-align: middle; }
  </style>
</head>
<body>
  <h1>GitHub login</h1>
  {% if error %}
    <p class="error">{{ error }}</p>
    <p><a href="{{ url_for('index') }}">Back to the start</a></p>
  {% elif user %}
    <p>
      {% if avatar_url %}<img class="avatar" src="{{ avatar_url }}" alt=""> {% endif %}
      Logged in as <strong>{{ display_name }}</strong>.
    </p>
    <table>
      <tbody>
        {% for key, value in user %}
          <tr><th>{{ key }}</th><td>{{ value }}</td></tr>
        {% endfor %}
      </tbody>
    </table>
    <p>
      <a href="{{ url_for('private') }}">Members-only example page</a> &middot;
      <a href="{{ url_for('logout') }}">Log out</a>
    </p>
  {% elif not configured %}
    <p>This app has no GitHub OAuth app configured.</p>
    <p>Run <code>python setup_env.py</code> or <code>./startup.sh</code>, then restart the app.</p>
  {% else %}
    <p><a href="{{ url_for('login') }}">Log in with GitHub</a></p>
    {% if github_org %}
      <p>Login is restricted to members of the <strong>{{ github_org }}</strong> organization.</p>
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
logger.info("  organization restriction: %s", GITHUB_ORG or "<none>")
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
    """The logged-in user's record ({"user": ..., "access_token": ...}), or None."""
    return logins.get(session.get("claims_id"))


def current_user():
    """The logged-in user's GitHub profile (a dict), or None if signed out.

    Keys include ``login`` (the username), ``id`` (a stable numeric id), and,
    when public on the profile, ``name`` and ``email``.
    """
    login = current_login()
    return login["user"] if login else None


def current_token():
    """The user's GitHub access token, or None if signed out.

    Use it to call the GitHub API on behalf of the user, e.g.
    ``requests.get("https://api.github.com/user/repos", headers=...)``.
    """
    login = current_login()
    return login["access_token"] if login else None


def login_required(view):
    """Make a page members-only: signed-out visitors are sent to GitHub.

    After signing in they come back to the page they wanted. Usage:

        @app.get("/members")
        @login_required
        def members():
            user = current_user()
            return f"Hello, {user['login']}!"
    """

    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if current_user() is None:
            # Remember where the user was heading so /callback can send them
            # back here after the login completes.
            session["next_path"] = request.path
            logger.info("Login required; redirecting to /login (from %s)", request.path)
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


def display_name(user):
    """Pick the friendliest available name from a GitHub profile."""
    return user.get("name") or user.get("login") or str(user.get("id"))


def configured():
    """True when the GitHub app credentials are present."""
    return bool(CLIENT_ID and CLIENT_SECRET)


def format_value(value):
    """Render one profile field as text for the table."""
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
        "user": None,
        "configured": configured(),
        "display_name": None,
        "avatar_url": None,
        "error": None,
        "github_org": GITHUB_ORG,
    }
    context.update(overrides)
    logger.debug(
        "Rendering page (has_user=%s, has_error=%s)",
        bool(context["user"]),
        bool(context["error"]),
    )
    return render_template_string(PAGE, **context)


def api_headers(access_token):
    """Headers for GitHub REST API calls with a user access token."""
    return {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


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


@app.after_request
def no_store(response):
    """Pages must be re-fetched: a members-only page must not survive a
    logout in the browser's cache."""
    response.headers["Cache-Control"] = "no-store"
    return response


@app.before_request
def use_redirect_uri_host():
    """Keep the user on REDIRECT_HOST so the session cookie survives login.

    GitHub sends the user back to REDIRECT_URI's host (e.g. localhost). If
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
    """Step 1: send the browser to GitHub to sign in."""
    logger.info("Login flow started")
    if not configured():
        logger.error(
            "Cannot start login: GITHUB_CLIENT_ID or GITHUB_CLIENT_SECRET is missing"
        )
        return (
            render_page(error="GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET must be set."),
            500,
        )

    # A random "state" value ties this login attempt to this browser session.
    # GitHub echoes it back at /callback, and we compare before doing anything
    # else, which prevents forged logins (login CSRF).
    state = secrets.token_urlsafe(32)
    session["oauth_state"] = state

    # Ask GitHub to authorize the user and send them back to us.
    params = {
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPES,
        "state": state,
    }
    authorize_url = f"{AUTHORIZE_URL}?{urlencode(params)}"

    logger.info(
        "Redirecting to GitHub authorize (client_id=%s, redirect_uri=%s, "
        "scope=%s, organization=%s)",
        CLIENT_ID,
        REDIRECT_URI,
        SCOPES,
        GITHUB_ORG or "<none>",
    )
    return redirect(authorize_url)


@app.get("/callback")
def callback():
    """Step 2: GitHub sends the user back here; finish the login."""
    logger.info("OAuth callback received")

    # On success GitHub redirects here with ?code=...&state=...; on failure
    # (for example the user cancelled) it redirects with ?error=... instead.
    error = request.args.get("error")
    if error:
        description = request.args.get("error_description") or error
        logger.warning("GitHub returned an OAuth error: %s", description)
        return render_page(error=f"GitHub returned an error: {description}"), 400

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
        or not secrets.compare_digest(state.encode(), expected_state.encode())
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
        return render_page(error="GitHub did not return an authorization code."), 400
    logger.debug("Authorization code received (length=%d)", len(code))

    try:
        # Trade the one-time code for an access token. This is a
        # server-to-server call: the client secret and the code never touch
        # the browser.
        logger.info("Exchanging authorization code with GitHub")
        started = time.monotonic()
        token_response = requests.post(
            TOKEN_URL,
            data={
                "client_id": CLIENT_ID,
                "client_secret": CLIENT_SECRET,
                "code": code,
                "redirect_uri": REDIRECT_URI,
            },
            headers={"Accept": "application/json"},
            timeout=REQUEST_TIMEOUT,
        )
        logger.info(
            "Token exchange completed in %.2fs (HTTP %s)",
            time.monotonic() - started,
            token_response.status_code,
        )
        token_response.raise_for_status()
        token_data = token_response.json()
        if "error" in token_data or "access_token" not in token_data:
            logger.error(
                "Token exchange failed (error=%s)",
                token_data.get("error", "<unknown>"),
            )
            return (
                render_page(
                    error="GitHub refused the login. Start the login again."
                ),
                502,
            )
        access_token = token_data["access_token"]
        logger.debug("Access token received (length=%d)", len(access_token))

        # Ask GitHub who the user is.
        logger.info("Fetching user info from the GitHub API")
        started = time.monotonic()
        user_response = requests.get(
            USER_URL, headers=api_headers(access_token), timeout=REQUEST_TIMEOUT
        )
        logger.info(
            "User info request completed in %.2fs", time.monotonic() - started
        )
        user_response.raise_for_status()
        user = user_response.json()
        logger.info(
            "User info received (login=%s, id=%s)",
            user.get("login"),
            user.get("id"),
        )
        logger.debug("User info fields: %s", sorted(user.keys()))

        # Optional organization restriction, the GitHub analog of the Globus
        # identity-provider restriction. Note: /user/orgs only lists
        # memberships that are public or otherwise visible to the token.
        if GITHUB_ORG:
            orgs_response = requests.get(
                USER_ORGS_URL,
                headers=api_headers(access_token),
                timeout=REQUEST_TIMEOUT,
            )
            orgs_response.raise_for_status()
            org_logins = {org["login"] for org in orgs_response.json()}
            if GITHUB_ORG not in org_logins:
                logger.warning(
                    "Login refused: user %s is not a member of %s",
                    user.get("login"),
                    GITHUB_ORG,
                )
                return (
                    render_page(
                        error=(
                            f"Only members of the {GITHUB_ORG} organization "
                            "may log in."
                        )
                    ),
                    403,
                )
            logger.info("Organization membership confirmed: %s", GITHUB_ORG)
    except requests.RequestException as exc:
        logger.error("GitHub request failed: %s", exc)
        return render_page(error=f"GitHub request failed: {exc}"), 502
    except (KeyError, ValueError) as exc:
        logger.exception("Unexpected response from GitHub: %s", exc)
        return render_page(error=f"Could not complete the GitHub login: {exc}"), 502

    # Remember the login for this browser: a random id goes in the session
    # cookie, and the record goes in the in-memory store.
    claims_id = secrets.token_urlsafe(24)
    logins[claims_id] = {"user": user, "access_token": access_token}
    session["claims_id"] = claims_id
    logger.info(
        "Login complete for login=%s (session=%s..., store_size=%d)",
        user.get("login"),
        claims_id[:8],
        len(logins),
    )

    # Send the user to the page they originally wanted (saved by
    # login_required), or to the home page. Only allow paths within this app.
    next_path = session.pop("next_path", None)
    if not next_path or not next_path.startswith("/") or next_path.startswith("//"):
        next_path = url_for("index")
    return redirect(next_path)


def revoke_grant(access_token):
    """Revoke this app's authorization (grant) for the user.

    GitHub remembers grants: without this, the next login is approved
    silently (the user is still signed in to github.com), which makes
    logout look like it did nothing. Basic auth with the app's client ID
    and secret is required for this endpoint.
    """
    response = requests.delete(
        REVOKE_GRANT_URL.format(client_id=CLIENT_ID),
        auth=(CLIENT_ID, CLIENT_SECRET),
        json={"access_token": access_token},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()


@app.get("/logout")
def logout():
    """Forget the login for this browser and revoke the app's grant.

    GitHub itself is not signed out, but the next login shows GitHub's
    consent screen again instead of being approved silently.
    """
    login = current_login()
    access_token = (login or {}).get("access_token")
    if access_token and configured():
        try:
            started = time.monotonic()
            revoke_grant(access_token)
            logger.info(
                "Revoked the app's GitHub grant in %.2fs; "
                "the next login will ask for consent again.",
                time.monotonic() - started,
            )
        except requests.RequestException as exc:
            logger.warning(
                "Could not revoke the GitHub grant (%s); "
                "the next login may be approved without asking.",
                exc,
            )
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
    """Show the user's info, or a login link when signed out."""
    claims_id = session.get("claims_id")
    user = current_user()
    logger.info(
        "Index requested (session=%s, logged_in=%s)",
        f"{claims_id[:8]}..." if claims_id else "<none>",
        bool(user),
    )

    if user:
        logger.debug(
            "Rendering info for login=%s (fields=%s)",
            user.get("login"),
            sorted(user.keys()),
        )
        rows = [(key, format_value(value)) for key, value in sorted(user.items())]
        return render_page(
            user=rows,
            display_name=display_name(user),
            avatar_url=user.get("avatar_url"),
        )
    return render_page()


@app.get("/private")
@login_required
def private():
    """An example members-only page. Copy this pattern for your own pages."""
    name = display_name(current_user())
    return (
        "<!doctype html><html><body style=\"font-family: sans-serif\">"
        "<h1>Members only</h1>"
        f"<p>Hello, {escape(name)}! Only logged-in users can see this page.</p>"
        f"<p><a href=\"{url_for('index')}\">Back to the profile table</a></p>"
        "</body></html>"
    )


if __name__ == "__main__":
    # Flask's built-in server is fine for a demo. For anything real, run a
    # production WSGI server behind HTTPS (see the README).
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    logger.info("Starting Flask development server on http://%s:%s", host, port)
    app.run(host=host, port=port)
