"""Tests for SQLite repository."""

from pathlib import Path
from cryptography.fernet import Fernet

from wp_mcp.crypto import SecretBox
from wp_mcp.db import Database


def _make_db(tmp_path: Path) -> Database:
    box = SecretBox(Fernet.generate_key().decode())
    return Database(tmp_path / "test.db", box)


def test_site_crud_and_secret_isolation(tmp_path: Path):
    db = _make_db(tmp_path)
    created = db.create_site(
        slug="s1",
        name="S1 Site",
        url="https://s1.kmucha.pl/",
        username="mcp-bot",
        app_password="xxxx yyyy zzzz 1234",
        read_only=True,
    )
    assert created["url"] == "https://s1.kmucha.pl"
    assert "app_password" not in created
    assert created["app_password_masked"].endswith("1234")
    assert created["read_only"] is True

    creds = db.get_site_credentials("s1")
    assert creds is not None
    assert creds.app_password == "xxxx yyyy zzzz 1234"

    updated = db.update_site("s1", read_only=False, name="S1 Updated")
    assert updated is not None
    assert updated["read_only"] is False
    assert updated["name"] == "S1 Updated"

    db.record_health_check("s1", status="ok", error="")
    fetched = db.get_site_public("s1")
    assert fetched is not None
    assert fetched["last_status"] == "ok"

    db.log_tool_call(tool_name="get_posts", site_slug="s1", status="ok", duration_ms=42, summary="count=5")
    logs = db.list_logs(site_slug="s1")
    assert len(logs) == 1
    assert logs[0]["tool_name"] == "get_posts"

    assert db.delete_site("s1") is True
    assert db.get_site_public("s1") is None
    db.close()
