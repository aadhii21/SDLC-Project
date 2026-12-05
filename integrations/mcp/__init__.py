"""Generic MCP client shared by every MCP-backed integration (Figma, Atlassian)."""
from integrations.mcp.client import (
    MCPClient,
    MCPError,
    MCPNotAuthorizedError,
    MCPUnavailableError,
    extract_json,
    get_mcp_client,
    set_mcp_client,
)
from integrations.mcp.servers import MCPServer, server

__all__ = [
    "MCPClient", "MCPError", "MCPNotAuthorizedError", "MCPServer", "MCPUnavailableError",
    "extract_json", "get_mcp_client", "server", "set_mcp_client",
]
