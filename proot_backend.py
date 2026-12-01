
import os
import re
import shutil
import subprocess
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PROOT_DIR = BASE_DIR / "proot"
INSTANCES_DIR = PROOT_DIR / "instances"

PROOT_DIR.mkdir(parents=True, exist_ok=True)
INSTANCES_DIR.mkdir(parents=True, exist_ok=True)


def valid_id(value):
    return bool(re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", str(value)))


def run_command(command, timeout=60):
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False
    )


def check_proot():
    return shutil.which("proot") is not None


def create_vps(vps_id, rootfs_path, hostname="nrb-vps"):
    if not valid_id(vps_id):
        return {"success": False, "error": "Invalid VPS ID"}

    if not check_proot():
        return {"success": False, "error": "PRoot is not installed"}

    rootfs = Path(rootfs_path).resolve()

    if not rootfs.is_dir():
        return {"success": False, "error": "Root filesystem not found"}

    instance = INSTANCES_DIR / vps_id

    if instance.exists():
        return {"success": False, "error": "VPS already exists"}

    shutil.copytree(rootfs, instance)

    return {
        "success": True,
        "vps_id": vps_id,
        "rootfs": str(instance),
        "hostname": hostname,
        "status": "created"
    }


def start_vps(vps_id):
    if not valid_id(vps_id):
        return {"success": False, "error": "Invalid VPS ID"}

    rootfs = INSTANCES_DIR / vps_id

    if not rootfs.is_dir():
        return {"success": False, "error": "VPS not found"}

    if not check_proot():
        return {"success": False, "error": "PRoot is not installed"}

    return {
        "success": True,
        "command": [
            "proot",
            "-0",
            "-r", str(rootfs),
            "-w", "/root",
            "-b", "/dev",
            "-b", "/proc",
            "-b", "/sys",
            "/usr/bin/env",
            "-i",
            "HOME=/root",
            "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            "/bin/sh"
        ],
        "status": "ready_to_start"
    }


def delete_vps(vps_id):
    if not valid_id(vps_id):
        return {"success": False, "error": "Invalid VPS ID"}

    rootfs = INSTANCES_DIR / vps_id

    if not rootfs.is_dir():
        return {"success": False, "error": "VPS not found"}

    shutil.rmtree(rootfs)

    return {"success": True, "status": "deleted"}
