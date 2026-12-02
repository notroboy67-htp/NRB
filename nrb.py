
#!/usr/bin/env python3
import os
import time
import hmac
import shutil
import sqlite3
import secrets
import hashlib
import subprocess
import threading
from pathlib import Path
from functools import wraps

from flask import (
    Flask, request, redirect, url_for, session,
    flash, render_template_string, abort
)

# ---------------- CONFIGURATION ----------------

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "nrb_data"
ROOTFS_DIR = BASE_DIR / "rootfs"
LOG_DIR = DATA_DIR / "logs"
DB_FILE = DATA_DIR / "nrb.sqlite3"

for directory in (DATA_DIR, ROOTFS_DIR, LOG_DIR):
    directory.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.secret_key = os.environ.get("NRB_SECRET") or secrets.token_hex(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

processes = {}
process_lock = threading.RLock()

# ---------------- DATABASE ----------------

def connect_db():
    conn = sqlite3.connect(DB_FILE, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with connect_db() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                salt BLOB NOT NULL,
                password_hash BLOB NOT NULL,
                created REAL NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS instances (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                rootfs TEXT NOT NULL,
                created REAL NOT NULL
            )
        """)

def hash_password(password, salt):
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt, 310000
    )

def get_user():
    uid = session.get("uid")
    if not uid:
        return None
    with connect_db() as db:
        user = db.execute(
            "SELECT * FROM users WHERE id=?", (uid,)
        ).fetchone()
    return user

def login_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not get_user():
            return redirect(url_for("login"))
        return func(*args, **kwargs)
    return wrapper

def get_instance(instance_id):
    with connect_db() as db:
        instance = db.execute(
            "SELECT * FROM instances WHERE id=? AND user_id=?",
            (instance_id, session["uid"])
        ).fetchone()
    if not instance:
        abort(404)
    return instance

# ---------------- PROOT ----------------

def find_proot():
    binary = shutil.which("proot")
    if not binary:
        raise RuntimeError(
            "PRoot is not installed. Install proot on your system first."
        )
    return binary

def check_rootfs(path):
    rootfs = Path(path).expanduser().resolve()
    if not rootfs.is_dir():
        raise RuntimeError("Root filesystem directory does not exist.")
    if not (rootfs / "bin" / "sh").exists():
        raise RuntimeError("Root filesystem must contain /bin/sh.")
    return rootfs

def proot_command(rootfs):
    args = [
        find_proot(),
        "-0",
        "-r", str(rootfs),
        "-w", "/root"
    ]

    for folder in ("/dev", "/proc", "/sys"):
        if Path(folder).exists():
            args += ["-b", folder]

    return args

def instance_status(instance_id):
    with process_lock:
        process = processes.get(instance_id)
        if process and process.poll() is None:
            return "Running"
        processes.pop(instance_id, None)
    return "Stopped"

def start_instance_process(instance):
    rootfs = check_rootfs(instance["rootfs"])

    command = proot_command(rootfs) + [
        "/bin/sh", "-lc",
        "while true; do sleep 3600; done"
    ]

    log_file = LOG_DIR / f"{instance['id']}.log"

    with open(log_file, "ab") as log:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env={
                "HOME": "/root",
                "USER": "root",
                "TERM": "xterm",
                "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
            }
        )

    time.sleep(0.2)

    if process.poll() is not None:
        raise RuntimeError("PRoot exited. Check the instance log.")

    with process_lock:
        processes[instance["id"]] = process

def stop_instance_process(instance_id):
    with process_lock:
        process = processes.pop(instance_id, None)

    if process and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()

def run_command(instance, command_text):
    rootfs = check_rootfs(instance["rootfs"])

    if not command_text or len(command_text) > 4000:
        raise RuntimeError("Command is empty or too long.")

    command = proot_command(rootfs) + [
        "/bin/sh", "-lc", command_text
    ]

    result = subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=30,
        cwd=str(DATA_DIR),
        env={
            "HOME": "/root",
            "USER": "root",
            "TERM": "xterm",
            "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
        }
    )

    return (result.stdout or "")[-12000:] + (
        f"\n[Exit code: {result.returncode}]"
    )

# ---------------- HTML ----------------

STYLE = """
<style>
*{box-sizing:border-box}
body{margin:0;background:#0b1220;color:#e8eefc;
font:15px Arial,sans-serif}
header{background:#14223a;padding:18px 5%;
display:flex;justify-content:space-between}
main{max-width:1000px;margin:30px auto;padding:0 16px}
.card{background:#14223a;border:1px solid #293d5e;
padding:20px;border-radius:12px;margin:15px 0}
input,textarea{width:100%;padding:12px;margin:8px 0 15px;
background:#0b1527;color:white;border:1px solid #405575;
border-radius:7px}
button{background:#3978e8;color:white;border:0;
padding:10px 16px;border-radius:7px;cursor:pointer}
.danger{background:#b43848}
.secondary{background:#405575}
a{color:#8ab4ff;text-decoration:none}
.muted{color:#a9b8d1}
.badge{background:#263d60;padding:5px 10px;border-radius:20px}
.row{display:flex;justify-content:space-between;
align-items:center;gap:10px;flex-wrap:wrap}
pre{white-space:pre-wrap;overflow-wrap:anywhere;
background:#080e19;padding:14px;border-radius:8px}
.notice{background:#263d60;padding:12px;border-radius:8px}
</style>
"""

BASE_HTML = """
<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{ title }} - NRB Panel</title>
""" + STYLE + """
</head>
<body>
<header>
<strong>NRB PANEL</strong>
{% if user %}
<span>{{ user['username'] }} |
<a href="{{ url_for('logout') }}">Logout</a></span>
{% endif %}
</header>
<main>
{% for message in get_flashed_messages() %}
<div class="notice">{{ message }}</div>
{% endfor %}
{{ body|safe }}
</main>
</body>
</html>
"""

def page(title, template, **kwargs):
    body = render_template_string(template, **kwargs)
    return render_template_string(
        BASE_HTML,
        title=title,
        body=body,
        user=get_user()
    )

LOGIN_HTML = """
<div class="card" style="max-width:430px;margin:50px auto">
<h2>{{ heading }}</h2>
<form method="post">
<label>Username</label>
<input name="username" required minlength="3">
<label>Password</label>
<input name="password" type="password" required minlength="8">
<button>{{ button }}</button>
</form>
<p class="muted">
{% if register %}
<a href="{{ url_for('login') }}">Login</a>
{% else %}
<a href="{{ url_for('register') }}">Create account</a>
{% endif %}
</p>
</div>
"""

DASHBOARD_HTML = """
<div class="row">
<div>
<h1>Dashboard</h1>
<p class="muted">Manage your PRoot Linux instances.</p>
</div>
<a href="{{ url_for('new_instance') }}">
<button>+ Create Instance</button>
</a>
</div>

{% if not instances %}
<div class="card">No instances created yet.</div>
{% endif %}

{% for item in instances %}
<div class="card">
<div class="row">
<div>
<h3>{{ item['name'] }}</h3>
<span class="badge">{{ item['status'] }}</span>
<p class="muted">ID: {{ item['id'] }}</p>
</div>
<div>
{% if item['status'] == 'Running' %}
<form method="post" action="{{ url_for('stop_instance', instance_id=item['id']) }}">
<button class="secondary">Stop</button>
</form>
{% else %}
<form method="post" action="{{ url_for('start_instance', instance_id=item['id']) }}">
<button>Start</button>
</form>
{% endif %}
<a href="{{ url_for('instance_detail', instance_id=item['id']) }}">
<button class="secondary">Open</button>
</a>
<form method="post" action="{{ url_for('delete_instance', instance_id=item['id']) }}"
onsubmit="return confirm('Delete this instance record?')">
<button class="danger">Delete</button>
</form>
</div>
</div>
<p class="muted">Rootfs: {{ item['rootfs'] }}</p>
</div>
{% endfor %}

<div class="card">
<h3>PRoot setup</h3>
<p class="muted">
Install PRoot and place a Linux root filesystem in the
rootfs directory. Each instance uses its own numbered folder
inside that directory. The folder must contain /bin/sh.
</p>
</div>
"""

NEW_HTML = """
<div class="card">
<h2>Create Instance</h2>
<form method="post">
<label>Instance name</label>
<input name="name" required maxlength="50" placeholder="Ubuntu">
<label>Rootfs path (optional)</label>
<input name="rootfs" placeholder="Defaults to rootfs/INSTANCE_ID">
<button>Create Instance</button>
</form>
<a href="{{ url_for('index') }}">Back</a>
</div>
"""

DETAIL_HTML = """
<div class="row">
<h1>{{ item['name'] }}</h1>
<a href="{{ url_for('index') }}">Dashboard</a>
</div>

<div class="card">
<p>Status: <span class="badge">{{ item['status'] }}</span></p>
<p class="muted">Rootfs: {{ item['rootfs'] }}</p>
</div>

<div class="card">
<h3>Linux Command Console</h3>
<form method="post">
<textarea name="command" rows="4" required
placeholder="cat /etc/os-release"></textarea>
<button>Execute Command</button>
</form>
{% if output is not none %}
<h3>Output</h3>
<pre>{{ output }}</pre>
{% endif %}
</div>
"""

# ---------------- AUTH ROUTES ----------------

@app.route("/")
@login_required
def index():
    with connect_db() as db:
        rows = db.execute(
            "SELECT * FROM instances WHERE user_id=? ORDER BY id DESC",
            (session["uid"],)
        ).fetchall()

    instances = []
    for row in rows:
        item = dict(row)
        item["status"] = instance_status(item["id"])
        instances.append(item)

    return page("Dashboard", DASHBOARD_HTML, instances=instances)

@app.route("/register", methods=["GET", "POST"])
def register():
    with connect_db() as db:
        count = db.execute(
            "SELECT COUNT(*) AS total FROM users"
        ).fetchone()["total"]

    if count:
        return redirect(url_for("login"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if len(username) < 3 or len(username) > 40:
            flash("Username must be 3-40 characters.")
        elif len(password) < 8:
            flash("Password must be at least 8 characters.")
        else:
            salt = secrets.token_bytes(16)
            try:
                with connect_db() as db:
                    cursor = db.execute(
                        """INSERT INTO users
                        (username,salt,password_hash,created)
                        VALUES(?,?,?,?)""",
                        (username, salt, hash_password(password, salt), time.time())
                    )
                    session["uid"] = cursor.lastrowid
                return redirect(url_for("index"))
            except sqlite3.IntegrityError:
                flash("Username already exists.")

    return page(
        "Register", LOGIN_HTML,
        heading="Create Account", button="Register", register=True
    )

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        with connect_db() as db:
            user = db.execute(
                "SELECT * FROM users WHERE username=?", (username,)
            ).fetchone()

        if user and hmac.compare_digest(
            hash_password(password, user["salt"]),
            user["password_hash"]
        ):
            session.clear()
            session["uid"] = user["id"]
            return redirect(url_for("index"))

        flash("Incorrect username or password.")

    return page(
        "Login", LOGIN_HTML,
        heading="Login", button="Login", register=False
    )

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

# ---------------- INSTANCE ROUTES ----------------

@app.route("/instance/new", methods=["GET", "POST"])
@login_required
def new_instance():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        rootfs = request.form.get("rootfs", "").strip()

        if not name:
            flash("Instance name is required.")
        else:
            with connect_db() as db:
                cursor = db.execute(
                    """INSERT INTO instances
                    (user_id,name,rootfs,created)
                    VALUES(?,?,?,?)""",
                    (session["uid"], name, "", time.time())
                )
                instance_id = cursor.lastrowid

                final_rootfs = (
                    str(Path(rootfs).expanduser().resolve())
                    if rootfs else str(ROOTFS_DIR / str(instance_id))
                )

                db.execute(
                    "UPDATE instances SET rootfs=? WHERE id=?",
                    (final_rootfs, instance_id)
                )

            flash(
                f"Instance created. Put its Linux rootfs in: {final_rootfs}"
            )
            return redirect(url_for("index"))

    return page("New Instance", NEW_HTML)

@app.route("/instance/<int:instance_id>")
@login_required
def instance_detail(instance_id):
    item = dict(get_instance(instance_id))
    item["status"] = instance_status(instance_id)
    return page(
        item["name"], DETAIL_HTML, item=item, output=None
    )

@app.route("/instance/<int:instance_id>/start", methods=["POST"])
@login_required
def start_instance(instance_id):
    item = get_instance(instance_id)
    try:
        if instance_status(instance_id) != "Running":
            start_instance_process(item)
        flash("Instance started.")
    except Exception as error:
        flash(str(error))
    return redirect(url_for("index"))

@app.route("/instance/<int:instance_id>/stop", methods=["POST"])
@login_required
def stop_instance(instance_id):
    get_instance(instance_id)
    stop_instance_process(instance_id)
    flash("Instance stopped.")
    return redirect(url_for("index"))

@app.route("/instance/<int:instance_id>/delete", methods=["POST"])
@login_required
def delete_instance(instance_id):
    get_instance(instance_id)
    stop_instance_process(instance_id)

    with connect_db() as db:
        db.execute(
            "DELETE FROM instances WHERE id=? AND user_id=?",
            (instance_id, session["uid"])
        )

    (LOG_DIR / f"{instance_id}.log").unlink(missing_ok=True)
    flash("Instance record deleted. Rootfs files were kept.")
    return redirect(url_for("index"))

@app.route("/instance/<int:instance_id>/command", methods=["POST"])
@login_required
def execute_command(instance_id):
    item = dict(get_instance(instance_id))
    command_text = request.form.get("command", "").strip()

    try:
        output = run_command(item, command_text)
    except subprocess.TimeoutExpired:
        output = "Command timed out after 30 seconds."
    except Exception as error:
        output = f"Error: {error}"

    item["status"] = instance_status(instance_id)
    return page(
        item["name"], DETAIL_HTML, item=item, output=output
    )

# ---------------- HEALTH CHECK ----------------

@app.route("/health")
def health():
    return {
        "status": "ok",
        "proot_installed": shutil.which("proot") is not None
    }

# ---------------- START SERVER ----------------

if __name__ == "__main__":
    init_db()

    host = os.environ.get("NRB_HOST", "127.0.0.1")
    port = int(os.environ.get("NRB_PORT", "5000"))

    print("================================")
    print("       NRB PANEL STARTING")
    print("================================")
    print(f"Open: http://{host}:{port}")

    if not shutil.which("proot"):
        print("WARNING: PRoot is not installed.")

    app.run(
        host=host,
        port=port,
        debug=False,
        threaded=True
    )
    
