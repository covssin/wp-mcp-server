# Multi-site WordPress MCP Server (`wp-mcp-server`)

Lightweight, secure, multi-site **Model Context Protocol (MCP)** server for managing WordPress installations with AI agents (Google Antigravity, Claude, Cursor) and local administration from `wp-admin` on `s1.kmucha.pl`.

---

## Features

1. **Multi-site WordPress Management:**
   - Manage multiple independent WordPress sites via standard REST API (`/wp-json/wp/v2/`).
   - Read & write posts, pages, CPTs, categories, tags, and media.
   - Per-site `read_only` guard to prevent unintentional modifications.
   - Dangerous operations (publishing, deleting, price changes, cache clearance) marked with `destructiveHint=True`.

2. **WordPress Health & Plugins Monitoring (KM Bridge):**
   - Check WordPress, PHP, and database versions, Site Health status, WP-Cron status, and debug mode via `/wp-json/km-mcp/v1/health`.
   - List active/inactive plugins and pending updates via `/wp-json/km-mcp/v1/plugins`.
   - Purge page/object cache via `/wp-json/km-mcp/v1/cache/clear`.
   - Update ACF (Advanced Custom Fields) values.

3. **WooCommerce Integration:**
   - List and search products and orders.
   - Update product pricing, stock, and descriptions with dedicated API credentials.

4. **Security & Zero Leaks:**
   - *Application Passwords* and WooCommerce keys are encrypted using **Fernet (AES-128-CBC + HMAC-SHA256)** and stored only inside SQLite on the Python server.
   - Passwords returned to the admin UI are always masked (e.g. `********1234`).
   - `/mcp` endpoint uses **Streamable HTTP** over HTTPS protected by a Bearer token.
   - `/admin` API binds only to `127.0.0.1` and requires `X-Admin-Token` + loopback client (rejects any proxy header).

5. **Resource Efficiency:**
   - Single Python process (`uvicorn`), consumes ~**40–80 MB RAM**.
   - Built for Oracle Cloud Free Tier 1 GB RAM instances (strictly fits alongside existing services).

---

## Local Development & Testing

```bash
# 1. Activate virtualenv
.venv\Scripts\activate

# 2. Run test suite
pytest -v tests

# 3. Start local development server
python -m wp_mcp.app
```

---

## Production Deployment on `kmucha-rd1-2606`

1. Copy `mcp-server/` to the server:
   ```bash
   scp -r mcp-server ubuntu@89.168.85.74:/tmp/mcp-server
   ```
2. Run deployment script:
   ```bash
   ssh ubuntu@89.168.85.74 "cd /tmp/mcp-server && bash deploy/deploy.sh"
   ```
3. Add Nginx reverse proxy snippet from `deploy/nginx-mcp.conf` to `/etc/nginx/sites-enabled/s1-wordpress` and reload Nginx:
   ```bash
   sudo nginx -t && sudo systemctl reload nginx
   ```

---

## Antigravity MCP Configuration (`mcp_config.json`)

To connect Antigravity to the remote server over Streamable HTTP:

```json
{
  "mcpServers": {
    "wp-multisite": {
      "url": "https://s1.kmucha.pl/mcp",
      "headers": {
        "Authorization": "Bearer YOUR_WP_MCP_BEARER_TOKEN"
      }
    }
  }
}
```

Or for local command execution:
```json
{
  "mcpServers": {
    "wp-multisite": {
      "command": "/opt/wp-mcp-server/.venv/bin/python",
      "args": ["-m", "wp_mcp.app"]
    }
  }
}
```
