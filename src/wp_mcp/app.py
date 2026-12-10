"""ASGI application combining Streamable HTTP MCP endpoint and local Admin API."""

from __future__ import annotations

import hmac
from contextlib import asynccontextmanager
from typing import Callable

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from mcp.server.transport_security import TransportSecuritySettings

from wp_mcp import __version__
from wp_mcp.admin_api import create_admin_router
from wp_mcp.config import Settings, get_settings
from wp_mcp.crypto import SecretBox
from wp_mcp.db import Database, SiteCredentials
from wp_mcp.mcp_tools import create_mcp_server
from wp_mcp.wp_client import WordPressClient


def create_app(
    settings: Settings | None = None,
    *,
    client_factory: Callable[[SiteCredentials], WordPressClient] | None = None,
) -> FastAPI:
    cfg = settings or get_settings()

    if not cfg.bearer_token or cfg.bearer_token.startswith("CHANGE_ME"):
        raise ValueError("WP_MCP_BEARER_TOKEN is missing or uninitialized")
    if not cfg.admin_token or cfg.admin_token.startswith("CHANGE_ME"):
        raise ValueError("WP_MCP_ADMIN_TOKEN is missing or uninitialized")

    secret_box = SecretBox(cfg.encryption_key)
    db = Database(cfg.db_path, secret_box)

    mcp = create_mcp_server(db, http_timeout=cfg.http_timeout, client_factory=client_factory)
    mcp_http_app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async with mcp.session_manager.run():
            yield
        db.close()

    app = FastAPI(
        title="WordPress Multi-site MCP Server",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.middleware("http")
    async def mcp_bearer_auth(request: Request, call_next):
        if request.url.path == "/mcp" or request.url.path.startswith("/mcp/"):
            auth_header = request.headers.get("authorization", "")
            scheme, _, token = auth_header.partition(" ")
            if scheme.lower() != "bearer" or not token or not hmac.compare_digest(token, cfg.bearer_token):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Invalid or missing Bearer token"},
                    headers={"WWW-Authenticate": "Bearer"},
                )
        return await call_next(request)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    app.include_router(
        create_admin_router(
            db,
            admin_token=cfg.admin_token,
            http_timeout=cfg.http_timeout,
            client_factory=client_factory,
        )
    )

    app.mount("/", mcp_http_app)
    return app


def main() -> None:
    cfg = get_settings()
    app = create_app(cfg)
    uvicorn.run(
        app,
        host=cfg.host,
        port=cfg.port,
        workers=1,
        log_level="info",
    )


if __name__ == "__main__":
    main()
