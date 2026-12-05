"""Generic Python MCP client (official `mcp` SDK, streamable HTTP + OAuth).

Remote MCP servers connected to Claude Code are NOT reachable from this
process -- Claude Code keeps its OAuth tokens in its own keychain. The
backend is therefore its own MCP client: a one-time browser login per server
(`python -m integrations.mcp.login <server>`) performs dynamic client
registration + PKCE against the server's advertised OAuth server and stores
a refreshable token. After that every call is non-interactive; the SDK
refreshes the access token automatically.

Each call opens a short-lived session (connect -> initialize -> call), so a
restart never leaves a half-open stream behind.
"""
import asyncio
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional

import httpx2
from mcp.client.auth import OAuthClientProvider, TokenStorage
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

from integrations.mcp.servers import MCPServer, server

logger = logging.getLogger(__name__)

CLIENT_NAME = "SDLC Platform"
MAX_ATTEMPTS = 3
BACKOFF_SECONDS = 2.0
TOOL_TIMEOUT_SECONDS = 180.0


class MCPError(RuntimeError):
    """A tool call failed (server answered is_error, or unusable output)."""

    def __init__(self, message: str, *, safe_to_retry: Optional[bool] = None):
        super().__init__(message)
        self.safe_to_retry = safe_to_retry


class MCPNotAuthorizedError(MCPError):
    """No usable token -- run the login command once."""


class MCPUnavailableError(MCPError):
    """Server unreachable / not configured."""


class FileTokenStorage(TokenStorage):
    """Tokens + registered client info in one 0600 JSON file per server."""

    def __init__(self, path: Path):
        self.path = path

    def _read(self) -> dict:
        if not self.path.is_file():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.warning("MCP token file %s is unreadable; re-run the login command", self.path)
            return {}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)

    async def get_tokens(self) -> Optional[OAuthToken]:
        raw = self._read().get("tokens")
        return OAuthToken.model_validate(raw) if raw else None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        data = self._read()
        data["tokens"] = tokens.model_dump(mode="json", exclude_none=True)
        self._write(data)

    async def get_client_info(self) -> Optional[OAuthClientInformationFull]:
        raw = self._read().get("client_info")
        return OAuthClientInformationFull.model_validate(raw) if raw else None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        data = self._read()
        data["client_info"] = client_info.model_dump(mode="json", exclude_none=True)
        self._write(data)

    def has_tokens(self) -> bool:
        return bool(self._read().get("tokens"))


def client_metadata(cfg: MCPServer) -> OAuthClientMetadata:
    return OAuthClientMetadata(
        client_name=CLIENT_NAME, redirect_uris=[cfg.redirect_uri], grant_types=["authorization_code", "refresh_token"],
        response_types=["code"], scope=cfg.scope, token_endpoint_auth_method="client_secret_post",
    )


def _result_payload(result) -> Any:
    if result.structured_content is not None:
        return result.structured_content
    texts = [block.text for block in result.content if getattr(block, "type", None) == "text"]
    joined = "\n".join(texts).strip()
    if not joined:
        return None
    try:
        return json.loads(joined)
    except json.JSONDecodeError:
        return joined


def extract_json(payload: Any) -> Any:
    """Tool output as JSON: pass-through for dict/list, else the first JSON
    object embedded in the text."""
    if isinstance(payload, (dict, list)) or payload is None:
        return payload
    match = re.search(r"[\{\[].*[\}\]]", str(payload), re.S)
    if not match:
        raise MCPError(f"unexpected tool output: {str(payload)[:300]}")
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError as error:
        raise MCPError(f"tool output is not JSON: {str(payload)[:300]}") from error


def _retry_hint(payload: Any) -> Optional[bool]:
    if isinstance(payload, dict) and "safeToRetryWithoutCanvasRead" in payload:
        return bool(payload["safeToRetryWithoutCanvasRead"])
    if isinstance(payload, str) and "safeToRetryWithoutCanvasRead" in payload:
        return '"safeToRetryWithoutCanvasRead": true' in payload or "safeToRetryWithoutCanvasRead: true" in payload
    return None


class _Bearer(httpx2.Auth):
    def __init__(self, token: str):
        self.token = token

    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {self.token}"
        yield request


class MCPClient:
    def __init__(self, cfg: MCPServer, storage: Optional[FileTokenStorage] = None):
        self.cfg = cfg
        self.url = cfg.url
        self.storage = storage or FileTokenStorage(cfg.token_file)
        self._tools: Optional[Dict[str, dict]] = None

    @property
    def configured(self) -> bool:
        return bool(self.url)

    @property
    def authorized(self) -> bool:
        """Cheap local check (no network): a token is available."""
        return bool(self.cfg.access_token) or self._is_local() or self.storage.has_tokens()

    def _is_local(self) -> bool:
        return self.url.startswith(("http://127.0.0.1", "http://localhost"))

    def _auth(self) -> Optional[httpx2.Auth]:
        if self.cfg.access_token:
            return _Bearer(self.cfg.access_token)
        if self._is_local():
            return None  # e.g. Figma desktop's local MCP server
        if not self.storage.has_tokens():
            raise MCPNotAuthorizedError(
                f"{self.cfg.title} MCP is not authorised for this backend. "
                f"Run `python -m integrations.mcp.login {self.cfg.name}` once.")

        async def _no_interactive_redirect(_url: str) -> None:
            raise MCPNotAuthorizedError(
                f"{self.cfg.title} MCP token expired and could not be refreshed. "
                f"Run `python -m integrations.mcp.login {self.cfg.name}`.")

        return OAuthClientProvider(server_url=self.url, client_metadata=client_metadata(self.cfg), storage=self.storage,
                                   redirect_handler=_no_interactive_redirect)

    async def _with_session(self, fn):
        if not self.configured:
            raise MCPUnavailableError(f"{self.cfg.title} MCP URL is not configured")
        timeout = httpx2.Timeout(30.0, read=TOOL_TIMEOUT_SECONDS)
        async with httpx2.AsyncClient(auth=self._auth(), timeout=timeout) as http_client:
            async with streamable_http_client(self.url, http_client=http_client) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    return await fn(session)

    async def list_tools(self) -> Dict[str, dict]:
        if self._tools is None:
            async def _list(session):
                result = await session.list_tools()
                return {tool.name: {"description": tool.description or "", "schema": tool.input_schema}
                        for tool in result.tools}

            self._tools = await self._with_session(_list)
        return self._tools

    async def has_tool(self, name: str) -> bool:
        return name in await self.list_tools()

    async def call_tool(self, name: str, arguments: dict, *, retry: bool = True) -> Any:
        """Retries transport failures; retries tool errors only when the
        server says the failed call had no side effects."""
        attempts = MAX_ATTEMPTS if retry else 1
        last_error: Optional[Exception] = None
        for attempt in range(1, attempts + 1):
            try:
                async def _call(session):
                    return await session.call_tool(name, arguments)

                result = await self._with_session(_call)
                payload = _result_payload(result)
                if result.is_error:
                    raise MCPError(f"{name} failed: {str(payload)[:2000]}", safe_to_retry=_retry_hint(payload))
                return payload
            except MCPNotAuthorizedError:
                raise
            except MCPError as error:
                last_error = error
                if not (retry and error.safe_to_retry and attempt < attempts):
                    raise
            except (httpx2.HTTPError, OSError, TimeoutError) as error:
                last_error = MCPUnavailableError(f"{name}: {self.cfg.title} MCP unreachable: {error}")
                if attempt == attempts:
                    raise last_error from error
            except Exception as error:  # SDK/transport errors surface as various types
                if "401" in str(error) or "Unauthorized" in str(error):
                    raise MCPNotAuthorizedError(f"{self.cfg.title} MCP rejected the token: {error}") from error
                last_error = MCPUnavailableError(f"{name}: {error}")
                if attempt == attempts:
                    raise last_error from error
            logger.warning("%s MCP %s attempt %s/%s failed: %s", self.cfg.name, name, attempt, attempts, last_error)
            await asyncio.sleep(BACKOFF_SECONDS * attempt)
        raise last_error or MCPError(f"{name} failed")

    async def status(self) -> dict:
        """Capability probe for health/status endpoints -- never raises."""
        try:
            tools = await self.list_tools()
            return {"configured": True, "authorized": True, "tools": sorted(tools)}
        except MCPNotAuthorizedError as error:
            return {"configured": self.configured, "authorized": False, "tools": [], "error": str(error)}
        except Exception as error:
            return {"configured": self.configured, "authorized": None, "tools": [], "error": str(error)}


_clients: Dict[str, MCPClient] = {}


def get_mcp_client(name: str) -> MCPClient:
    if name not in _clients:
        _clients[name] = MCPClient(server(name))
    return _clients[name]


def set_mcp_client(name: str, client: Optional[MCPClient]) -> None:
    """Swap a server's client (tests)."""
    if client is None:
        _clients.pop(name, None)
    else:
        _clients[name] = client
