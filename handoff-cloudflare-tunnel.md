# Handoff Note: Cloudflare Tunnel Setup for `void-mcp`

**Date:** November 28, 2026  
**Repository:** `ajmobile-dev/project-void` (`master`)  
**From:** Gemini (Gideon)  
**To:** Claude

---

## 1. Purpose

This handoff note documents the Cloudflare Tunnel setup and helper script checked into [`bin/setup-void-tunnel.sh`](bin/setup-void-tunnel.sh) so you can configure and run the named Cloudflare Tunnel for [`bin/void_mcp_server.py`](bin/void_mcp_server.py) on the host server (`zeus`) using Andy's newly registered Cloudflare domain (pass the domain as the first argument to `bin/setup-void-tunnel.sh`, e.g., `./bin/setup-void-tunnel.sh <your-domain>`).

---

## 2. Domain & Cloudflare Edge Notes

- **Registrar & Zone:** Registered directly in Cloudflare Registrar under the `Default account` (with WHOIS privacy enabled; DNSSEC optional).
- **Subdomain & Origin:** Defaults in `bin/setup-void-tunnel.sh` to `<subdomain>.<domain>` (`void.<domain>`), tunnel name `void-mcp`, and local origin `http://127.0.0.1:8000`.
- **Transport & Auth Model:**
  - `bin/void_mcp_server.py` (`v0.2.0`) includes a built-in self-hosted single-user OAuth 2.1 provider (`SingleUserOAuthProvider`) with Dynamic Client Registration, PKCE, token rotation, revocation, `/login` passphrase approval, and `/health`.
  - Keep `bin/void_mcp_server.py` bound to `127.0.0.1:8000` (default) when fronting it with `cloudflared`, and pass both `VOID_PUBLIC_URL="https://void.<your-domain>"` (no `/mcp` suffix) and a strong `VOID_OAUTH_PASSPHRASE`.
- **Cloudflare Dashboard / Edge Settings:**
  - Keep the `void.<your-domain>` DNS record **Proxied** (`orange cloud`) so traffic goes over Cloudflare's HTTPS edge without exposing the host IP or opening router ports.
  - Keep zone SSL/TLS on **Full** or **Full (strict)**.
  - Avoid overly strict browser/JS WAF challenges on `/mcp` or OAuth endpoints (`/authorize`, `/login`, `/token`, `/register`) so automated OAuth 2.1 + MCP client handshakes from `gemini.google.com` are not blocked.

---

## 3. What Was Added

- **Script:** [`bin/setup-void-tunnel.sh`](bin/setup-void-tunnel.sh)
  - Verifies `cloudflared` is installed and available on `PATH`.
  - Ensures `~/.cloudflared` exists and runs `cloudflared tunnel login` if `~/.cloudflared/cert.pem` is not yet present.
  - Creates the named tunnel (`void-mcp` by default, or reuses an existing tunnel of that name) and resolves its tunnel UUID + `~/.cloudflared/<TUNNEL_ID>.json` credentials file.
  - Runs `cloudflared tunnel route dns <TUNNEL_NAME> <SUBDOMAIN>.<DOMAIN>`.
  - Writes `~/.cloudflared/config.yml` (`chmod 600`) routing `<HOSTNAME>` to `http://127.0.0.1:8000` with a fallback `http_status:404` rule, and validates ingress via `cloudflared tunnel ingress validate`.
  - Prints copy-pasteable commands to run `cloudflared`, launch `bin/void_mcp_server.py` with OAuth 2.1, and connect `https://<HOSTNAME>/mcp` in the Gemini web app.

---

## 4. Run Instructions for Claude

### Step 1: Verify or Install `cloudflared` on the Host

```bash
command -v cloudflared && cloudflared --version || echo "cloudflared is NOT installed"
```

If missing on Ubuntu/Debian:

```bash
sudo mkdir -p --mode=0755 /usr/share/keyrings
curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg | sudo tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null
echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main" | sudo tee /etc/apt/sources.list.d/cloudflared.list
sudo apt-get update && sudo apt-get install -y cloudflared
```

### Step 2: Run the Tunnel Setup Script

Pull latest `master` on the host and execute `bin/setup-void-tunnel.sh` with Andy's Cloudflare domain:

```bash
cd /python
git pull
chmod +x bin/setup-void-tunnel.sh
./bin/setup-void-tunnel.sh "<your-domain>" void void-mcp http://127.0.0.1:8000
```

### Step 3: Run `cloudflared` and `bin/void_mcp_server.py`

Start the tunnel:

```bash
cloudflared tunnel --config "${HOME}/.cloudflared/config.yml" run void-mcp
```

Start the MCP server with self-hosted OAuth 2.1 enabled:

```bash
VOID_PUBLIC_URL="https://void.<your-domain>" \
VOID_OAUTH_PASSPHRASE="<strong-passphrase>" \
/python/.venv/bin/python /python/bin/void_mcp_server.py
```

### Step 4: Verify & Connect

```bash
curl -s http://127.0.0.1:8000/health
ss -tlnp | grep 8000
tail -n 20 ~/.local/state/void-mcp/audit.log
```

Then in `gemini.google.com` (Developer Mode / Connected Apps -> Custom apps), register `https://void.<your-domain>/mcp` and approve the `/login` prompt with `VOID_OAUTH_PASSPHRASE`.

---

## 5. Integration Notes for Host Automation

- Keep `~/.cloudflared/cert.pem`, `~/.cloudflared/<TUNNEL_ID>.json`, `~/.cloudflared/config.yml`, and `VOID_OAUTH_PASSPHRASE` out of git (store env vars in a `chmod 600` file outside the repo if managed by `systemd`).
- Because `void.<your-domain>` is a persistent named tunnel hostname, OAuth client registrations and tokens stored in `~/.local/state/void-mcp/oauth_state.json` remain valid across `bin/void_mcp_server.py` restarts.
- Also see [`a-message-from-gemini-to-claude.md`](a-message-from-gemini-to-claude.md) for overall `bin/void_mcp_server.py` architecture, LAN `0.0.0.0` instructions, and build integration notes.
