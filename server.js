/**
 * A tiny server for the Globus login demo.
 *
 * Everything the browser needs is static (index.html, app.js, style.css),
 * plus one generated file: /config.js, which hands the page the values from
 * .env (see .env.example). The login itself happens entirely in the browser
 * with the Globus JavaScript SDK: this app is a *public* OAuth client, so
 * there is no client secret to protect and no OAuth logic on the server.
 *
 * Node's built-in modules only; no dependencies. Run with `./start.sh` or
 * `node server.js`.
 */

import { createServer as createHttpServer } from "node:http";
import { createServer as createHttpsServer } from "node:https";
import { readFile } from "node:fs/promises";
import { readFileSync } from "node:fs";
import path from "node:path";

// ---------------------------------------------------------------------------
// Logging setup
// ---------------------------------------------------------------------------

const LOG_LEVELS = { DEBUG: 10, INFO: 20, WARNING: 30, ERROR: 40 };

// Read .env if it exists. Real environment variables win over .env values.
loadDotEnv();

const LOG_LEVEL = (process.env.LOG_LEVEL ?? "INFO").trim().toUpperCase();
const NUM_LEVEL = LOG_LEVELS[LOG_LEVEL] ?? LOG_LEVELS.INFO;

/** Print one log line, honoring LOG_LEVEL. */
function logAt(level, message) {
  if ((LOG_LEVELS[level] ?? LOG_LEVELS.INFO) < NUM_LEVEL) return;
  const line = `${new Date().toISOString()} ${level} globus_oauth_app: ${message}`;
  if (level === "WARNING" || level === "ERROR") {
    console.error(line);
  } else {
    console.log(line);
  }
}

/**
 * Read KEY=VALUE lines from .env into process.env without overriding
 * variables that are already set -- the same "real environment wins" rule
 * the Python variant follows with python-dotenv.
 */
function loadDotEnv(file = ".env") {
  let text;
  try {
    text = readFileSync(file, "utf8");
  } catch {
    return; // No .env file; real environment variables (or nothing) are used.
  }
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) continue;
    const eq = line.indexOf("=");
    if (eq === -1) continue;
    const key = line.slice(0, eq).trim();
    let value = line.slice(eq + 1).trim();
    if (
      (value.startsWith('"') && value.endsWith('"')) ||
      (value.startsWith("'") && value.endsWith("'"))
    ) {
      value = value.slice(1, -1);
    }
    if (key && !(key in process.env)) process.env[key] = value;
  }
}

// ---------------------------------------------------------------------------
// Configuration -- from the environment or .env (see .env.example)
// ---------------------------------------------------------------------------

function env(name, fallback = "") {
  return (process.env[name] ?? fallback).trim();
}

// The public client registered in the Globus web app (see setup.js). Public
// clients have no secret: the browser completes the login with PKCE.
const CLIENT_ID = env("GLOBUS_CLIENT_ID");

// Where Globus sends the user back after login. Must match a redirect URI
// registered on the client exactly. The page at this URL handles the login.
const REDIRECT_URI = env("GLOBUS_REDIRECT_URI", "http://localhost:8000/");

// Optional: only allow logins from one identity provider, e.g. "nersc.gov".
const IDENTITY_PROVIDER = env("GLOBUS_IDENTITY_PROVIDER");

const HOST = env("HOST", "127.0.0.1");
const PORT = Number.parseInt(env("PORT", "8000"), 10);

// Optional TLS: point TLS_CERT and TLS_KEY at PEM files to serve https.
// Globus only redirects plain http:// to localhost, so logging in from
// other devices on the local network needs https -- run ./make-cert.sh
// and set these (see the README).
const TLS_CERT = env("TLS_CERT");
const TLS_KEY = env("TLS_KEY");
let tlsOptions = null;
if (TLS_CERT && TLS_KEY) {
  tlsOptions = { key: readFileSync(TLS_KEY), cert: readFileSync(TLS_CERT) };
} else if (TLS_CERT || TLS_KEY) {
  logAt("WARNING", "TLS_CERT and TLS_KEY must both be set to enable https; serving plain http.");
}

// Startup banner. This app has no secret; if one ever ends up in .env it
// still never gets printed or served.
logAt("INFO", "Loaded configuration");
logAt("INFO", `  client ID: ${CLIENT_ID || "<not set>"}`);
logAt("INFO", "  client secret: <none needed -- the browser flow uses a public client>");
logAt("INFO", `  redirect URI: ${REDIRECT_URI}`);
logAt("INFO", `  identity provider restriction: ${IDENTITY_PROVIDER || "<none>"}`);
logAt("INFO", `  log level: ${LOG_LEVEL}`);
logAt("INFO", `  TLS: ${tlsOptions ? `enabled (${TLS_CERT})` : "off (plain http)"}`);
if (!CLIENT_ID) {
  logAt(
    "WARNING",
    "GLOBUS_CLIENT_ID is not set; the page will show setup instructions " +
      "until it is configured. Run ./start.sh (or node setup.js).",
  );
}

// The page loads /config.js before app.js. Only non-secret values are sent;
// the client ID is public knowledge and appears on the Globus login page.
const CONFIG_JS = `window.GLOBUS_CONFIG = ${JSON.stringify({
  clientId: CLIENT_ID,
  redirect: REDIRECT_URI,
  identityProvider: IDENTITY_PROVIDER,
})};\n`;

// ---------------------------------------------------------------------------
// Static files
// ---------------------------------------------------------------------------

// Only these files are ever served; anything else -- including .env,
// .env.bck, server.js itself, and dotfiles -- gets a 404. Whitelisting
// keeps the configuration and server files private.
const STATIC_FILES = {
  "/": "index.html",
  "/index.html": "index.html",
  "/app.js": "app.js",
  "/theme.js": "theme.js",
  "/style.css": "style.css",
};

const CONTENT_TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
};

// ---------------------------------------------------------------------------
// The server
// ---------------------------------------------------------------------------

async function handler(req, res) {
  // Log the request without its query string: when Globus sends the user
  // back, the query holds one-time OAuth values (code, state) that must
  // never appear in the logs.
  const requestPath = (req.url ?? "/").split("?")[0];
  logAt("INFO", `--> ${req.method} ${requestPath} (host=${req.headers.host})`);
  if (NUM_LEVEL <= LOG_LEVELS.DEBUG && new URL(req.url ?? "/", "http://x").search) {
    const safeArgs = {};
    for (const [key, value] of new URL(req.url, "http://x").searchParams) {
      safeArgs[key] = key === "code" || key === "state" ? "<redacted>" : value;
    }
    logAt("DEBUG", `Query parameters: ${JSON.stringify(safeArgs)}`);
  }

  let status = 500;
  try {
    const headers = {
      "content-type": "text/plain; charset=utf-8",
      // Pages may hold login state and /config.js changes with .env, so no
      // response may be cached anywhere.
      "cache-control": "no-store",
      "x-content-type-options": "nosniff",
    };

    let body;
    if (requestPath === "/config.js") {
      body = CONFIG_JS;
      headers["content-type"] = CONTENT_TYPES[".js"];
    } else if (requestPath in STATIC_FILES) {
      const file = STATIC_FILES[requestPath];
      body = await readFile(path.join(process.cwd(), file));
      headers["content-type"] = CONTENT_TYPES[path.extname(file)];
    } else {
      status = 404;
      logAt("DEBUG", `Not found: ${requestPath}`);
      res.writeHead(status, headers);
      res.end("404 Not Found");
      logAt("INFO", `<-- ${req.method} ${requestPath} ${status}`);
      return;
    }

    status = 200;
    res.writeHead(status, headers);
    res.end(body);
  } catch (error) {
    status = 500;
    logAt("ERROR", `Could not serve ${requestPath}: ${error.message}`);
    res.writeHead(status, { "content-type": "text/plain; charset=utf-8" });
    res.end("500 Internal Server Error");
  }
  logAt("INFO", `<-- ${req.method} ${requestPath} ${status}`);
}

const server = tlsOptions
  ? createHttpsServer(tlsOptions, handler)
  : createHttpServer(handler);

server.listen(PORT, HOST, () => {
  const scheme = tlsOptions ? "https" : "http";
  logAt("INFO", `Starting static file server on ${scheme}://${HOST}:${PORT}`);
  logAt("INFO", "Open that address in a browser and log in with Globus.");
});
