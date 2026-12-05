"""One-time OAuth login so the backend can call an MCP server.

    python -m integrations.mcp.login figma
    python -m integrations.mcp.login atlassian

Opens the server's consent page in a browser, receives the authorisation
code on a local loopback callback, stores the refreshable token, then prints
the tools the server exposes to this account.
"""
import asyncio
import sys
import webbrowser
from urllib.parse import parse_qs, urlparse

import httpx2
from mcp.client.auth import OAuthClientProvider
from mcp.shared.auth import AuthorizationCodeResult

from config.settings import settings
from integrations.mcp.client import FileTokenStorage, MCPClient, client_metadata
from integrations.mcp.servers import SERVER_NAMES, MCPServer, server


async def _wait_for_callback(cfg: MCPServer) -> AuthorizationCodeResult:
    loop = asyncio.get_running_loop()
    future: asyncio.Future = loop.create_future()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        request_line = (await reader.readline()).decode("latin-1")
        while (await reader.readline()) not in (b"\r\n", b""):
            pass
        target = request_line.split(" ")[1] if " " in request_line else "/"
        parsed = urlparse(target)
        params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        ok = parsed.path == cfg.callback_path and "code" in params
        body = f"{cfg.title} authorised. You can close this tab." if ok else f"Authorisation failed: {params.get('error', 'no code')}"
        writer.write(f"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: {len(body)}\r\n\r\n{body}".encode())
        await writer.drain()
        writer.close()
        if parsed.path == cfg.callback_path and not future.done():
            if ok:
                future.set_result(AuthorizationCodeResult(code=params["code"], state=params.get("state"), iss=params.get("iss")))
            else:
                future.set_exception(RuntimeError(params.get("error_description") or params.get("error") or "no code"))

    listener = await asyncio.start_server(handle, "127.0.0.1", settings.mcp_callback_port)
    async with listener:
        return await asyncio.wait_for(future, timeout=300)


async def login(name: str) -> None:
    cfg = server(name)
    storage = FileTokenStorage(cfg.token_file)

    async def redirect(url: str) -> None:
        print(f"\nOpening the {cfg.title} consent page:\n  {url}\n")
        webbrowser.open(url)

    provider = OAuthClientProvider(server_url=cfg.url, client_metadata=client_metadata(cfg), storage=storage,
                                   redirect_handler=redirect, callback_handler=lambda: _wait_for_callback(cfg))
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with httpx2.AsyncClient(auth=provider, timeout=httpx2.Timeout(30.0, read=300.0)) as http_client:
        async with streamable_http_client(cfg.url, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                await session.list_tools()
    tools = await MCPClient(cfg, storage).list_tools()
    print(f"Authorised {cfg.title}. Token stored in {storage.path}.")
    print(f"{len(tools)} tools available:")
    for tool in sorted(tools):
        print(f"  - {tool}")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in SERVER_NAMES:
        sys.exit(f"usage: python -m integrations.mcp.login {{{' | '.join(SERVER_NAMES)}}}")
    asyncio.run(login(sys.argv[1]))
