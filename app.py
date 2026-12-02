"""A small Flask app that logs in with Globus Auth and shows the user's claims."""

import json
import os
import secrets
from urllib.parse import urlencode, urlsplit, urlunsplit

import requests
from dotenv import load_dotenv
from flask import Flask, redirect, render_template_string, request, session, url_for

load_dotenv()

AUTHORIZE_URL = "https://auth.globus.org/v2/oauth2/authorize"
TOKEN_URL = "https://auth.globus.org/v2/oauth2/token"
USERINFO_URL = "https://auth.globus.org/v2/oauth2/userinfo"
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


def configured():
    return bool(CLIENT_ID and CLIENT_SECRET)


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
    return render_template_string(PAGE, **context)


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
        return redirect(urlunsplit((parts.scheme, netloc, parts.path, parts.query, "")))
    return None


@app.get("/")
def index():
    claims = claims_store.get(session.get("claims_id"))
    display_name = None
    if claims:
        display_name = (
            claims.get("preferred_username")
            or claims.get("email")
            or claims.get("sub")
        )
        claims = [(key, format_claim(value)) for key, value in sorted(claims.items())]
    return render_page(claims=claims, display_name=display_name)


@app.get("/login")
def login():
    if not configured():
        return render_page(error="GLOBUS_CLIENT_ID and GLOBUS_CLIENT_SECRET must be set."), 500

    state = secrets.token_urlsafe(32)
    session["oauth_state"] = state
    params = {
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": SCOPES,
        "state": state,
    }
    if IDENTITY_PROVIDER:
        params["session_required_single_domain"] = IDENTITY_PROVIDER
    return redirect(f"{AUTHORIZE_URL}?{urlencode(params)}")


@app.get("/callback")
def callback():
    error = request.args.get("error")
    if error:
        description = request.args.get("error_description") or error
        return render_page(error=f"Globus returned an error: {description}"), 400

    state = request.args.get("state", "")
    expected_state = session.pop("oauth_state", "")
    if not state or not expected_state or not secrets.compare_digest(state, expected_state):
        return render_page(error="The OAuth state did not match. Start the login again."), 400

    code = request.args.get("code")
    if not code:
        return render_page(error="Globus did not return an authorization code."), 400

    try:
        token_response = requests.post(
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": REDIRECT_URI,
            },
            auth=(CLIENT_ID, CLIENT_SECRET),
            timeout=30,
        )
        token_response.raise_for_status()
        access_token = token_response.json()["access_token"]

        userinfo_response = requests.get(
            USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=30,
        )
        userinfo_response.raise_for_status()
        claims = userinfo_response.json()
    except requests.HTTPError as exc:
        detail = exc.response.text if exc.response is not None else str(exc)
        return render_page(error=f"Globus request failed: {detail}"), 502
    except (requests.RequestException, ValueError, KeyError) as exc:
        return render_page(error=f"Could not complete the Globus login: {exc}"), 502

    claims_id = secrets.token_urlsafe(24)
    claims_store[claims_id] = claims
    session["claims_id"] = claims_id
    return redirect(url_for("index"))


@app.get("/logout")
def logout():
    claims_store.pop(session.get("claims_id"), None)
    session.clear()
    return redirect(url_for("index"))


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    app.run(host=host, port=port)
