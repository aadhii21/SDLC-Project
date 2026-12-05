"""Platform API entry point (web app backend).

Run with:
    uvicorn api.main:app --port 8787 --reload      (or scripts/run_api.sh)

The previous Figma-plugin job service that lived here was removed: Figma is
now reached through the official Figma MCP server (integrations/figma/).
"""
import config.logging  # noqa: F401 -- side effect: configures root logger format/level for this process
from config.settings import settings
from sdlc_platform.api.app import create_app

app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=settings.api_port)
