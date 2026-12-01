
import os
import signal
import subprocess
import threading
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
INSTANCES = BASE_DIR / "proot" / "instances"
RUN_DIR = BASE_DIR / "proot" / "runtime"

INSTANCES.mkdir(parents=True, exist_ok=True)
RUN_DIR.mkdir(parents=True, exist_ok=True)

_processes = {}
_lock = threading.Lock()


def _valid_id(vps_id):
    import re
    return bool(re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", str(vps_id)))


def _paths(vps_id):
    if not _valid_id(vps_id):
        raise ValueError("Invalid VPS ID")

    rootfs = INSTANCES / vps_id
    pidfile = RUN_DIR / f"{vps_id}.pid"
    logfile = RUN_DIR / f"{vps_id}.log"
    return rootfs, pidfile, logfile


def _is_running(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (ProcessLookupError, ValueError):
        return False
    except PermissionError:
        return True


def start_vps(vps_id):
    rootfs, pidfile, logfile = _paths(vps_id)

    if not rootfs.is_dir():
        return {"success": False, "error": "VPS rootfs not found"}

    proot = __import__("shutil").which("proot")
    if not proot:
        return {"success": False, "error": "PRoot is not installed"}

    with _lock:
        if pidfile.exists():
            try:
                old_pid = int(pidfile.read_text().strip())
                if _is_running(old_pid):
                    return {"success": False, "error": "VPS is already running"}
            except ValueError:
                pass
            pidfile.unlink(missing_ok=True)

        command = [
            proot, "-0",
            "-r", str(rootfs),
            "-w", "/root",
            "-b", "/dev",
            "-b", "/proc",
            "-b", "/sys",
            "/usr/bin/env", "-i",
            "HOME=/root",
            "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            "/bin/sh", "-c",
            "mkdir -p /run /tmp; exec sleep infinity"
        ]

        try:
            log = open(logfile, "a", encoding="utf-8")
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True
            )
            log.close()

            pidfile.write_text(str(process.pid))
            _processes[vps_id] = process

            return {
                "success": True,
                "vps_id": vps_id,
                "pid": process.pid,
                "status": "running"
            }

        except Exception as exc:
            return {"success": False, "error": str(exc)}


def stop_vps(vps_id):
    rootfs, pidfile, logfile = _paths(vps_id)

    if not pidfile.exists():
        return {"success": False, "error": "VPS is not running"}

    try:
        pid = int(pidfile.read_text().strip())

        if _is_running(pid):
            os.killpg(pid, signal.SIGTERM)

        pidfile.unlink(missing_ok=True)
        _processes.pop(vps_id, None)

        return {"success": True, "vps_id": vps_id, "status": "stopped"}

    except Exception as exc:
        return {"success": False, "error": str(exc)}


def get_status(vps_id):
    rootfs, pidfile, logfile = _paths(vps_id)

    if not rootfs.is_dir():
        return {"success": False, "status": "not_found"}

    if not pidfile.exists():
        return {"success": True, "status": "stopped"}

    try:
        pid = int(pidfile.read_text().strip())
        if _is_running(pid):
            return {"success": True, "status": "running", "pid": pid}

        pidfile.unlink(missing_ok=True)
        return {"success": True, "status": "stopped"}

    except (ValueError, OSError):
        pidfile.unlink(missing_ok=True)
        return {"success": True, "status": "stopped"}


def restart_vps(vps_id):
    stopped = stop_vps(vps_id)

    if not stopped["success"] and stopped.get("error") != "VPS is not running":
        return stopped

    return start_vps(vps_id)


def delete_vps(vps_id):
    import shutil

    rootfs, pidfile, logfile = _paths(vps_id)

    status = get_status(vps_id)
    if status.get("status") == "running":
        result = stop_vps(vps_id)
        if not result["success"]:
            return result

    if rootfs.exists():
        shutil.rmtree(rootfs)

    pidfile.unlink(missing_ok=True)
    logfile.unlink(missing_ok=True)

    return {"success": True, "vps_id": vps_id, "status": "deleted"}
      
