"""MCP servers the backend connects to. Adding a server = one entry here;
the client, token storage and login flow are shared."""
from dataclasses import dataclass
from pathlib import Path

from config.settings import settings


@dataclass(frozen=True)
class MCPServer:
    name: str            # used in CLI + callback path, e.g. "figma"
    title: str
    url: str
    token_file: Path
    access_token: str    # optional pre-issued bearer token
    scope: str           # OAuth scopes requested at login

    @property
    def callback_path(self) -> str:
        return f"/{self.name}/oauth/callback"

    @property
    def redirect_uri(self) -> str:
        return f"http://127.0.0.1:{settings.mcp_callback_port}{self.callback_path}"


ATLASSIAN_SCOPES = " ".join([
    "offline_access", "read:me", "read:account",
    "read:jira:agent-interface", "write:jira:agent-interface", "search:jira:agent-interface",
    "read:bitbucket:agent-interface", "write:bitbucket:agent-interface", "search:code:agent-interface",
])


def server(name: str) -> MCPServer:
    if name == "figma":
        return MCPServer("figma", "Figma", settings.figma_mcp_url, Path(settings.figma_mcp_token_file).expanduser(),
                         settings.figma_mcp_access_token, "mcp:connect")
    if name == "atlassian":
        return MCPServer("atlassian", "Atlassian (Jira + Bitbucket)", settings.atlassian_mcp_url,
                         Path(settings.atlassian_mcp_token_file).expanduser(), settings.atlassian_mcp_access_token,
                         ATLASSIAN_SCOPES)
    raise KeyError(f"unknown MCP server '{name}' (figma | atlassian)")


SERVER_NAMES = ("figma", "atlassian")
