# argon4-mcp (v0.4.0)

Packaged Python MCP bridge exported from **Argon-4 MCP Workspace** (`linux-prod-ops`).

## Features
- **Async Subprocess Shell Bridge**: Real-time non-blocking `stdin`/`stdout`/`stderr` streaming with strict timeout handling.
- **Interactive Debugger**: `bash -n` syntax dry-runs, pipeline stage decomposition, static safety warnings, and LLM-ready failure diagnostic prompts.
- **JSON-RPC 2.0 over Stdin/Stdout**: Drop-in MCP stdio server (`argon4-mcp serve`).
- **Local Chrome App-Mode Webview**: Automatically detects your locally installed Chrome/Chromium binary and renders rich model output cards in a frameless `--app` window connected to the Python shell bridge.

## Installation

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

## Quick Start

```bash
# 1. Verify shell and local Chrome detection
argon4-mcp doctor

# 2. Run the MCP JSON-RPC 2.0 server over stdin/stdout
argon4-mcp serve

# 3. Execute & debug a bash command with separated stdout/stderr
argon4-mcp debug 'find /var/log -type f -name "*.log" -size +50M -newermt "24 hours ago"'

# 4. Launch rich HTML model output in your local Chrome (--app mode)
argon4-mcp webview --title "File Search parameters identified:" --command 'find /var/log -type f -name "*.log" -size +50M -newermt "24 hours ago"'
```
