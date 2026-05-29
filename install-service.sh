#!/bin/bash
# ============================================================
#  Callbot — Service Installer
#  Run this AFTER you have already set up and tested the app
#  (i.e. python app.py works and you can log in via browser)
# ============================================================

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="callbot"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
CURRENT_USER="$(whoami)"

echo ""
echo "  Callbot Service Installer"
echo "  Install path: $SCRIPT_DIR"
echo "  Running as:   $CURRENT_USER"
echo ""

# Check we are not root (service should run as your user)
if [ "$EUID" -eq 0 ]; then
    echo "ERROR: Do not run this as root. Run as your normal user with sudo available."
    exit 1
fi

# Check venv exists
if [ ! -f "$SCRIPT_DIR/venv/bin/python" ]; then
    echo "ERROR: Virtual environment not found."
    echo "  Run setup first:"
    echo "    cd $SCRIPT_DIR"
    echo "    python3 -m venv venv"
    echo "    source venv/bin/activate"
    echo "    pip install -r requirements.txt"
    exit 1
fi

# Check .env is configured
if grep -q "put_your_api_id_here" "$SCRIPT_DIR/.env" 2>/dev/null; then
    echo "ERROR: .env is not configured yet."
    echo "  Edit .env and set your API_ID and API_HASH first."
    exit 1
fi

echo "Writing service file to $SERVICE_FILE ..."

sudo tee "$SERVICE_FILE" > /dev/null <<EOF
[Unit]
Description=Telegram Caller Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=${SCRIPT_DIR}
ExecStart=${SCRIPT_DIR}/venv/bin/python app.py
User=${CURRENT_USER}
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal
SyslogIdentifier=callbot
MemoryMax=150M
CPUQuota=20%

[Install]
WantedBy=multi-user.target
EOF

echo "Enabling and starting service..."
sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE_NAME"
sudo systemctl start "$SERVICE_NAME"

sleep 2
STATUS=$(sudo systemctl is-active "$SERVICE_NAME")

echo ""
if [ "$STATUS" = "active" ]; then
    echo "  SUCCESS — callbot is running!"
    echo ""
    echo "  Web UI:   http://$(hostname -I | awk '{print $1}'):$(grep '^PORT=' ${SCRIPT_DIR}/.env | cut -d= -f2 || echo 8090)"
    echo ""
    echo "  Useful commands:"
    echo "    sudo systemctl status callbot     — check status"
    echo "    sudo systemctl restart callbot    — restart"
    echo "    sudo systemctl stop callbot       — stop"
    echo "    sudo journalctl -u callbot -f     — live logs"
    echo "    sudo systemctl disable callbot    — remove from boot"
else
    echo "  WARNING: Service may not have started correctly."
    echo "  Check logs with: sudo journalctl -u callbot -n 50"
fi
echo ""
