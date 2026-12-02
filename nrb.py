
import os
import re
import sqlite3
import secrets
import hashlib
from pathlib import Path
from functools import wraps

from flask import (
    Flask, request, jsonify, render_template,
    redirect, url_for, session, flash
)

import proot_backend
import proot_manager

BASE_DIR = Path(__file__).resolve().parent
DATABASE = BASE_DIR / "nrb.db"

app = Flask(__name__)
app.secret_key = os.environ.get(
    "NRB_SECRET_KEY",
    secrets.token_hex(32)
)

app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024


def db():
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database():
    with db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS servers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                vps_id TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                rootfs TEXT NOT NULL,
                status TEXT DEFAULT 'created',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(user_id) REFERENCES users(id)
            )
        """)


initialize_database()


def hash_password(password):
    return hashlib.sha256(password.encode()).hexdigest()


def login_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return func(*args, **kwargs)
    return wrapper


def valid_id(value):
    return bool(re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", value))


@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if len(username) < 3 or len(password) < 8:
            flash("Username must be 3+ characters and password 8+.")
            return redirect(url_for("register"))

        try:
            with db() as con:
                con.execute(
                    "INSERT INTO users(username,password) VALUES(?,?)",
                    (username, hash_password(password))
                )
            flash("Registration successful. Please log in.")
            return redirect(url_for("login"))

        except sqlite3.IntegrityError:
            flash("Username already exists.")

    return """
    <h2>NRB Panel Registration</h2>
    <form method="post">
      <input name="username" placeholder="Username" required>
      <input name="password" type="password" placeholder="Password" required>
      <button>Register</button>
    </form>
    """


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = hash_password(request.form.get("password", ""))

        with db() as con:
            user = con.execute(
                "SELECT * FROM users WHERE username=? AND password=?",
                (username, password)
            ).fetchone()

        if user:
            session.clear()
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            return redirect(url_for("dashboard"))

        flash("Invalid username or password.")

    return """
    <h2>NRB Panel Login</h2>
    <form method="post">
      <input name="username" placeholder="Username" required>
      <input name="password" type="password" placeholder="Password" required>
      <button>Login</button>
    </form>
    <a href="/register">Register</a>
    """


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    with db() as con:
        servers = con.execute(
            "SELECT * FROM servers WHERE user_id=? ORDER BY id DESC",
            (session["user_id"],)
        ).fetchall()

    return render_template(
        "dashboard.html",
        servers=servers,
        username=session.get("username")
    )


@app.route("/create_vps", methods=["GET", "POST"])
@login_required
def create_vps():
    if request.method == "GET":
        return render_template("create_vps.html")

    name = request.form.get("name", "NRB VPS").strip()
    rootfs = request.form.get(
        "rootfs",
        str(BASE_DIR / "proot" / "rootfs" / "ubuntu")
    )

    vps_id = secrets.token_hex(8)

    result = proot_backend.create_vps(
        vps_id=vps_id,
        rootfs_path=rootfs
    )

    if not result.get("success"):
        return jsonify(result), 400

    try:
        with db() as con:
            con.execute("""
                INSERT INTO servers
                (user_id,vps_id,name,rootfs,status)
                VALUES(?,?,?,?,?)
            """, (
                session["user_id"],
                vps_id,
                name,
                str(result["rootfs"]),
                "created"
            ))

    except Exception:
        proot_backend.delete_vps(vps_id)
        raise

    return redirect(url_for("vps_list"))


@app.route("/vps")
@login_required
def vps_list():
    with db() as con:
        servers = con.execute(
            "SELECT * FROM servers WHERE user_id=?",
            (session["user_id"],)
        ).fetchall()

    return render_template("vps_list.html", servers=servers)


def get_owned_vps(vps_id):
    with db() as con:
        return con.execute(
            "SELECT * FROM servers WHERE vps_id=? AND user_id=?",
            (vps_id, session["user_id"])
        ).fetchone()


@app.route("/api/vps/<vps_id>/start", methods=["POST"])
@login_required
def start_vps(vps_id):
    server = get_owned_vps(vps_id)

    if not server:
        return jsonify({"success": False, "error": "VPS not found"}), 404

    result = proot_manager.start_vps(vps_id)

    if result.get("success"):
        with db() as con:
            con.execute(
                "UPDATE servers SET status='running' WHERE vps_id=?",
                (vps_id,)
            )

    return jsonify(result)


@app.route("/api/vps/<vps_id>/stop", methods=["POST"])
@login_required
def stop_vps(vps_id):
    server = get_owned_vps(vps_id)

    if not server:
        return jsonify({"success": False, "error": "VPS not found"}), 404

    result = proot_manager.stop_vps(vps_id)

    if result.get("success"):
        with db() as con:
            con.execute(
                "UPDATE servers SET status='stopped' WHERE vps_id=?",
                (vps_id,)
            )

    return jsonify(result)


@app.route("/api/vps/<vps_id>/restart", methods=["POST"])
@login_required
def restart_vps(vps_id):
    server = get_owned_vps(vps_id)

    if not server:
        return jsonify({"success": False, "error": "VPS not found"}), 404

    result = proot_manager.restart_vps(vps_id)

    if result.get("success"):
        with db() as con:
            con.execute(
                "UPDATE servers SET status='running' WHERE vps_id=?",
                (vps_id,)
            )

    return jsonify(result)


@app.route("/api/vps/<vps_id>/status")
@login_required
def vps_status(vps_id):
    server = get_owned_vps(vps_id)

    if not server:
        return jsonify({"success": False, "error": "VPS not found"}), 404

    return jsonify(proot_manager.get_status(vps_id))


@app.route("/api/vps/<vps_id>/delete", methods=["POST"])
@login_required
def delete_vps(vps_id):
    server = get_owned_vps(vps_id)

    if not server:
        return jsonify({"success": False, "error": "VPS not found"}), 404

    result = proot_manager.delete_vps(vps_id)

    if result.get("success"):
        with db() as con:
            con.execute(
                "DELETE FROM servers WHERE vps_id=? AND user_id=?",
                (vps_id, session["user_id"])
            )

    return jsonify(result)


@app.route("/health")
def health():
    return jsonify({
        "panel": "NRB Panel",
        "edition": "PRoot",
        "status": "online"
    })


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 3000)),
        debug=False
        )
                       
