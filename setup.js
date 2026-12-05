/**
 * One-time setup: create .env for the browser-based Globus login.
 *
 * The Globus JavaScript SDK uses a *public* OAuth client (PKCE, no client
 * secret), and public clients can only be created in the Globus web app --
 * the Auth API cannot create them. That is the one manual step the Python
 * variant's setup_env.py could automate for confidential clients; this
 * script walks you through it and then writes .env from your answers.
 *
 * Usage:
 *
 *   node setup.js                                   # interactive
 *   node setup.js --client-id CLIENT_UUID           # skip the prompt
 *   node setup.js --redirect-uri https://your.server/
 *   node setup.js --identity-provider nersc.gov
 *
 * Values already in .env are kept unless you override them, so re-running
 * with one flag updates just that value (e.g. when moving to a server).
 */

import { createInterface } from "node:readline/promises";
import { chmodSync, existsSync, readFileSync, writeFileSync } from "node:fs";

const REGISTRATION_URL = "https://app.globus.org/settings/developers";
const DEFAULT_REDIRECT = "http://localhost:8000/";

// ---------------------------------------------------------------------------
// Arguments
// ---------------------------------------------------------------------------

function parseArgs(argv) {
  const options = {};
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === "--client-id") options.clientId = argv[++i];
    else if (arg === "--redirect-uri") options.redirectUri = argv[++i];
    else if (arg === "--identity-provider") options.identityProvider = argv[++i];
    else if (arg === "--help" || arg === "-h") options.help = true;
    else {
      console.error(`Unknown argument: ${arg}`);
      process.exit(2);
    }
  }
  return options;
}

const options = parseArgs(process.argv.slice(2));

if (options.help) {
  console.log(
    "Create .env for the browser-based Globus login.\n" +
      "\n" +
      "  node setup.js\n" +
      "  node setup.js --client-id CLIENT_UUID\n" +
      "  node setup.js --redirect-uri https://your.server/\n" +
      "  node setup.js --identity-provider nersc.gov\n",
  );
  process.exit(0);
}

// ---------------------------------------------------------------------------
// Existing .env
// ---------------------------------------------------------------------------

/** Parse .env into an ordered Map of key -> value (comments are dropped). */
function readEnvFile(file) {
  const values = new Map();
  if (!existsSync(file)) return values;
  for (const rawLine of readFileSync(file, "utf8").split(/\r?\n/)) {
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
    if (key) values.set(key, value);
  }
  return values;
}

const ENV_FILE = ".env";
const existing = readEnvFile(ENV_FILE);

// Keys setup.js manages. Any other keys in .env (e.g. GLOBUS_PROJECT_ID from
// an earlier run) are preserved untouched.
const CLIENT_ID_KEY = "GLOBUS_CLIENT_ID";
const REDIRECT_KEY = "GLOBUS_REDIRECT_URI";
const IDP_KEY = "GLOBUS_IDENTITY_PROVIDER";

// Keys that only made sense for the Python variant's confidential client;
// removed (without printing their values) so .env cannot drift out of sync.
const RETIRED_KEYS = ["GLOBUS_CLIENT_SECRET", "FLASK_SECRET_KEY"];

// ---------------------------------------------------------------------------
// Gather values: flags first, then .env, then (interactively) prompts
// ---------------------------------------------------------------------------

let redirectUri = options.redirectUri ?? existing.get(REDIRECT_KEY) ?? "";
let identityProvider =
  options.identityProvider ?? existing.get(IDP_KEY) ?? "";
let clientId = options.clientId ?? existing.get(CLIENT_ID_KEY) ?? "";

const interactive = process.stdin.isTTY && !options.clientId;

if (interactive) {
  console.log(
    "This app logs users in with the Globus JavaScript SDK, which needs a\n" +
      "*public* Globus client (PKCE, no client secret). Public clients are\n" +
      "created in the Globus web app:\n" +
      "\n" +
      `  1. Open  ${REGISTRATION_URL}\n` +
      '  2. Choose "Register a thick client or script that will be installed\n' +
      "     and run by users on their devices\".\n" +
      "  3. Pick a project (or create one) and name the app, e.g.\n" +
      "     globus-oauth-app.\n" +
      "  4. Add this Redirect (must match exactly, including the scheme,\n" +
      "     host, port, and trailing slash):\n" +
      `\n         ${redirectUri || DEFAULT_REDIRECT}\n` +
      "\n" +
      "  5. Register, open the app's page, and copy its Client ID.\n",
  );
}

const rl = createInterface({ input: process.stdin, output: process.stdout });

try {
  if (interactive && !clientId) {
    clientId = (await rl.question("Paste the Client ID: ")).trim();
  }
  if (interactive && !redirectUri) {
    const answer = (
      await rl.question(`Redirect URI [${DEFAULT_REDIRECT}]: `)
    ).trim();
    redirectUri = answer || DEFAULT_REDIRECT;
  }
  if (interactive) {
    const answer = (
      await rl.question(
        "Restrict logins to one identity provider domain? (optional, e.g. nersc.gov): ",
      )
    ).trim();
    if (answer) identityProvider = answer;
  }
} finally {
  rl.close();
}

// ---------------------------------------------------------------------------
// Validate
// ---------------------------------------------------------------------------

if (!clientId) {
  console.error(
    "No client ID provided. Register a public client (see the README) and\n" +
      "pass it with --client-id, or run this script in a terminal.",
  );
  process.exit(1);
}
if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(clientId)) {
  console.error(`That does not look like a Globus client ID (UUID): ${clientId}`);
  process.exit(1);
}

let parsedRedirect;
try {
  parsedRedirect = new URL(redirectUri || DEFAULT_REDIRECT);
} catch {
  console.error(`Redirect URI is not a valid URL: ${redirectUri}`);
  process.exit(1);
}
if (parsedRedirect.protocol === "http:" && parsedRedirect.hostname !== "localhost") {
  // Globus only redirects to plain http:// on localhost.
  console.error(
    "Globus only allows plain http:// redirects on localhost. Use\n" +
      "https:// (or http://localhost[:port]).",
  );
  process.exit(1);
}
redirectUri = parsedRedirect.toString();

// ---------------------------------------------------------------------------
// Write .env
// ---------------------------------------------------------------------------

existing.set(CLIENT_ID_KEY, clientId);
existing.set(REDIRECT_KEY, redirectUri);
existing.set(IDP_KEY, identityProvider);
if (!existing.has("LOG_LEVEL")) existing.set("LOG_LEVEL", "INFO");

const retired = RETIRED_KEYS.filter((key) => existing.has(key));
for (const key of retired) existing.delete(key);

writeFileSync(
  ENV_FILE,
  [...existing].map(([key, value]) => `${key}=${value}`).join("\n") + "\n",
);
// .env holds login configuration; keep it readable by the owner only.
chmodSync(ENV_FILE, 0o600);

console.log(`Wrote ${ENV_FILE}:`);
for (const key of existing.keys()) {
  // Key names only; values could include private data and are never printed.
  console.log(`  ${key}`);
}
if (retired.length) {
  console.log(
    `Removed ${retired.join(", ")}: the browser flow uses a public client\n` +
      "and has no secret.",
  );
}
console.log(
  "\nNext: run ./start.sh and open http://localhost:8000 (or your redirect\n" +
    "URI). If login fails with unauthorized_client, the client ID is not a\n" +
    "public client -- re-check step 2 of the registration.",
);
