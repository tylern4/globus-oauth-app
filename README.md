# Globus OAuth app

> **TL;DR** — Run `./startup.sh`, follow the browser login, and open
> http://localhost:8000 to see your Globus claims in a table. Setup creates the
> Globus project, client, and secret for you; no clicking around the developer
> console. To make pages members-only, add `@login_required` to the route
> (see "Adapt it to your app" below).

It is meant to be copied: the OAuth flow in `app.py` is generic, and the demo
pages at the bottom are where you add your own. The app and the setup script
both use the Globus SDK. The project uses Python 3.13 and uv.

## Run it locally

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) if you do
not have it, then run:

```sh
./startup.sh
```

The first run installs Python 3.13 and the dependencies, then opens your browser
so you can log in to Globus. After that, the setup script uses the Globus SDK
to create a project, create a confidential client inside that project, generate
a client secret, and write `.env`. The app starts when setup finishes. Open
http://localhost:8000.

You do not need to click through the Globus developer console. The browser is
only used for login and consent.

No uv on the machine? The script falls back to a regular virtual environment:
it creates `.venv` with `python3` (3.13 or newer must already be installed)
and installs the dependencies from `requirements.txt`.

To change the saved configuration later, pass setup options directly (this
reruns setup and rewrites `.env`, reusing your project, client, and secret):

```sh
# Revisit setup
./startup.sh --reconfigure

# Switch the app's callback URL, e.g. when moving to a server
./startup.sh --redirect-uri https://your.server/callback

# Make a new client secret
./startup.sh --rotate-secret
```

You can also run the steps yourself:

```sh
uv sync
uv run python setup_env.py
uv run python app.py
```

## What the setup script creates

`setup_env.py` uses the Globus SDK's `manage_projects` scope. It works in this
order:

1. Find or create a project. The default name is `Globus OAuth App`.
2. Find or create a confidential client in that project. The default name is
   `globus-oauth-app`.
3. Add `http://localhost:8000/callback` to the client's redirect URIs.
4. Create a client secret and save it in `.env`.

Running setup again reuses the saved project, client, and secret. Use
`--rotate-secret` to generate a new secret.

Useful options:

```sh
# Use a different project or client name
uv run python setup_env.py --project-name "My Project" --client-name "My App"

# Use an existing project
uv run python setup_env.py --project-id PROJECT_UUID

# Register and use a different callback URL, e.g. when moving to a server
uv run python setup_env.py --redirect-uri https://example.org/callback

# Log in without a local browser, for example over SSH
uv run python setup_env.py --login-flow command-line
```

The setup login uses the Globus SDK tutorial client by default. To use your own
native client for that login instead, set `GLOBUS_SETUP_CLIENT_ID`.

If you already have a client ID and secret, skip the SDK entirely:

```sh
uv run python setup_env.py --client-id CLIENT_ID --client-secret SECRET
```

## Limit access to one identity provider

Some sites only want users who log in through a particular provider, such as
NERSC. Pass the provider domain on the first run:

```sh
./startup.sh --identity-provider nersc.gov
```

Or apply it to an existing setup:

```sh
uv run python setup_env.py --force --identity-provider nersc.gov
```

You can also set `GLOBUS_IDENTITY_PROVIDER=nersc.gov` in `.env`. The app adds
this value as Globus's `session_required_single_domain` parameter, so users
must authenticate with an identity from that domain.

## Adapt it to your app

Copy the directory, keep the OAuth flow, and replace the demo pages at the
bottom of `app.py`. Two helpers do most of the work:

- `@login_required` — decorate a route to send signed-out visitors to Globus.
  After signing in, they return to the page they originally wanted.
- `current_claims()` — the logged-in user's claims as a dict (with keys such
  as `sub`, `preferred_username`, `email`, and `identity_provider`), or `None`
  when nobody is logged in.

### Only show a page to logged-in users

`/private` in `app.py` is a working example:

```python
@app.get("/private")
@login_required
def private():
    claims = current_claims()
    return f"Hello, {claims['preferred_username']}!"
```

Anyone who opens `/private` while signed out is sent to `/login` and lands
back on `/private` once they have signed in.

To gate every page by default, add a handler like this to `app.py`, below the
existing `@app.before_request` handlers:

```python
PUBLIC_PATHS = {"/", "/login", "/callback", "/logout"}

@app.before_request
def require_login_everywhere():
    if request.path not in PUBLIC_PATHS and current_claims() is None:
        return redirect(url_for("login"))
```

### Show the same page to everyone, but personalize it

Use `current_claims()` and decide per request:

```python
@app.get("/dashboard")
def dashboard():
    claims = current_claims()
    if claims is None:
        return "Log in to see your dashboard. <a href='/login'>Log in</a>"
    return f"Welcome back, {claims['preferred_username']}!"
```

### Decide exactly who is allowed in

The identity-provider restriction above narrows logins to one organization.
To allowlist particular people, check the claims yourself:

```python
ALLOWED_USERS = {"you@lbl.gov", "colleague@nersc.gov"}

def member_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        claims = current_claims()
        if claims is None or claims.get("preferred_username") not in ALLOWED_USERS:
            return "You are not on the member list.", 403
        return view(*args, **kwargs)
    return wrapped
```

Tip: claims include `sub`, a stable id for the person's Globus identity. Use
it as the key when you store per-user data.

### Call other Globus APIs

Add the scopes you need at the top of `app.py`, for example Globus Transfer:

```python
SCOPES = (
    "openid profile email "
    "urn:globus:auth:scope:transfer.api.globus.org:all"
)
```

The app keeps every token Globus issues, keyed by the API it belongs to. Grab
the one you need and hand it to the SDK:

```python
token = current_token("transfer.api.globus.org")
transfer = globus_sdk.TransferClient(
    authorizer=globus_sdk.AccessTokenAuthorizer(token)
)
for endpoint in transfer.endpoint_search("NERSC"):
    print(endpoint["display_name"])
```

The [Globus SDK examples](https://globus-sdk-python.readthedocs.io/en/stable/examples/)
show the same pattern for Transfer, Groups, Flows, and more.

### Change these before sharing or deploying

- Set `FLASK_SECRET_KEY`
  (`python -c "import secrets; print(secrets.token_hex(32))"`). Without it,
  sessions reset every time the app restarts.
- Run a real WSGI server instead of Flask's development server, for example
  `uv run --with gunicorn gunicorn -w 2 -b 0.0.0.0:8000 app:app`.
- Serve over HTTPS, register the `https://` callback on your Globus client,
  and set `GLOBUS_REDIRECT_URI` to match.
- Logins are kept in the in-memory `logins` dict, so they vanish on restart
  and are not shared between processes. Persist it to a database, or, for
  small claims, store the claims dict itself in the Flask session instead.

## Run it in Docker

Create `.env` first with `./startup.sh` or `uv run python setup_env.py`, then:

```sh
docker build -t globus-oauth-app .
docker run --rm -p 8000:8000 --env-file .env globus-oauth-app
```

Or use Compose:

```sh
docker compose up --build
```

The container listens on port 8000. The redirect URI stays
`http://localhost:8000/callback`, which is where your browser reaches the
published port.

## Move it to a server

The callback URL is the only thing tying the app to localhost. To move it,
register and use the server's URL:

```sh
./startup.sh --redirect-uri https://your.server/callback
```

This reuses the same Globus project and client, adds the new URL to the
client's registered redirect URIs, writes `.env`, and starts the app. The old
`localhost` callback stays registered, so you can keep testing locally by
switching `GLOBUS_REDIRECT_URI` back (run the same command with the localhost
URL, or edit `.env`).

On a headless server, log in from a browser on another machine:

```sh
./startup.sh --login-flow command-line --redirect-uri https://your.server/callback
```

Worth knowing:

- Use an `https://` callback. Globus only redirects to plain `http://` on
  localhost, so terminate TLS at a reverse proxy (nginx, Caddy, Traefik) or a
  load balancer and forward requests to the app.
- Users must visit the app on the same host the callback uses, so cookies and
  OAuth redirects line up. Behind a proxy the default `HOST=127.0.0.1` is
  right; exposed directly, set `HOST=0.0.0.0`.
- Copying your working `.env` to the server (with `scp`, it holds a secret)
  keeps the same client secret and `FLASK_SECRET_KEY`. Otherwise the first
  setup run there creates a new secret; the old one keeps working until you
  remove it in the Globus developer console.
- Run a production WSGI server rather than Flask's development server (see
  "Change these before sharing or deploying").

## Configuration

The app reads environment variables first and then `.env`.

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `GLOBUS_CLIENT_ID` | Yes | | Client ID created by `setup_env.py` |
| `GLOBUS_CLIENT_SECRET` | Yes | | Client secret for that client |
| `GLOBUS_REDIRECT_URI` | No | `http://localhost:8000/callback` | Registered OAuth callback |
| `GLOBUS_IDENTITY_PROVIDER` | No | | Domain required at login, such as `nersc.gov` |
| `FLASK_SECRET_KEY` | No | Random at startup | Signs the session cookie |
| `HOST` | No | `127.0.0.1` | Bind address. Docker sets this to `0.0.0.0` |
| `PORT` | No | `8000` | Bind port |
| `LOG_LEVEL` | No | `INFO` | Logging verbosity: `DEBUG`, `INFO`, `WARNING`, or `ERROR` |

## Logging

The app logs each step of the OAuth flow to stderr: configuration, incoming
requests, the authorize redirect, state validation, the token exchange,
userinfo retrieval, session creation, and logout.

Set `LOG_LEVEL=DEBUG` for more detail, including claim keys and request
parameters. Authorization codes, OAuth state values, access tokens, and client
secrets are never written to the logs. The SDK's own logger stays at WARNING
because its debug output includes the full OAuth state.

```sh
LOG_LEVEL=DEBUG ./startup.sh
```

`.env` also stores `GLOBUS_PROJECT_ID`, `GLOBUS_PROJECT_NAME`, and
`GLOBUS_CLIENT_NAME` so later setup runs can find the same resources. The app
ignores those three values.

`.env` is ignored by git. Keep the client secret private.