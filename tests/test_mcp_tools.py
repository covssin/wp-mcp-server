"""Tests for MCP tools and read-only enforcement."""

import json
from pathlib import Path
import httpx
import pytest
from cryptography.fernet import Fernet

from wp_mcp.crypto import SecretBox
from wp_mcp.db import Database
from wp_mcp.mcp_tools import create_mcp_server
from wp_mcp.wp_client import WordPressClient


def _mock_wp_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/wp-json/wp/v2/posts" and request.method == "GET":
            return httpx.Response(
                200,
                json=[{"id": 10, "type": "post", "status": "publish", "slug": "hello", "link": "https://s1.kmucha.pl/hello", "title": {"rendered": "Hello"}, "modified": "2026-12-01T10:00:00"}],
            )
        if path == "/wp-json/wp/v2/posts" and request.method == "POST":
            body = request.read().decode()
            return httpx.Response(201, json={"id": 11, "status": "draft", "raw_req": body})
        if path == "/wp-json/km-mcp/v1/health":
            return httpx.Response(200, json={"wp_version": "6.7.1", "php_version": "8.3.0"})
        if path == "/wp-json/wc/v3/products":
            return httpx.Response(200, json=[{"id": 55, "name": "Test Product", "price": "99.00"}])
        return httpx.Response(404, json={"message": f"Unhandled {request.method} {path}"})

    return httpx.MockTransport(handler)


def _decode_result(res) -> object:
    if getattr(res, "structured_content", None) is not None:
        return res.structured_content
    text = res.content[0].text
    return json.loads(text)


@pytest.mark.asyncio
async def test_mcp_tools_and_readonly_guard(tmp_path: Path):
    db = Database(tmp_path / "tools.db", SecretBox(Fernet.generate_key().decode()))
    db.create_site(
        slug="ro-site",
        name="Read Only Site",
        url="https://ro.example.com",
        username="bot",
        app_password="pw1",
        read_only=True,
    )
    db.create_site(
        slug="rw-site",
        name="Read Write Site",
        url="https://rw.example.com",
        username="bot",
        app_password="pw2",
        read_only=False,
    )

    transport = _mock_wp_transport()
    mcp = create_mcp_server(db, client_factory=lambda creds: WordPressClient(creds, transport=transport))

    # List tools registered on MCPServer
    tools = await mcp.list_tools()
    tool_names = {t.name for t in tools}
    assert {"list_sites", "get_posts", "create_draft", "get_site_health", "get_plugins", "wc_list_products"} <= tool_names

    # list_sites
    sites_call = await mcp.call_tool("list_sites", {})
    assert not sites_call.is_error
    sites_data = _decode_result(sites_call)
    sites_list = sites_data["result"] if isinstance(sites_data, dict) and "result" in sites_data else sites_data
    assert len(sites_list) == 2

    # get_posts on read-only site succeeds
    posts_call = await mcp.call_tool("get_posts", {"site": "ro-site"})
    assert not posts_call.is_error
    posts_data = _decode_result(posts_call)
    posts_list = posts_data["result"] if isinstance(posts_data, dict) and "result" in posts_data else posts_data
    assert posts_list[0]["title"] == "Hello"

    # create_draft on read-only site is blocked
    with pytest.raises(Exception, match="read-only"):
        await mcp.call_tool("create_draft", {"site": "ro-site", "title": "Blocked"})

    # create_draft on read-write site succeeds
    draft_call = await mcp.call_tool("create_draft", {"site": "rw-site", "title": "New Draft"})
    assert not draft_call.is_error
    draft_data = _decode_result(draft_call)
    assert draft_data["id"] == 11
    assert draft_data["status"] == "draft"

    # wc_list_products
    wc_call = await mcp.call_tool("wc_list_products", {"site": "rw-site"})
    assert not wc_call.is_error
    wc_data = _decode_result(wc_call)
    wc_list = wc_data["result"] if isinstance(wc_data, dict) and "result" in wc_data else wc_data
    assert wc_list[0]["name"] == "Test Product"

    # Audit logs recorded
    logs = db.list_logs(limit=10)
    assert len(logs) >= 4
    db.close()
