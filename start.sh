#!/bin/bash

# Telegram Caller - Startup Script
# Run this on your Armbian server

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Check Python 3
if ! command -v python3 &>/dev/null; then
    echo "ERROR: Python 3 is required. Install with: sudo apt install python3 python3-pip python3-venv"
    exit 1
fi

# Create virtual environment if it doesn't exist
if [ ! -d "venv" ]; then
    echo "Creating virtual environment..."
    python3 -m venv venv
fi

# Activate venv
source venv/bin/activate

# Install/upgrade dependencies
echo "Installing dependencies..."
pip install -q --upgrade pip
pip install -q -r requirements.txt

# Copy .env if it doesn't exist
if [ ! -f ".env" ]; then
    cp .env.example .env
    echo ""
    echo "============================================================"
    echo "  FIRST TIME SETUP"
    echo "  Edit .env and set your API_ID and API_HASH"
    echo "  Get them from: https://my.telegram.org"
    echo "  Then run this script again."
    echo "============================================================"
    exit 0
fi

# Start the app
echo "Starting Telegram Caller..."
echo "Open your browser at: http://localhost:${PORT:-8090}"
python3 app.py
