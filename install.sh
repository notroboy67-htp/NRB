
#!/usr/bin/env bash
set -Eeuo pipefail

echo "=================================="
echo "     NRB PANEL - PROOT EDITION"
echo "=================================="

if [ "$(id -u)" -ne 0 ]; then
    echo "Please run this installer as root."
    exit 1
fi

export DEBIAN_FRONTEND=noninteractive

echo "[1/5] Updating packages..."
apt-get update

echo "[2/5] Installing dependencies..."
apt-get install -y \
    proot \
    python3 \
    python3-pip \
    python3-venv \
    curl \
    wget \
    tar \
    xz-utils \
    ca-certificates \
    procps

echo "[3/5] Creating directories..."
mkdir -p proot/rootfs
mkdir -p proot/downloads
mkdir -p proot/instances
mkdir -p proot/runtime

echo "[4/5] Checking PRoot..."
if ! command -v proot >/dev/null 2>&1; then
    echo "ERROR: PRoot installation failed."
    exit 1
fi

proot --version || true

echo "[5/5] Preparing Python environment..."
if [ ! -d "venv" ]; then
    python3 -m venv venv
fi

if [ -f requirements.txt ]; then
    ./venv/bin/pip install -r requirements.txt
fi

echo "=================================="
echo "NRB PRoot setup completed!"
echo "Next: configure your rootfs."
echo "=================================="
