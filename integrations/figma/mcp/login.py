"""Backwards-compatible alias: `python -m integrations.figma.mcp.login`
== `python -m integrations.mcp.login figma`."""
import asyncio

from integrations.mcp.login import login

if __name__ == "__main__":
    asyncio.run(login("figma"))
