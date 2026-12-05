"""FastAPI application for the web platform."""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from config.settings import settings
from sdlc_platform.api import routes_designs, routes_features, routes_integrations, routes_knowledge
from sdlc_platform.services.auth import dev_auth_active
from sdlc_platform.services.errors import DomainError
from sdlc_platform.workflow.runner import runner

logger = logging.getLogger(__name__)


def create_app(*, manage_runner: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if manage_runner:
            await runner.setup()
            await runner.recover()
        if dev_auth_active():
            logger.warning("PLATFORM_API_TOKENS is empty -- development auth is ON (every request is a local admin).")
        yield
        if manage_runner:
            await runner.close()

    app = FastAPI(title="SDLC Platform API", version="1.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.csv(settings.web_allowed_origins),
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.exception_handler(DomainError)
    async def domain_error(_: Request, error: DomainError):
        return JSONResponse(status_code=error.status_code, content={"detail": str(error)})

    @app.exception_handler(KeyError)
    async def key_error(_: Request, error: KeyError):  # unknown stage keys from the registry
        return JSONResponse(status_code=404, content={"detail": str(error).strip("'\"")})

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok"}

    app.include_router(routes_features.router)
    app.include_router(routes_designs.router)
    app.include_router(routes_knowledge.router)
    app.include_router(routes_integrations.router)
    return app
