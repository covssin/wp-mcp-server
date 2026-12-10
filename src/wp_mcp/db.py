"""SQLite storage for WordPress sites and MCP tool execution logs."""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from wp_mcp.crypto import SecretBox, mask_secret


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_url(url: str) -> str:
    return url.strip().rstrip("/")


@dataclass(slots=True)
class SiteCredentials:
    slug: str
    name: str
    url: str
    username: str
    app_password: str
    wc_key: str
    wc_secret: str
    read_only: bool
    enabled: bool
    bridge_enabled: bool


class Database:
    """Thread-safe SQLite repository for sites and tool audit logs."""

    def __init__(self, db_path: Path, secret_box: SecretBox) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._box = secret_box
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                PRAGMA journal_mode = WAL;
                PRAGMA foreign_keys = ON;

                CREATE TABLE IF NOT EXISTS sites (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT UNIQUE NOT NULL,
                    name TEXT NOT NULL,
                    url TEXT NOT NULL,
                    username TEXT NOT NULL,
                    app_password_enc TEXT NOT NULL,
                    wc_key_enc TEXT NOT NULL DEFAULT '',
                    wc_secret_enc TEXT NOT NULL DEFAULT '',
                    read_only INTEGER NOT NULL DEFAULT 0,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    bridge_enabled INTEGER NOT NULL DEFAULT 1,
                    notes TEXT NOT NULL DEFAULT '',
                    last_status TEXT NOT NULL DEFAULT 'unknown',
                    last_checked_at TEXT,
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tool_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    site_slug TEXT NOT NULL DEFAULT '',
                    tool_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    summary TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_tool_logs_created_at ON tool_logs(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_tool_logs_site_slug ON tool_logs(site_slug);
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _row_to_public(self, row: sqlite3.Row) -> dict[str, Any]:
        app_pw_plain = self._box.decrypt(row["app_password_enc"])
        wc_key_plain = self._box.decrypt(row["wc_key_enc"]) if row["wc_key_enc"] else ""
        return {
            "id": row["id"],
            "slug": row["slug"],
            "name": row["name"],
            "url": row["url"],
            "username": row["username"],
            "app_password_masked": mask_secret(app_pw_plain),
            "has_wc_keys": bool(wc_key_plain),
            "wc_key_masked": mask_secret(wc_key_plain) if wc_key_plain else "",
            "read_only": bool(row["read_only"]),
            "enabled": bool(row["enabled"]),
            "bridge_enabled": bool(row["bridge_enabled"]),
            "notes": row["notes"],
            "last_status": row["last_status"],
            "last_checked_at": row["last_checked_at"],
            "last_error": row["last_error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_sites(self, *, only_enabled: bool = False) -> list[dict[str, Any]]:
        query = "SELECT * FROM sites"
        if only_enabled:
            query += " WHERE enabled = 1"
        query += " ORDER BY slug ASC"
        with self._lock:
            rows = self._conn.execute(query).fetchall()
            return [self._row_to_public(r) for r in rows]

    def get_site_public(self, slug: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM sites WHERE slug = ?", (slug,)).fetchone()
            return self._row_to_public(row) if row else None

    def get_site_credentials(self, slug: str) -> SiteCredentials | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM sites WHERE slug = ?", (slug,)).fetchone()
            if not row:
                return None
            return SiteCredentials(
                slug=row["slug"],
                name=row["name"],
                url=row["url"],
                username=row["username"],
                app_password=self._box.decrypt(row["app_password_enc"]),
                wc_key=self._box.decrypt(row["wc_key_enc"]) if row["wc_key_enc"] else "",
                wc_secret=self._box.decrypt(row["wc_secret_enc"]) if row["wc_secret_enc"] else "",
                read_only=bool(row["read_only"]),
                enabled=bool(row["enabled"]),
                bridge_enabled=bool(row["bridge_enabled"]),
            )

    def create_site(
        self,
        *,
        slug: str,
        name: str,
        url: str,
        username: str,
        app_password: str,
        wc_key: str = "",
        wc_secret: str = "",
        read_only: bool = False,
        enabled: bool = True,
        bridge_enabled: bool = True,
        notes: str = "",
    ) -> dict[str, Any]:
        now = _utc_now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO sites (
                    slug, name, url, username, app_password_enc,
                    wc_key_enc, wc_secret_enc, read_only, enabled, bridge_enabled,
                    notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    slug.strip().lower(),
                    name.strip(),
                    _normalize_url(url),
                    username.strip(),
                    self._box.encrypt(app_password.strip()),
                    self._box.encrypt(wc_key.strip()) if wc_key else "",
                    self._box.encrypt(wc_secret.strip()) if wc_secret else "",
                    int(read_only),
                    int(enabled),
                    int(bridge_enabled),
                    notes,
                    now,
                    now,
                ),
            )
            self._conn.commit()
            created = self.get_site_public(slug.strip().lower())
            assert created is not None
            return created

    def update_site(self, slug: str, **fields: Any) -> dict[str, Any] | None:
        allowed_plain = {"name", "url", "username", "read_only", "enabled", "bridge_enabled", "notes"}
        updates: list[str] = []
        values: list[Any] = []

        for key, val in fields.items():
            if val is None:
                continue
            if key == "url":
                updates.append("url = ?")
                values.append(_normalize_url(str(val)))
            elif key in {"read_only", "enabled", "bridge_enabled"}:
                updates.append(f"{key} = ?")
                values.append(int(bool(val)))
            elif key in allowed_plain:
                updates.append(f"{key} = ?")
                values.append(str(val).strip() if isinstance(val, str) else val)
            elif key == "app_password" and str(val).strip():
                updates.append("app_password_enc = ?")
                values.append(self._box.encrypt(str(val).strip()))
            elif key == "wc_key":
                updates.append("wc_key_enc = ?")
                values.append(self._box.encrypt(str(val).strip()) if str(val).strip() else "")
            elif key == "wc_secret":
                updates.append("wc_secret_enc = ?")
                values.append(self._box.encrypt(str(val).strip()) if str(val).strip() else "")

        if not updates:
            return self.get_site_public(slug)

        updates.append("updated_at = ?")
        values.append(_utc_now())
        values.append(slug)

        with self._lock:
            cur = self._conn.execute(
                f"UPDATE sites SET {', '.join(updates)} WHERE slug = ?",
                values,
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            return self.get_site_public(slug)

    def delete_site(self, slug: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM sites WHERE slug = ?", (slug,))
            self._conn.commit()
            return cur.rowcount > 0

    def record_health_check(self, slug: str, *, status: str, error: str = "") -> None:
        now = _utc_now()
        with self._lock:
            self._conn.execute(
                """
                UPDATE sites
                SET last_status = ?, last_checked_at = ?, last_error = ?, updated_at = ?
                WHERE slug = ?
                """,
                (status, now, error[:500], now, slug),
            )
            self._conn.commit()

    def log_tool_call(
        self,
        *,
        tool_name: str,
        status: str,
        site_slug: str = "",
        duration_ms: int = 0,
        summary: str = "",
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO tool_logs (site_slug, tool_name, status, duration_ms, summary, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (site_slug, tool_name, status, duration_ms, summary[:1000], _utc_now()),
            )
            self._conn.commit()

    def list_logs(self, *, limit: int = 50, site_slug: str | None = None) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 500))
        with self._lock:
            if site_slug:
                rows = self._conn.execute(
                    "SELECT * FROM tool_logs WHERE site_slug = ? ORDER BY id DESC LIMIT ?",
                    (site_slug, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM tool_logs ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]
