# Globus OAuth app

A small Flask app that logs users in with Globus Auth and shows the claims
returned by Globus in a table. The app and the setup script both use the Globus
SDK. The project uses Python 3.13 and uv.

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

To change the saved configuration later:

```sh
./startup.sh --reconfigure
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

# Use a different redirect URI
uv run python setup_env.py --redirect-uri https://example.org/callback

# Log in without a local browser, for example over SSH
uv run python setup_env.py --login-flow command-line
```

The setup login uses the Globus SDK tutorial client by default. To use your own
native client for that login, set `GLOBUS_SETUP_CLIENT_ID` or pass
`--setup-client-id`.

If you already have a client ID and secret, skip the SDK and enter them:

```sh
uv run python setup_env.py --manual
```

You can also pass `--client-id` and `--client-secret` directly.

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

This is a demo, not a production deployment. Claims are kept in memory, so a
restart clears logged-in sessions. Use HTTPS and a production WSGI server if
you expose it beyond your machine.