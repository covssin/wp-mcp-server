"""MCPServer instance and WordPress multi-site tools."""

from __future__ import annotations

import time
from typing import Any, Callable, Awaitable

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from wp_mcp.db import Database, SiteCredentials
from wp_mcp.wp_client import WordPressAPIError, WordPressClient


def create_mcp_server(
    db: Database,
    *,
    http_timeout: float = 20.0,
    client_factory: Callable[[SiteCredentials], WordPressClient] | None = None,
) -> MCPServer:
    """Create and configure the multi-site WordPress MCPServer."""

    mcp = MCPServer(
        name="wp-multisite-mcp",
        version="0.1.0",
        instructions=(
            "Multi-site WordPress MCP server. Use `list_sites` first to see available site slugs. "
            "Respect read-only sites and confirm destructive actions (publishing, deleting, price changes, cache clear)."
        ),
    )

    def _get_client(site_slug: str, *, require_write: bool = False) -> tuple[SiteCredentials, WordPressClient]:
        creds = db.get_site_credentials(site_slug)
        if not creds:
            raise ToolError(f"Unknown site '{site_slug}'. Call list_sites to inspect configured sites.")
        if not creds.enabled:
            raise ToolError(f"Site '{site_slug}' is currently disabled in the MCP panel.")
        if require_write and creds.read_only:
            raise ToolError(f"Site '{site_slug}' is configured as read-only; write operations are blocked.")
        client = client_factory(creds) if client_factory else WordPressClient(creds, timeout=http_timeout)
        return creds, client

    async def _run_tool(
        tool_name: str,
        site: str,
        fn: Callable[[WordPressClient, SiteCredentials], Awaitable[Any]],
        *,
        require_write: bool = False,
        summary_fn: Callable[[Any], str] | None = None,
    ) -> Any:
        site_slug = site.strip().lower()
        t0 = time.monotonic()
        try:
            creds, client = _get_client(site_slug, require_write=require_write)
            result = await fn(client, creds)
            ms = int((time.monotonic() - t0) * 1000)
            summary = summary_fn(result) if summary_fn else "ok"
            db.log_tool_call(
                tool_name=tool_name,
                site_slug=creds.slug,
                status="ok",
                duration_ms=ms,
                summary=summary,
            )
            return result
        except (ToolError, ValueError, WordPressAPIError) as exc:
            ms = int((time.monotonic() - t0) * 1000)
            db.log_tool_call(
                tool_name=tool_name,
                site_slug=site_slug,
                status="error",
                duration_ms=ms,
                summary=str(exc),
            )
            if isinstance(exc, ToolError):
                raise
            raise ToolError(str(exc)) from exc

    @mcp.tool(
        description="List all configured WordPress sites with their slug, URL, read-only flag, and last health status.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    async def list_sites(include_disabled: bool = False) -> list[dict[str, Any]]:
        sites = db.list_sites(only_enabled=not include_disabled)
        return [
            {
                "slug": s["slug"],
                "name": s["name"],
                "url": s["url"],
                "read_only": s["read_only"],
                "enabled": s["enabled"],
                "bridge_enabled": s["bridge_enabled"],
                "last_status": s["last_status"],
                "last_checked_at": s["last_checked_at"],
            }
            for s in sites
        ]

    @mcp.tool(
        description="Test REST API authentication and Bridge plugin availability on a WordPress site.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    async def test_site(site: str) -> dict[str, Any]:
        async def _op(client: WordPressClient, creds: SiteCredentials) -> dict[str, Any]:
            try:
                res = await client.test_connection()
                db.record_health_check(creds.slug, status="ok", error="")
                return res
            except Exception as exc:
                db.record_health_check(creds.slug, status="error", error=str(exc))
                raise

        return await _run_tool("test_site", site, _op, summary_fn=lambda r: f"user={r.get('user')}")

    @mcp.tool(
        description="Get WordPress installation health (WP/PHP/DB versions, Site Health, WP-Cron, debug mode) via KM MCP Bridge plugin.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    async def get_site_health(site: str) -> dict[str, Any]:
        return await _run_tool("get_site_health", site, lambda client, _: client.get_bridge_health())

    @mcp.tool(
        description="List installed WordPress plugins, their active status, and available updates via KM MCP Bridge plugin.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    async def get_plugins(site: str) -> dict[str, Any]:
        return await _run_tool("get_plugins", site, lambda client, _: client.get_bridge_plugins())

    @mcp.tool(
        description="List registered public/REST WordPress post types (including CPTs) on the target site.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    async def get_post_types(site: str) -> dict[str, Any]:
        return await _run_tool("get_post_types", site, lambda client, _: client.get_post_types())

    @mcp.tool(
        description="Fetch posts, pages, or custom post types from a WordPress site.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    async def get_posts(
        site: str,
        post_type: str = "posts",
        status: str = "any",
        search: str = "",
        per_page: int = 10,
        page: int = 1,
    ) -> list[dict[str, Any]]:
        async def _op(client: WordPressClient, _: SiteCredentials) -> list[dict[str, Any]]:
            items = await client.get_posts(
                post_type=post_type,
                status=status,
                search=search,
                per_page=per_page,
                page=page,
            )
            return [
                {
                    "id": item.get("id"),
                    "type": item.get("type"),
                    "status": item.get("status"),
                    "slug": item.get("slug"),
                    "link": item.get("link"),
                    "title": (item.get("title") or {}).get("rendered") if isinstance(item.get("title"), dict) else item.get("title"),
                    "modified": item.get("modified"),
                }
                for item in items
            ]

        return await _run_tool("get_posts", site, _op, summary_fn=lambda r: f"count={len(r)}")

    @mcp.tool(
        description="Fetch full details (including raw/rendered content and ACF/meta if exposed) of a single WordPress post/page/CPT.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    async def get_post(site: str, post_id: int, post_type: str = "posts") -> dict[str, Any]:
        return await _run_tool(
            "get_post",
            site,
            lambda client, _: client.get_post(post_id, post_type=post_type),
            summary_fn=lambda r: f"id={r.get('id')}",
        )

    @mcp.tool(
        description="Create a new draft post, page, or CPT item on a WordPress site.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False),
    )
    async def create_draft(
        site: str,
        title: str,
        content: str = "",
        post_type: str = "posts",
        excerpt: str | None = None,
        slug: str | None = None,
        categories: list[int] | None = None,
        tags: list[int] | None = None,
    ) -> dict[str, Any]:
        return await _run_tool(
            "create_draft",
            site,
            lambda client, _: client.create_post(
                post_type=post_type,
                title=title,
                content=content,
                status="draft",
                excerpt=excerpt,
                slug=slug,
                categories=categories,
                tags=tags,
            ),
            require_write=True,
            summary_fn=lambda r: f"created id={r.get('id')}",
        )

    @mcp.tool(
        description="Update an existing WordPress post, page, or CPT item. Changing status to 'publish' publishes live content.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
    )
    async def update_post(
        site: str,
        post_id: int,
        post_type: str = "posts",
        title: str | None = None,
        content: str | None = None,
        status: str | None = None,
        excerpt: str | None = None,
    ) -> dict[str, Any]:
        return await _run_tool(
            "update_post",
            site,
            lambda client, _: client.update_post(
                post_id,
                post_type=post_type,
                title=title,
                content=content,
                status=status,
                excerpt=excerpt,
            ),
            require_write=True,
            summary_fn=lambda r: f"updated id={r.get('id')} status={r.get('status')}",
        )

    @mcp.tool(
        description="Move a WordPress post/page/CPT to trash, or permanently delete it when force=True.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
    )
    async def delete_post(
        site: str,
        post_id: int,
        post_type: str = "posts",
        force: bool = False,
    ) -> dict[str, Any]:
        return await _run_tool(
            "delete_post",
            site,
            lambda client, _: client.delete_post(post_id, post_type=post_type, force=force),
            require_write=True,
            summary_fn=lambda _: f"deleted id={post_id} force={force}",
        )

    @mcp.tool(
        description="Update ACF (Advanced Custom Fields) values on a post via the KM MCP Bridge plugin.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
    )
    async def update_acf_fields(site: str, post_id: int, fields: dict[str, Any]) -> dict[str, Any]:
        return await _run_tool(
            "update_acf_fields",
            site,
            lambda client, _: client.update_acf_fields(post_id, fields),
            require_write=True,
            summary_fn=lambda _: f"updated acf post_id={post_id}",
        )

    @mcp.tool(
        description="Clear WordPress page/object cache via the KM MCP Bridge plugin.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
    )
    async def clear_site_cache(site: str) -> dict[str, Any]:
        return await _run_tool(
            "clear_site_cache",
            site,
            lambda client, _: client.clear_bridge_cache(),
            require_write=True,
        )

    @mcp.tool(
        description="List WooCommerce products on a site.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    async def wc_list_products(
        site: str,
        per_page: int = 10,
        page: int = 1,
        search: str = "",
    ) -> list[dict[str, Any]]:
        return await _run_tool(
            "wc_list_products",
            site,
            lambda client, _: client.wc_list_products(per_page=per_page, page=page, search=search),
            summary_fn=lambda r: f"products={len(r)}",
        )

    @mcp.tool(
        description="Update a WooCommerce product (e.g. price, stock, status, description).",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
    )
    async def wc_update_product(
        site: str,
        product_id: int,
        data: dict[str, Any],
    ) -> dict[str, Any]:
        return await _run_tool(
            "wc_update_product",
            site,
            lambda client, _: client.wc_update_product(product_id, data),
            require_write=True,
            summary_fn=lambda r: f"updated product_id={r.get('id')}",
        )

    @mcp.tool(
        description="List WooCommerce orders on a site.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    async def wc_list_orders(
        site: str,
        per_page: int = 10,
        page: int = 1,
        status: str = "any",
    ) -> list[dict[str, Any]]:
        return await _run_tool(
            "wc_list_orders",
            site,
            lambda client, _: client.wc_list_orders(per_page=per_page, page=page, status=status),
            summary_fn=lambda r: f"orders={len(r)}",
        )

    return mcp
