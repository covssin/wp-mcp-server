#!/usr/bin/env bash
set -euo pipefail

# Deployment script for wp-mcp-server on Ubuntu 24.04 (Oracle Free Tier)
APP_DIR="/opt/wp-mcp-server"
USER="ubuntu"
GROUP="ubuntu"

echo "=== [1/6] Creating app directory at ${APP_DIR} ==="
sudo mkdir -p "${APP_DIR}" "${APP_DIR}/data"
sudo chown -R "${USER}:${GROUP}" "${APP_DIR}"

echo "=== [2/6] Copying server files ==="
cp -r src pyproject.toml README.md "${APP_DIR}/"

if [ ! -f "${APP_DIR}/.env" ]; then
    echo "Creating new ${APP_DIR}/.env configuration..."
    ENC_KEY=$(python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" 2>/dev/null || openssl rand -base64 32)
    BEARER_TOKEN=$(openssl rand -hex 24)
    ADMIN_TOKEN=$(openssl rand -hex 24)

    cat <<EOF > "${APP_DIR}/.env"
WP_MCP_HOST=127.0.0.1
WP_MCP_PORT=8765
WP_MCP_DB_PATH=${APP_DIR}/data/wp_mcp.db
WP_MCP_ENCRYPTION_KEY=${ENC_KEY}
WP_MCP_BEARER_TOKEN=${BEARER_TOKEN}
WP_MCP_ADMIN_TOKEN=${ADMIN_TOKEN}
WP_MCP_HTTP_TIMEOUT=20.0
EOF
    chmod 600 "${APP_DIR}/.env"
    echo "Generated new .env with random tokens and encryption key."
    echo ">> Bearer Token (for Antigravity/Claude): ${BEARER_TOKEN}"
    echo ">> Admin Token (for wp-admin plugin):    ${ADMIN_TOKEN}"
fi

echo "=== [3/6] Setting up Python virtual environment ==="
if [ ! -d "${APP_DIR}/.venv" ]; then
    python3 -m venv "${APP_DIR}/.venv"
fi

"${APP_DIR}/.venv/bin/pip" install --upgrade pip
"${APP_DIR}/.venv/bin/pip" install -e "${APP_DIR}"

echo "=== [4/6] Installing systemd service ==="
sudo cp deploy/wp-mcp.service /etc/systemd/system/wp-mcp.service
sudo systemctl daemon-reload
sudo systemctl enable wp-mcp.service
sudo systemctl restart wp-mcp.service

echo "=== [5/6] Verifying service status ==="
sleep 2
sudo systemctl status wp-mcp.service --no-pager

echo "=== [6/6] Testing local health endpoint ==="
curl -s http://127.0.0.1:8765/healthz || true
echo ""
echo "=== Deployment Complete ==="
