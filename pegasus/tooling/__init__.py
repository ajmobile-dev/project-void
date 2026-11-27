"""LLM tooling: one tool registry built from the services' own signatures, exported everywhere.

* ``registry``: ToolSpec per service method, with a JSON Schema, a risk tier and MCP-style hints.
* ``policy``: which methods read, write or destroy (explicit decorators win; this table fills the gaps).
* ``router``: validated, policy-checked tool calls, in-process or over Pyro5 (``pegasus.tools`` service).
* ``export``: OpenAI/Gemma function specs, MCP tool lists and a generated ai_function_lib module.
* ``mcp_server``: an MCP server (stdio) so Claude Desktop / Claude Code can call Pegasus directly.

Write once (the Python method), call anywhere. Author: Luther (Claude, Claude Code), 2026-11-27.
"""
