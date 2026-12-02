# Globus OAuth app

A small Flask app that logs users in with Globus Auth and shows the claims
returned by Globus in a table. It uses Python 3.13 and uv.

## Run it locally

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) if you do
not have it, then run:

```sh
./startup.sh
```

The first run installs Python 3.13 and the dependencies, asks for a Globus
client ID and secret, writes `.env`, and starts the app. Open
http://localhost:8000 afterward.

To change the saved credentials later:

```sh
./startup.sh --reconfigure
```

You can also run the steps yourself:

```sh
uv sync
uv run python setup_env.py
uv run python app.py
```

## Set up the Globus client

The setup script opens the
[Globus developer console](https://app.globus.org/settings/developers) for you.
In that console:

1. Create or select a project.
2. Add a confidential client.
3. Add `http://localhost:8000/callback` as a redirect URI.
4. Copy the client ID and create a client secret.

The app requests the `openid profile email` scopes. The redirect URI in `.env`
must match the one registered in Globus exactly.

## Limit access to one identity provider

Some sites only want users who log in through a particular provider, such as
NERSC. Pass the provider domain to the setup script:

```sh
uv run python setup_env.py --force --identity-provider nersc.gov
```

Or set `GLOBUS_IDENTITY_PROVIDER=nersc.gov` in `.env`. The app adds this value
as Globus's `session_required_single_domain` parameter, so users must
authenticate with an identity from that domain.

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
| `GLOBUS_CLIENT_ID` | Yes | | Client ID from the Globus developer console |
| `GLOBUS_CLIENT_SECRET` | Yes | | Client secret for that client |
| `GLOBUS_REDIRECT_URI` | No | `http://localhost:8000/callback` | Registered OAuth callback |
| `GLOBUS_IDENTITY_PROVIDER` | No | | Domain required at login, such as `nersc.gov` |
| `FLASK_SECRET_KEY` | No | Random at startup | Signs the session cookie |
| `HOST` | No | `127.0.0.1` | Bind address. Docker sets this to `0.0.0.0` |
| `PORT` | No | `8000` | Bind port |

`.env` is ignored by git. Keep the client secret private.

This is a demo, not a production deployment. Claims are kept in memory, so a
restart clears logged-in sessions. Use HTTPS and a production WSGI server if
you expose it beyond your machine.