#!/usr/bin/env bash
# Generate a self-signed TLS certificate so the app can be served over
# https:// on your local network (Globus only redirects plain http:// to
# localhost, so other devices need https -- see the README).
#
#   ./make-cert.sh
#
# Writes .tls/cert.pem and .tls/key.pem (gitignored) with the SANs your
# Mac answers to: its Bonjour name (<LocalHostName>.local), localhost,
# the LAN IP, and 127.0.0.1.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

# The name other devices on the network can resolve (Bonjour/mDNS).
HOST_NAME="$(scutil --get LocalHostName 2>/dev/null || hostname -s).local"

# The LAN IP of the primary network interface, if there is one.
IFACE="$(route -n get 1.1.1.1 2>/dev/null | awk '/interface:/{print $2}')"
IP=""
if [ -n "${IFACE:-}" ]; then
  IP="$(ipconfig getifaddr "$IFACE" 2>/dev/null || true)"
fi

mkdir -p .tls

# macOS ships LibreSSL, whose `req` lacks -addext; a config file works on
# both LibreSSL and OpenSSL.
CFG="$(mktemp)"
trap 'rm -f "$CFG"' EXIT
{
  echo "[req]"
  echo "distinguished_name = dn"
  echo "prompt = no"
  echo "[dn]"
  echo "CN = ${HOST_NAME}"
  echo "[v3_req]"
  echo "subjectAltName = @alt"
  echo "[alt]"
  echo "DNS.1 = ${HOST_NAME}"
  echo "DNS.2 = localhost"
  echo "IP.1 = 127.0.0.1"
  if [ -n "$IP" ]; then
    echo "IP.2 = ${IP}"
  fi
} > "$CFG"

openssl req -x509 -newkey rsa:2048 -sha256 -days 3650 -nodes \
  -keyout .tls/key.pem -out .tls/cert.pem \
  -config "$CFG" -extensions v3_req >/dev/null 2>&1

chmod 600 .tls/key.pem

echo "Wrote .tls/cert.pem and .tls/key.pem valid for:"
echo "  https://${HOST_NAME}:8000/"
[ -n "$IP" ] && echo "  https://${IP}:8000/"
echo "  https://localhost:8000/"
echo
echo "Next:"
echo "  1. Register https://${HOST_NAME}:8000/ as a Redirect on your Globus"
echo "     client (app.globus.org > Developer settings)."
echo "  2. Put these in .env and restart the app:"
echo "       GLOBUS_REDIRECT_URI=https://${HOST_NAME}:8000/"
echo "       TLS_CERT=.tls/cert.pem"
echo "       TLS_KEY=.tls/key.pem"
echo
echo "Browsers will warn that the certificate is self-signed; choose to"
echo "proceed anyway. To silence the warning, install a locally trusted"
echo "certificate instead (e.g. mkcert) and point TLS_CERT/TLS_KEY at it."
