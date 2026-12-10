"""Async WordPress REST API, Bridge plugin, and WooCommerce client."""

from __future__ import annotations

from typing import Any
import httpx

from wp_mcp.db import SiteCredentials


class WordPressAPIError(Exception):
    """Raised when a WordPress REST API call fails."""

    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        self.message = message
        super().__init__(f"WordPress API error ({status_code}): {message}")


class WordPressClient:
    """Thin async HTTP client for a single configured WordPress site."""

    def __init__(
        self,
        creds: SiteCredentials,
        *,
        timeout: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.creds = creds
        self._timeout = timeout
        self._transport = transport

    def _make_client(self, *, use_wc_auth: bool = False) -> httpx.AsyncClient:
        if use_wc_auth and self.creds.wc_key and self.creds.wc_secret:
            auth = httpx.BasicAuth(self.creds.wc_key, self.creds.wc_secret)
        else:
            auth = httpx.BasicAuth(self.creds.username, self.creds.app_password)

        return httpx.AsyncClient(
            base_url=self.creds.url,
            auth=auth,
            timeout=self._timeout,
            headers={"Accept": "application/json", "User-Agent": "wp-mcp-server/0.1.0"},
            transport=self._transport,
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        use_wc_auth: bool = False,
    ) -> Any:
        async with self._make_client(use_wc_auth=use_wc_auth) as client:
            try:
                resp = await client.request(method, path, params=params, json=json_body)
            except httpx.HTTPError as exc:
                raise WordPressAPIError(502, f"Network error contacting {self.creds.url}: {exc}") from exc

        if resp.status_code >= 400:
            detail = resp.text[:400]
            try:
                payload = resp.json()
                if isinstance(payload, dict) and "message" in payload:
                    detail = str(payload["message"])
            except Exception:
                pass
            raise WordPressAPIError(resp.status_code, detail)

        if not resp.content:
            return {}
        return resp.json()

    async def test_connection(self) -> dict[str, Any]:
        """Verify REST API authentication and optionally check Bridge plugin availability."""
        me = await self._request("GET", "/wp-json/wp/v2/users/me", params={"context": "edit"})
        result: dict[str, Any] = {
            "connected": True,
            "site": self.creds.slug,
            "url": self.creds.url,
            "user": me.get("username") or me.get("name") or self.creds.username,
            "roles": me.get("roles", []),
            "bridge_available": False,
        }
        if self.creds.bridge_enabled:
            try:
                health = await self.get_bridge_health()
                result["bridge_available"] = True
                result["bridge_version"] = health.get("bridge_version", "unknown")
                result["wp_version"] = health.get("wp_version")
                result["php_version"] = health.get("php_version")
            except WordPressAPIError as exc:
                result["bridge_error"] = exc.message
        return result

    # --- Standard WordPress REST API (v2) ---

    async def get_post_types(self) -> dict[str, Any]:
        return await self._request("GET", "/wp-json/wp/v2/types")

    async def get_posts(
        self,
        *,
        post_type: str = "posts",
        status: str = "any",
        search: str = "",
        per_page: int = 10,
        page: int = 1,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "per_page": max(1, min(per_page, 100)),
            "page": max(1, page),
            "status": status,
        }
        if search:
            params["search"] = search
        data = await self._request("GET", f"/wp-json/wp/v2/{post_type}", params=params)
        return data if isinstance(data, list) else []

    async def get_post(self, post_id: int, *, post_type: str = "posts") -> dict[str, Any]:
        return await self._request(
            "GET",
            f"/wp-json/wp/v2/{post_type}/{post_id}",
            params={"context": "edit"},
        )

    async def create_post(
        self,
        *,
        post_type: str = "posts",
        title: str,
        content: str = "",
        status: str = "draft",
        excerpt: str | None = None,
        slug: str | None = None,
        categories: list[int] | None = None,
        tags: list[int] | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "title": title,
            "content": content,
            "status": status,
        }
        if excerpt is not None:
            body["excerpt"] = excerpt
        if slug is not None:
            body["slug"] = slug
        if categories is not None:
            body["categories"] = categories
        if tags is not None:
            body["tags"] = tags
        if meta is not None:
            body["meta"] = meta
        return await self._request("POST", f"/wp-json/wp/v2/{post_type}", json_body=body)

    async def update_post(
        self,
        post_id: int,
        *,
        post_type: str = "posts",
        title: str | None = None,
        content: str | None = None,
        status: str | None = None,
        excerpt: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if title is not None:
            body["title"] = title
        if content is not None:
            body["content"] = content
        if status is not None:
            body["status"] = status
        if excerpt is not None:
            body["excerpt"] = excerpt
        if meta is not None:
            body["meta"] = meta
        return await self._request("POST", f"/wp-json/wp/v2/{post_type}/{post_id}", json_body=body)

    async def delete_post(
        self,
        post_id: int,
        *,
        post_type: str = "posts",
        force: bool = False,
    ) -> dict[str, Any]:
        params = {"force": "true"} if force else None
        return await self._request("DELETE", f"/wp-json/wp/v2/{post_type}/{post_id}", params=params)

    # --- KM MCP Bridge Plugin (/wp-json/km-mcp/v1/...) ---

    async def get_bridge_health(self) -> dict[str, Any]:
        return await self._request("GET", "/wp-json/km-mcp/v1/health")

    async def get_bridge_plugins(self) -> dict[str, Any]:
        return await self._request("GET", "/wp-json/km-mcp/v1/plugins")

    async def clear_bridge_cache(self) -> dict[str, Any]:
        return await self._request("POST", "/wp-json/km-mcp/v1/cache/clear")

    async def update_acf_fields(self, post_id: int, fields: dict[str, Any]) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/wp-json/km-mcp/v1/acf/{post_id}",
            json_body={"fields": fields},
        )

    # --- WooCommerce REST API v3 (/wp-json/wc/v3/...) ---

    async def wc_list_products(
        self,
        *,
        per_page: int = 10,
        page: int = 1,
        search: str = "",
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "per_page": max(1, min(per_page, 100)),
            "page": max(1, page),
        }
        if search:
            params["search"] = search
        data = await self._request("GET", "/wp-json/wc/v3/products", params=params, use_wc_auth=True)
        return data if isinstance(data, list) else []

    async def wc_update_product(self, product_id: int, data: dict[str, Any]) -> dict[str, Any]:
        return await self._request(
            "PUT",
            f"/wp-json/wc/v3/products/{product_id}",
            json_body=data,
            use_wc_auth=True,
        )

    async def wc_list_orders(
        self,
        *,
        per_page: int = 10,
        page: int = 1,
        status: str = "any",
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "per_page": max(1, min(per_page, 100)),
            "page": max(1, page),
            "status": status,
        }
        data = await self._request("GET", "/wp-json/wc/v3/orders", params=params, use_wc_auth=True)
        return data if isinstance(data, list) else []
