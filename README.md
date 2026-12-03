# GitHub OAuth app

> **TL;DR** — Run `./startup.sh`, click through one GitHub page, and open
> http://localhost:8000 to see your GitHub profile in a table. Setup creates
> the GitHub App, client ID, and secret for you; no clicking around the
> developer console. To make pages members-only, add `@login_required` to the
> route (see "Adapt it to your app" below).

It is meant to be copied: the OAuth flow in `app.py` is generic, and the demo
pages at the bottom are where you add your own. The app talks to GitHub's
documented OAuth and REST endpoints with plain `requests`. The project uses
Python 3.13 and uv.

## Run it locally

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) if you do
not have it, then run:

```sh
./startup.sh
```

The first run installs the dependencies, serves a small local setup page, and
opens your browser. The page forwards you to github.com with the app
registration form already filled in: click **Create GitHub App**, and GitHub
sends a one-time code back to the setup script, which trades it for the app's
client ID and secret and writes `.env`. The app starts when setup finishes.
Open http://localhost:8000.

You do not need to click through the GitHub developer console. The browser is
only used for that one visit to github.com (log in to GitHub there if asked,
then return to the setup page).

No uv on the machine? The script falls back to a regular virtual environment:
it creates `.venv` with `python3` (3.13 or newer must already be installed)
and installs the dependencies from `requirements.txt`.

To change the saved configuration later, pass setup options directly (this
updates `.env` and, where possible, the app on GitHub):

```sh
# Switch the app's callback URL, e.g. when moving to a server
./startup.sh --redirect-uri https://your.server/callback

# Restrict logins to members of a GitHub organization
./startup.sh --org my-org

# Show how to make a new client secret
./startup.sh --rotate-secret

# Start over with a brand-new app
./startup.sh --reconfigure
```

You can also run the steps yourself:

```sh
uv sync
uv run python setup_env.py
uv run python app.py
```

## What the setup script creates

`setup_env.py` uses GitHub's [app manifest
flow](https://docs.github.com/en/apps/sharing-github-apps/registering-a-github-app-from-a-manifest).
It works in this order:

1. Serve a local page that hands GitHub a pre-filled registration form
   (callback URL `http://localhost:8000/callback`, no permissions, webhooks
   off — the form points the webhook field at a public placeholder, since
   GitHub rejects `localhost` there even for disabled webhooks).
2. Receive the one-time code after you click **Create GitHub App**, and trade
   it for the new app's client ID, client secret, and private key.
3. Save everything in `.env`, including the private key (base64-encoded), so
   later runs can manage the app through the GitHub API.

Running setup again reuses the saved app. Useful options:

```sh
# Register and use a different callback URL, e.g. when moving to a server
uv run python setup_env.py --redirect-uri https://example.org/callback

# Restrict logins to one organization
uv run python setup_env.py --org my-org

# Use another name for the app
uv run python setup_env.py --app-name "My Login App"

# Use a different port for the local setup page
uv run python setup_env.py --setup-port 9000
```

If you already have an app of your own — a classic OAuth App from
[github.com/settings/developers](https://github.com/settings/developers) works
too — skip the browser flow:

```sh
uv run python setup_env.py --client-id CLIENT_ID --client-secret SECRET
```

GitHub's API cannot create a new client secret, so `--rotate-secret` prints
the manual steps instead.

## Limit access to one organization

Some sites only want members of one GitHub organization. Pass it on the first
run:

```sh
./startup.sh --org my-org
```

Or apply it to an existing setup:

```sh
uv run python setup_env.py --org my-org
```

You can also set `GITHUB_ORG=my-org` in `.env`. The app checks `/user/orgs`
after login and refuses anyone who is not a member. Note that GitHub only
lists memberships that are public or otherwise visible to the token: members
of private organizations may need to make their membership public (your
profile → organizations → publicize) for the check to pass.

## Adapt it to your app

Copy the directory, keep the OAuth flow, and replace the demo pages at the
bottom of `app.py`. Two helpers do most of the work:

- `@login_required` — decorate a route to send signed-out visitors to GitHub.
  After signing in, they return to the page they originally wanted.
- `current_user()` — the logged-in user's GitHub profile as a dict (with keys
  such as `login`, `id`, `name`, and `email`), or `None` when nobody is logged
  in.

### Only show a page to logged-in users

`/private` in `app.py` is a working example:

```python
@app.get("/private")
@login_required
def private():
    user = current_user()
    return f"Hello, {user['login']}!"
```

Anyone who opens `/private` while signed out is sent to `/login` and lands
back on `/private` once they have signed in.

To gate every page by default, add a handler like this to `app.py`, below the
existing `@app.before_request` handlers:

```python
PUBLIC_PATHS = {"/", "/login", "/callback", "/logout"}

@app.before_request
def require_login_everywhere():
    if request.path not in PUBLIC_PATHS and current_user() is None:
        return redirect(url_for("login"))
```

### Show the same page to everyone, but personalize it

Use `current_user()` and decide per request:

```python
@app.get("/dashboard")
def dashboard():
    user = current_user()
    if user is None:
        return "Log in to see your dashboard. <a href='/login'>Log in</a>"
    return f"Welcome back, {user['name'] or user['login']}!"
```

### Decide exactly who is allowed in

The organization restriction above narrows logins to one organization. To
allowlist particular people, check the profile yourself:

```python
ALLOWED_LOGINS = {"octocat", "your-github-login"}

def member_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        user = current_user()
        if user is None or user.get("login") not in ALLOWED_LOGINS:
            return "You are not on the member list.", 403
        return view(*args, **kwargs)
    return wrapped
```

Tip: profiles include `id`, a stable number that survives username changes.
Use it as the key when you store per-user data.

### Call other GitHub APIs

The login already stores the user's access token. Grab it and call the API:

```python
token = current_token()
response = requests.get(
    "https://api.github.com/user/repos",
    headers=api_headers(token),
    params={"sort": "pushed"},
)
for repo in response.json():
    print(repo["full_name"])
```

The token can only do what the app was granted. For classic OAuth Apps, add
scopes at the top of `app.py` (for example `SCOPES = "read:user repo"`). For
the GitHub App created by setup, change the app's permissions on its settings
page (`https://github.com/settings/apps/SLUG`) — the
[REST API docs](https://docs.github.com/en/rest) say which permission each
endpoint needs.

### What logout does

`/logout` clears the local session and then, best effort, revokes the app's
grant on GitHub. The revocation matters: GitHub remembers which users
approved your app, and it approves the next login silently — so without it,
visiting a members-only page right after logging out signs you straight back
in and logout looks like it did nothing. After a revoked logout, the next
login shows GitHub's consent screen again. GitHub's own login (the
github.com session in the browser) is never touched. Pages are also sent
with `Cache-Control: no-store`, so the browser cannot show a members-only
page from its cache after a logout.

If you would rather keep GitHub's silent re-login, delete the
`revoke_grant` call from the `/logout` route.

### Change these before sharing or deploying

- Set `FLASK_SECRET_KEY`
  (`python -c "import secrets; print(secrets.token_hex(32))"`). Without it,
  sessions reset every time the app restarts.
- Run a real WSGI server instead of Flask's development server, for example
  `uv run --with gunicorn gunicorn -w 2 -b 0.0.0.0:8000 app:app`.
- Serve over HTTPS, register the `https://` callback on your GitHub app, and
  set `GITHUB_REDIRECT_URI` to match.
- Logins are kept in the in-memory `logins` dict, so they vanish on restart
  and are not shared between processes. Persist it to a database, or, for
  small profiles, store the user dict itself in the Flask session instead.

## Run it in Docker

Create `.env` first with `./startup.sh` or `uv run python setup_env.py`, then:

```sh
docker build -t github-oauth-app .
docker run --rm -p 8000:8000 --env-file .env github-oauth-app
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

This updates `.env`, adds the new URL to the app's registered callback URLs
through the GitHub API (using the private key saved in `.env`), and starts the
app. The old `localhost` callback stays registered, so you can keep testing
locally by switching `GITHUB_REDIRECT_URI` back (run the same command with the
localhost URL, or edit `.env`). Without the saved private key — for example
for a hand-made classic OAuth App — the script updates `.env` and prints the
one manual paste to make on the app's settings page.

On a headless server, create `.env` on a machine with a browser and copy it
over (with `scp` — it holds secrets):

```sh
./startup.sh           # on your laptop, with --redirect-uri set for the server
scp .env server:apps/github-oauth-app/
```

Alternatively, forward the setup port through SSH and open the setup page in
your local browser: `ssh -L 8999:localhost:8999 server`, then run setup there
and open http://localhost:8999 on your machine.

Worth knowing:

- Use an `https://` callback. GitHub only redirects to plain `http://` on
  localhost, so terminate TLS at a reverse proxy (nginx, Caddy, Traefik) or a
  load balancer and forward requests to the app.
- Users must visit the app on the same host the callback uses, so cookies and
  OAuth redirects line up. Behind a proxy the default `HOST=127.0.0.1` is
  right; exposed directly, set `HOST=0.0.0.0`.
- Run a production WSGI server rather than Flask's development server (see
  "Change these before sharing or deploying").

## Configuration

The app reads environment variables first and then `.env`.

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `GITHUB_CLIENT_ID` | Yes | | Client ID created by `setup_env.py` |
| `GITHUB_CLIENT_SECRET` | Yes | | Client secret for that app |
| `GITHUB_REDIRECT_URI` | No | `http://localhost:8000/callback` | Registered OAuth callback |
| `GITHUB_ORG` | No | | GitHub organization whose members may log in |
| `FLASK_SECRET_KEY` | No | Random at startup | Signs the session cookie |
| `HOST` | No | `127.0.0.1` | Bind address. Docker sets this to `0.0.0.0` |
| `PORT` | No | `8000` | Bind port |
| `LOG_LEVEL` | No | `INFO` | Logging verbosity: `DEBUG`, `INFO`, `WARNING`, or `ERROR` |

`.env` also stores `GITHUB_APP_NAME`, `GITHUB_APP_SLUG`, `GITHUB_APP_ID`, and
`GITHUB_APP_PRIVATE_KEY` so later setup runs can find and manage the same app
(the private key is what makes `--redirect-uri` automatic). The app itself
does not read those four values.

`.env` is ignored by git. Keep it private: it holds the client secret, the
session key, and the app's private key.

## Logging

The app logs each step of the OAuth flow to stderr: configuration, incoming
requests, the authorize redirect, state validation, the token exchange, user
info retrieval, session creation, and logout (including the grant revocation
on GitHub).

Set `LOG_LEVEL=DEBUG` for more detail, including profile keys and request
parameters. Authorization codes, OAuth state values, access tokens, and client
secrets are never written to the logs.

```sh
LOG_LEVEL=DEBUG ./startup.sh
```
