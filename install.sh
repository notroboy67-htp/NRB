#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [ "$(id -u)" -ne 0 ]; then echo 'Run this installer as root inside your Ubuntu/Debian environment.' >&2; exit 1; fi
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3 python3-pip python3-venv curl wget ca-certificates tar xz-utils gzip socat procps iproute2
python3 - <<'PY'
import sys
if sys.version_info < (3, 11, 4):
    raise SystemExit('NRB Proot requires Python 3.11.4 or newer for safe rootfs extraction.')
PY
if [ ! -d venv ]; then python3 -m venv venv; fi
. venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
mkdir -p vps_data downloads bin backups
chmod +x start.sh nrb-tool.sh
python -m py_compile nrb.py proot_backend.py api.py vps_animation_routes.py
printf '\nNRB Proot dependencies installed.\nStart with: ./start.sh\n'
printf 'PRoot will be downloaded and verified on first VPS provisioning.\n'
