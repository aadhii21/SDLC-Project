"""Figma MCP client = the generic MCP client bound to the Figma server
(integrations/mcp/). Kept as a module so Figma code reads naturally."""
from integrations.mcp.client import MCPClient, MCPError, MCPNotAuthorizedError, MCPUnavailableError, get_mcp_client

FigmaMCPError = MCPError
FigmaMCPNotAuthorizedError = MCPNotAuthorizedError
FigmaMCPUnavailableError = MCPUnavailableError


def figma_client() -> MCPClient:
    return get_mcp_client("figma")
