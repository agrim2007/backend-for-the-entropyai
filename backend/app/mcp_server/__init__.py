"""Optional read-only MCP server wrapper for EntropyAI. No approve or apply tools exist here."""

from app.mcp_server.server import build_read_only_server

__all__ = ["build_read_only_server"]
