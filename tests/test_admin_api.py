"""Tests for local Admin API and Bearer auth on /mcp."""

from pathlib import Path
import httpx
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from wp_mcp.app import create_app
from wp_mcp.config import Settings
from wp_mcp.wp_client import WordPressClient


def _mock_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/wp-json/wp/v2/users/me":
            return httpx.Response(200, json={"username": "mcp-bot", "roles": ["editor"]})
        if request.url.path == "/wp-json/km-mcp/v1/health":
            return httpx.Response(200, json={"bridge_version": "0.1.0", "wp_version": "6.7.1", "php_version": "8.3.0"})
        if request.url.path == "/wp-json/km-mcp/v1/plugins":
            return httpx.Response(200, json={"plugins": [{"name": "KM MCP Bridge", "active": True, "update_available": False}]})
        return httpx.Response(404, json={"message": "Not found"})

    return httpx.MockTransport(handler)


def _make_app(tmp_path: Path):
    settings = Settings(
        db_path=tmp_path / "admin_test.db",
        encryption_key=Fernet.generate_key().decode(),
        bearer_token="test-mcp-bearer-token",
        admin_token="test-admin-token",
    )
    transport = _mock_transport()
    return create_app(settings, client_factory=lambda creds: WordPressClient(creds, transport=transport))


def test_admin_api_auth_and_site_lifecycle(tmp_path: Path):
    app = _make_app(tmp_path)
    headers = {"X-Admin-Token": "test-admin-token"}

    with TestClient(app) as client:
        # Liveness check
        assert client.get("/healthz").status_code == 200

        # Unauthorized without token
        assert client.get("/admin/sites").status_code == 401

        # Blocked if X-Forwarded-For is present
        assert client.get("/admin/sites", headers={**headers, "X-Forwarded-For": "1.2.3.4"}).status_code == 403

        # Create site
        resp = client.post(
            "/admin/sites",
            headers=headers,
            json={
                "slug": "blog-one",
                "name": "Blog One",
                "url": "https://blog1.example.com",
                "username": "mcp-bot",
                "app_password": "abcd efgh ijkl 9999",
            },
        )
        assert resp.status_code == 201
        assert resp.json()["site"]["app_password_masked"].endswith("9999")

        # Test connection
        test_resp = client.post("/admin/sites/blog-one/test", headers=headers)
        assert test_resp.status_code == 200
        assert test_resp.json()["bridge_available"] is True
        assert test_resp.json()["wp_version"] == "6.7.1"

        # Health endpoint
        health_resp = client.get("/admin/sites/blog-one/health", headers=headers)
        assert health_resp.status_code == 200
        assert health_resp.json()["plugins"]["plugins"][0]["name"] == "KM MCP Bridge"

        # Status summary
        status_resp = client.get("/admin/status", headers=headers)
        assert status_resp.status_code == 200
        assert status_resp.json()["sites_total"] == 1


def test_mcp_bearer_auth_enforced(tmp_path: Path):
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        unauth = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        assert unauth.status_code == 401

        wrong = client.post(
            "/mcp",
            headers={"Authorization": "Bearer wrong-token"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        )
        assert wrong.status_code == 401

        init_resp = client.post(
            "/mcp",
            headers={
                "Authorization": "Bearer test-mcp-bearer-token",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1.0"},
                },
            },
        )
        assert init_resp.status_code == 200
        assert "wp-multisite-mcp" in init_resp.text
