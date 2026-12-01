#!/usr/bin/env bash
set -euo pipefail

DOMAIN="${1:-example.com}"
SUBDOMAIN="${2:-void}"
HOSTNAME="${SUBDOMAIN}.${DOMAIN}"
TUNNEL_NAME="${3:-void-mcp}"
LOCAL_ORIGIN="${4:-http://127.0.0.1:8000}"

CF_DIR="${HOME}/.cloudflared"
CONFIG_FILE="${CF_DIR}/config.yml"

if ! command -v cloudflared >/dev/null 2>&1; then
    echo "Error: 'cloudflared' is not installed or not in PATH."
    echo "Install it first, then re-run: $0 ${DOMAIN} ${SUBDOMAIN} ${TUNNEL_NAME} ${LOCAL_ORIGIN}"
    exit 1
fi

mkdir -p "${CF_DIR}"

if [ ! -f "${CF_DIR}/cert.pem" ]; then
    echo "==> No cert.pem found. Launching 'cloudflared tunnel login'..."
    echo "    Open the printed URL in your browser and select '${DOMAIN}'."
    cloudflared tunnel login
fi

TUNNEL_ID="$(cloudflared tunnel list --output json 2>/dev/null | python3 -c '
import json, sys
name = sys.argv[1]
try:
    tunnels = json.load(sys.stdin) or []
except Exception:
    tunnels = []
for t in tunnels:
    if t.get("name") == name:
        print(t.get("id", ""))
        break
' "${TUNNEL_NAME}")"

if [ -z "${TUNNEL_ID}" ]; then
    echo "==> Creating Cloudflare tunnel '${TUNNEL_NAME}'..."
    cloudflared tunnel create "${TUNNEL_NAME}"
    TUNNEL_ID="$(cloudflared tunnel list --output json | python3 -c '
import json, sys
name = sys.argv[1]
for t in (json.load(sys.stdin) or []):
    if t.get("name") == name:
        print(t.get("id", ""))
        break
' "${TUNNEL_NAME}")"
else
    echo "==> Reusing existing tunnel '${TUNNEL_NAME}' (ID: ${TUNNEL_ID})"
fi

if [ -z "${TUNNEL_ID}" ]; then
    echo "Error: Could not determine tunnel ID for '${TUNNEL_NAME}'."
    exit 1
fi

CREDS_FILE="${CF_DIR}/${TUNNEL_ID}.json"
if [ ! -f "${CREDS_FILE}" ]; then
    echo "Error: Credentials file not found at ${CREDS_FILE}"
    exit 1
fi

echo "==> Routing DNS hostname '${HOSTNAME}' -> tunnel '${TUNNEL_NAME}'..."
cloudflared tunnel route dns "${TUNNEL_NAME}" "${HOSTNAME}"

cat > "${CONFIG_FILE}" <<EOF
tunnel: ${TUNNEL_ID}
credentials-file: ${CREDS_FILE}

ingress:
  - hostname: ${HOSTNAME}
    service: ${LOCAL_ORIGIN}
  - service: http_status:404
EOF

chmod 600 "${CONFIG_FILE}"
cloudflared tunnel --config "${CONFIG_FILE}" ingress validate

echo ""
echo "=================================================================="
echo "Cloudflare Tunnel configured for: https://${HOSTNAME}"
echo "Config written to:              ${CONFIG_FILE}"
echo "=================================================================="
echo ""
echo "Option 1 — All-in-one (MCP server + OAuth 2.1 + cloudflared in one terminal):"
echo "   mkdir -p ~/.local/state/void-mcp"
echo "   printf '%s\n' '<your-strong-passphrase>' > ~/.local/state/void-mcp/passphrase"
echo "   chmod 600 ~/.local/state/void-mcp/passphrase"
echo "   /python/.venv/bin/python /python/bin/void_mcp_server.py --with-tunnel"
echo ""
echo "   (Or pass VOID_OAUTH_PASSPHRASE inline without saving a passphrase file:)"
echo "   VOID_OAUTH_PASSPHRASE=\"<your-strong-passphrase>\" \\"
echo "   /python/.venv/bin/python /python/bin/void_mcp_server.py --with-tunnel"
echo ""
echo "Option 2 — Separate terminals:"
echo "   cloudflared tunnel --config \"${CONFIG_FILE}\" run \"${TUNNEL_NAME}\""
echo "   VOID_PUBLIC_URL=\"https://${HOSTNAME}\" VOID_OAUTH_PASSPHRASE=\"<your-strong-passphrase>\" \\"
echo "   /python/.venv/bin/python /python/bin/void_mcp_server.py"
echo ""
echo "Connect in Gemini web app:"
echo "   Endpoint URL: https://${HOSTNAME}/mcp"
echo "=================================================================="
