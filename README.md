# Globus OAuth app (JavaScript)

> **TL;DR** — Run `./start.sh`, follow the prompts to register a Globus
> client, and open http://localhost:8000 to see your Globus claims in a
> table. The login runs in your browser with the Globus JavaScript SDK: a
> public client, PKCE, and no client secret anywhere. To gate parts of the
> page, check `currentClaims()` (see "Adapt it to your app" below).

This is the JavaScript variant of the same app whose `main` branch is
Python/Flask: `app.js` performs the OAuth flow with
[@globus/sdk](https://github.com/globus/globus-sdk-javascript) in the
browser, and `server.js` (Node, no dependencies) only serves the files. It
is meant to be copied: the login code is generic, and the demo sections in
`index.html` are where you add your own.

## How it works

1. `server.js` serves `index.html`, `app.js`, and `style.css`, and generates
   `/config.js` from `.env` so the browser gets the client ID and redirect
   URI without you hardcoding them.
2. `app.js` creates the SDK's `AuthorizationManager`. "Log in" sends the
   browser to Globus; the app is a **public client**, so instead of a client
   secret it uses PKCE (a one-time verifier kept in `sessionStorage`).
3. Globus sends the user back to the same page with a one-time `?code=...`.
   The SDK checks the anti-forgery `state` value, exchanges the code, and
   stores the tokens in `localStorage`.
4. The claims table is rendered from the user's `id_token`
   (`manager.user`), which carries the same claims as Globus's userinfo
   endpoint: `sub`, `name`, `email`, `preferred_username`, `organization`,
   `identity_provider`, and more.
5. The "Members only" section renders only when signed in, and "Log out"
   revokes the tokens with Globus Auth.

Because the browser holds the login, `server.js` never sees tokens, codes,
or state values. That also means the server cannot enforce anything by
itself -- see "Adapt it to your app" for what that means in practice.

## Run it locally

Install [Node.js](https://nodejs.org) 18 or newer if you do not have it,
then run:

```sh
./start.sh
```

The first run walks you through registering the Globus client (the one
manual step -- see the next section) and writes `.env`. Then the server
starts; open http://localhost:8000 and log in.

Once `.env` exists, you can also use:

```sh
npm start        # same as node server.js
```

## What setup creates

`node setup.js` (run for you by `./start.sh`) cannot create the client for
you: public clients can only be created in the Globus web app, the Auth API
does not support them. Instead it walks you through the registration:

1. Open <https://app.globus.org/settings/developers> and choose **Register a
   thick client or script that will be installed and run by users on their
   devices**.
2. Pick a project (or create one) and name the app, e.g. `globus-oauth-app`.
3. Add the redirect URI `http://localhost:8000/` -- it must match exactly,
   including the scheme and trailing slash.
4. Register, copy the **Client ID**, and paste it into the prompt.

Globus issues no secret for public clients, so `.env` holds a client ID and
nothing sensitive. `setup.js` writes `.env` (mode 600, ignored by git) and
removes `GLOBUS_CLIENT_SECRET` and `FLASK_SECRET_KEY` if it finds them left
over from the Python variant.

To change the saved configuration later, pass the value to update:

```sh
# Switch the redirect, e.g. when moving to a server (add it on the
# client's page in the web app too)
node setup.js --redirect-uri https://your.server/

# Require an identity provider domain at login
node setup.js --identity-provider nersc.gov
```

Troubleshooting: if login fails with `unauthorized_client`, the client ID
in `.env` is not a public client. Register one with the "thick client"
option above (or delete the old app) and update `.env`.

## Limit access to one identity provider

Some sites only want users who log in through a particular provider, such
as NERSC. Set it once and it is remembered in `.env`:

```sh
./start.sh --identity-provider nersc.gov
```

Or update an existing setup:

```sh
node setup.js --identity-provider nersc.gov
```

The app sends Globus's `session_required_single_domain` parameter on the
authorize request, so users must authenticate with an identity from that
domain.

## Adapt it to your app

Copy the directory, keep the login flow in `app.js`, and replace the demo
sections in `index.html`. The pieces you reuse:

- `manager` -- the SDK's `AuthorizationManager`; `manager.authenticated`
  says whether the browser holds a valid login.
- `currentClaims()` -- the logged-in user's claims as an object (keys such
  as `sub`, `preferred_username`, `email`, and `identity_provider`), or
  `null` when nobody is logged in.

### Only show a section to logged-in users

The "Members only" section in `index.html` is a working example: it starts
`hidden`, and `app.js` reveals it for signed-in users. The same pattern for
any element:

```js
if (currentClaims()) {
  document.getElementById("dashboard").hidden = false;
}
```

**Know what this buys you.** Gating in the browser is presentation, not
enforcement: anyone can open devtools, and anything your page shows can be
read there. Treat client-side gating as a demo or a convenience (hide
empty states, personalize the page), and put anything that must stay
private behind an API that checks the access token itself
(`manager.getToken("auth.globus.org")` hands you the token to send).

### Show the same page to everyone, but personalize it

Use `currentClaims()` and decide as you render:

```js
const claims = currentClaims();
if (claims) {
  document.getElementById("greeting").textContent =
    `Welcome back, ${claims.preferred_username}!`;
}
```

### Decide exactly who is allowed in

The identity-provider restriction above narrows logins to one
organization. To allowlist particular people, check the claims:

```js
const ALLOWED_USERS = new Set(["you@lbl.gov", "colleague@nersc.gov"]);

function isMember(claims) {
  return ALLOWED_USERS.has(claims.preferred_username ?? "");
}
```

Tip: claims include `sub`, a stable id for the person's Globus identity.
Use it as the key when you store per-user data.

### Call other Globus APIs

Add the scopes you need where the `AuthorizationManager` is created in
`app.js`, for example Globus Transfer:

```js
const manager = globus.authorization.create({
  client: config.clientId,
  redirect: config.redirect,
  scopes: "urn:globus:auth:scope:transfer.api.globus.org:all",
  storage: localStorage,
});
```

Then either grab a token and call the API yourself, or hand the `manager`
to the SDK's service methods, which pick a fresh token for you:

```js
const token = await manager.getToken("transfer.api.globus.org");
// token.access_token -> "Authorization: Bearer ..." for fetch calls

const result = await (
  await globus.transfer.endpointSearch({
    query: { filter_fulltext: "NERSC" },
    manager,
  })
).json();
```

The [SDK's examples](https://github.com/globus/globus-sdk-javascript/tree/main/examples)
show the same pattern for Transfer, Groups, Search, and more.

### Change these before sharing or deploying

- Tokens live in the browser's `localStorage` until they expire or the user
  logs out. Protect the page against XSS, and consider `storage: undefined`
  (in-memory) if you do not want the login to survive reloads.
- `LOG_LEVEL=DEBUG` on the server logs request paths and query keys; OAuth
  codes and state values are redacted, but review what else your own logs
  say.
- Serve over HTTPS and register the `https://` redirect on your Globus
  client (see "Move it to a server").

## Run it in Docker

Create `.env` first with `./start.sh` or `node setup.js`, then:

```sh
docker build -t globus-oauth-app .
docker run --rm -p 8000:8000 --env-file .env globus-oauth-app
```

Or use Compose:

```sh
docker compose up --build
```

The container listens on port 8000. The redirect URI stays
`http://localhost:8000/`, which is where your browser reaches the published
port.

## Move it to a server

The redirect URI is the only thing tying the app to localhost. To move it:

1. Add `https://your.server/` to the client's **Redirects** in the
   [Globus developer settings](https://app.globus.org/settings/developers).
   (Public clients are managed in the web app; there is no API call for
   this as there was for the Python variant.)
2. Point `.env` at the new URL: `node setup.js --redirect-uri https://your.server/`
3. Deploy and restart. Users must visit the app on the same host as the
   redirect URI, because the SDK keeps the PKCE verifier in
   `sessionStorage`, which is per-origin (for localhost the app redirects
   `127.0.0.1` to `localhost` for you automatically).

Worth knowing:

- Use an `https://` redirect. Globus only redirects to plain `http://` on
  localhost, so terminate TLS at a reverse proxy (nginx, Caddy, Traefik) or
  a load balancer and forward requests to the app.
- Copying your `.env` to the server keeps the same client ID. `.env` holds
  no secret, so there is nothing extra to protect in transit.
- The server is stateless (static files plus generated config), so you can
  also serve the three files from any web server that can template one
  small `config.js`.

### Use it on your local network

Globus only redirects plain `http://` to `localhost`, so other devices need
the app over `https://`. Serve TLS straight from the app with a self-signed
certificate:

```sh
./make-cert.sh
```

This writes `.tls/cert.pem` and `.tls/key.pem` for your Mac's Bonjour name
(`<LocalHostName>.local`), `localhost`, and the current LAN IP, and prints
the values to put in `.env`:

```
GLOBUS_REDIRECT_URI=https://<your-mac>.local:8000/
TLS_CERT=.tls/cert.pem
TLS_KEY=.tls/key.pem
```

Then:

1. Register `https://<your-mac>.local:8000/` as a **Redirect** on your
   Globus client in the developer settings.
2. Restart the app (`./start.sh`). It now listens on `https://` (the
   startup banner says which).
3. On any device on the same network, open
   `https://<your-mac>.local:8000/` and log in.

Browsers will warn that the certificate is self-signed; choose to proceed.
The `.local` name survives DHCP address changes (unlike an IP); devices
resolve it via Bonjour/mDNS. If the page is opened on an address other than
the redirect URI, the app redirects itself there before logging in, so the
PKCE verifier stays on one origin.

To silence the browser warning entirely, issue a locally trusted
certificate with [mkcert](https://github.com/FiloSottile/mkcert), install
its root CA on your devices, and point `TLS_CERT`/`TLS_KEY` at that pair.

The Mac's own IP will change with DHCP; rerun `./make-cert.sh` and
re-register the redirect if you would rather use `https://<ip>:8000/`.

### Off-network access (quick tunnel)

To try the app from outside your network, a Cloudflare quick tunnel
exposes it over HTTPS with no account: `brew install cloudflared; cloudflared
tunnel --url http://localhost:8000`, then register the printed
`https://<random>.trycloudflare.com/` URL as a redirect and set it with
`node setup.js --redirect-uri ...`. The URL changes every restart.

## Configuration

The server reads environment variables first and then `.env`.

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `GLOBUS_CLIENT_ID` | Yes | | Client ID of your public Globus client |
| `GLOBUS_REDIRECT_URI` | No | `http://localhost:8000/` | Registered OAuth redirect; the page at this URL handles the login |
| `GLOBUS_IDENTITY_PROVIDER` | No | | Domain required at login, such as `nersc.gov` |
| `TLS_CERT` / `TLS_KEY` | No | | PEM cert/key paths; when both are set the server speaks `https://` (see "Use it on your local network") |
| `HOST` | No | `127.0.0.1` | Bind address. Docker sets this to `0.0.0.0` |
| `PORT` | No | `8000` | Bind port |
| `LOG_LEVEL` | No | `INFO` | Logging verbosity: `DEBUG`, `INFO`, `WARNING`, or `ERROR` |

## Logging

The server logs each request to the console: configuration at startup,
incoming paths, and response statuses. OAuth values in query strings
(`code`, `state`) are redacted before logging.

In the browser, `app.js` logs each step of the flow to the console:
starting the login, the token exchange, the signed-in user's `sub` and
claim count, and logout. Tokens, authorization codes, and state values are
never logged. The SDK's own logger is pinned to `warn` because its debug
output prints full token responses.

```sh
LOG_LEVEL=DEBUG ./start.sh
```

`.env` is ignored by git. This variant has no client secret; if you ever
paste one into `.env`, the server will not print or serve it, but the
browser flow cannot use it either.
