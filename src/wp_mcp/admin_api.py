"""Local-only Admin API for the s1.kmucha.pl wp-admin management plugin."""

from __future__ import annotations

import hmac
import re
import sqlite3
from typing import Any, Callable

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from wp_mcp import __version__
from wp_mcp.db import Database, SiteCredentials
from wp_mcp.wp_client import WordPressAPIError, WordPressClient

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,62}$")
ALLOWED_LOCAL_CLIENTS = {"127.0.0.1", "::1", "testclient"}


class SiteCreateRequest(BaseModel):
    slug: str = Field(..., min_length=2, max_length=63)
    name: str = Field(..., min_length=1, max_length=120)
    url: str = Field(..., min_length=8, max_length=255)
    username: str = Field(..., min_length=1, max_length=120)
    app_password: str = Field(..., min_length=1, max_length=255)
    wc_key: str = ""
    wc_secret: str = ""
    read_only: bool = False
    enabled: bool = True
    bridge_enabled: bool = True
    notes: str = ""


class SiteUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    url: str | None = Field(default=None, min_length=8, max_length=255)
    username: str | None = Field(default=None, min_length=1, max_length=120)
    app_password: str | None = None
    wc_key: str | None = None
    wc_secret: str | None = None
    read_only: bool | None = None
    enabled: bool | None = None
    bridge_enabled: bool | None = None
    notes: str | None = None


def create_admin_router(
    db: Database,
    *,
    admin_token: str,
    http_timeout: float = 20.0,
    client_factory: Callable[[SiteCredentials], WordPressClient] | None = None,
) -> APIRouter:
    """Create the /admin FastAPI router restricted to localhost + X-Admin-Token."""

    async def verify_admin(
        request: Request,
        x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    ) -> None:
        client_host = request.client.host if request.client else ""
        if client_host not in ALLOWED_LOCAL_CLIENTS:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Admin API is restricted to localhost",
            )
        if request.headers.get("x-forwarded-for"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Admin API cannot be accessed through a public proxy",
            )
        if not admin_token or admin_token.startswith("CHANGE_ME"):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="WP_MCP_ADMIN_TOKEN is not configured",
            )
        if not x_admin_token or not hmac.compare_digest(x_admin_token, admin_token):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing X-Admin-Token",
            )

    router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(verify_admin)])

    def _make_client(creds: SiteCredentials) -> WordPressClient:
        return client_factory(creds) if client_factory else WordPressClient(creds, timeout=http_timeout)

    @router.get("/status")
    async def get_status() -> dict[str, Any]:
        sites = db.list_sites(only_enabled=False)
        logs = db.list_logs(limit=20)
        return {
            "version": __version__,
            "sites_total": len(sites),
            "sites_enabled": sum(1 for s in sites if s["enabled"]),
            "sites_error": sum(1 for s in sites if s["last_status"] == "error"),
            "recent_logs_count": len(logs),
        }

    @router.get("/sites")
    async def list_sites() -> dict[str, Any]:
        return {"sites": db.list_sites(only_enabled=False)}

    @router.post("/sites", status_code=status.HTTP_201_CREATED)
    async def create_site(payload: SiteCreateRequest) -> dict[str, Any]:
        slug = payload.slug.strip().lower()
        if not SLUG_RE.match(slug):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Slug must match ^[a-z0-9][a-z0-9_-]{1,62}$",
            )
        if not payload.url.startswith(("https://", "http://")):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="URL must start with https:// or http://",
            )
        try:
            site = db.create_site(
                slug=slug,
                name=payload.name,
                url=payload.url,
                username=payload.username,
                app_password=payload.app_password,
                wc_key=payload.wc_key,
                wc_secret=payload.wc_secret,
                read_only=payload.read_only,
                enabled=payload.enabled,
                bridge_enabled=payload.bridge_enabled,
                notes=payload.notes,
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Site with slug '{slug}' already exists",
            ) from exc
        return {"site": site}

    @router.patch("/sites/{slug}")
    async def update_site(slug: str, payload: SiteUpdateRequest) -> dict[str, Any]:
        updated = db.update_site(slug.strip().lower(), **payload.model_dump(exclude_unset=True))
        if not updated:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Site not found")
        return {"site": updated}

    @router.delete("/sites/{slug}")
    async def delete_site(slug: str) -> dict[str, Any]:
        deleted = db.delete_site(slug.strip().lower())
        if not deleted:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Site not found")
        return {"deleted": True, "slug": slug.strip().lower()}

    @router.post("/sites/{slug}/test")
    async def test_site(slug: str) -> dict[str, Any]:
        creds = db.get_site_credentials(slug.strip().lower())
        if not creds:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Site not found")
        client = _make_client(creds)
        try:
            result = await client.test_connection()
            db.record_health_check(creds.slug, status="ok", error="")
            return result
        except WordPressAPIError as exc:
            db.record_health_check(creds.slug, status="error", error=exc.message)
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=exc.message) from exc

    @router.get("/sites/{slug}/health")
    async def site_health(slug: str) -> dict[str, Any]:
        creds = db.get_site_credentials(slug.strip().lower())
        if not creds:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Site not found")
        client = _make_client(creds)
        try:
            health = await client.get_bridge_health()
            plugins = await client.get_bridge_plugins()
            db.record_health_check(creds.slug, status="ok", error="")
            return {"site": creds.slug, "health": health, "plugins": plugins}
        except WordPressAPIError as exc:
            db.record_health_check(creds.slug, status="error", error=exc.message)
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=exc.message) from exc

    @router.get("/logs")
    async def list_logs(limit: int = 50, site_slug: str | None = None) -> dict[str, Any]:
        return {"logs": db.list_logs(limit=limit, site_slug=site_slug)}

    return router
