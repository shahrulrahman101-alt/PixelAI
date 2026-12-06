
import os
import uuid
import sqlite3
import base64
import logging
from datetime import datetime, date
from functools import wraps
from pathlib import Path

import requests
from dotenv import load_dotenv
from flask import (
    Flask, render_template, request, redirect,
    url_for, session, flash, send_from_directory,
    abort
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("PIXELAI_DATA_DIR", str(BASE_DIR)))
GENERATED_DIR = DATA_DIR / "generated"
GENERATED_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "pixelai.db"

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "change-this-secret-key")

logging.basicConfig(level=logging.INFO)

PLANS = {
    "free": {"name": "Free", "price": 0, "limit": 5},
    "starter": {"name": "Starter", "price": 9, "limit": 50},
    "pro": {"name": "Pro", "price": 19, "limit": 250},
    "premium": {"name": "Premium", "price": 39, "limit": 500},
}


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def columns(conn, table):
    return {
        row["name"]: row
        for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    }


def add_column(conn, table, name, definition):
    if name not in columns(conn, table):
        conn.execute(
            f'ALTER TABLE "{table}" ADD COLUMN "{name}" {definition}'
        )


def initialize_database():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT,
                email TEXT UNIQUE,
                password TEXT,
                plan TEXT DEFAULT 'free',
                plan_expires TEXT,
                daily_count INTEGER DEFAULT 0,
                usage_date TEXT
            )
        """)

        # Preserve existing users and add missing fields only.
        add_column(conn, "users", "username", "TEXT")
        add_column(conn, "users", "email", "TEXT")
        add_column(conn, "users", "password", "TEXT")
        add_column(conn, "users", "plan", "TEXT DEFAULT 'free'")
        add_column(conn, "users", "plan_expires", "TEXT")
        add_column(conn, "users", "daily_count", "INTEGER DEFAULT 0")
        add_column(conn, "users", "usage_date", "TEXT")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                prompt TEXT,
                filename TEXT,
                image_path TEXT,
                created_at TEXT
            )
        """)

        # Add canonical fields without dropping old image history.
        add_column(conn, "images", "user_id", "INTEGER")
        add_column(conn, "images", "prompt", "TEXT")
        add_column(conn, "images", "filename", "TEXT")
        add_column(conn, "images", "image_path", "TEXT")
        add_column(conn, "images", "created_at", "TEXT")

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_images_user
            ON images(user_id)
        """)

        conn.execute("""
            UPDATE users SET plan='free'
            WHERE plan IS NULL OR plan=''
        """)

        conn.commit()


initialize_database()


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper


def get_user():
    if not session.get("user_id"):
        return None

    with db() as conn:
        return conn.execute(
            "SELECT * FROM users WHERE id=?",
            (session["user_id"],)
        ).fetchone()


def refresh_usage(user):
    today = date.today().isoformat()

    if user["usage_date"] != today:
        with db() as conn:
            conn.execute(
                "UPDATE users SET daily_count=0, usage_date=? WHERE id=?",
                (today, user["id"])
            )
            conn.commit()

        user = get_user()

    return user


def get_plan(user):
    plan = (user["plan"] or "free").lower()
    return PLANS.get(plan, PLANS["free"])


def get_image_value(row, possible_names):
    for name in possible_names:
        if name in row.keys() and row[name]:
            return row[name]
    return None


@app.context_processor
def global_context():
    user = get_user()
    if user:
        user = refresh_usage(user)

    return {
        "current_user": user,
        "plans": PLANS,
        "get_plan": get_plan
    }


@app.route("/")
def home():
    if not session.get("user_id"):
        return render_template("index.html")

    user = refresh_usage(get_user())
    plan = get_plan(user)

    return render_template(
        "index.html",
        user=user,
        plan=plan,
        remaining=max(0, plan["limit"] - (user["daily_count"] or 0))
    )


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not username or not email or len(password) < 8:
            flash("Enter valid details. Password must be at least 8 characters.", "error")
            return redirect(url_for("register"))

        with db() as conn:
            try:
                cursor = conn.execute("""
                    INSERT INTO users
                    (username, email, password, plan, daily_count, usage_date)
                    VALUES (?, ?, ?, 'free', 0, ?)
                """, (
                    username,
                    email,
                    generate_password_hash(password),
                    date.today().isoformat()
                ))
                conn.commit()
                session["user_id"] = cursor.lastrowid
                return redirect(url_for("home"))

            except sqlite3.IntegrityError:
                flash("This email is already registered.", "error")

    return render_template("auth.html", mode="register")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        with db() as conn:
            user = conn.execute(
                "SELECT * FROM users WHERE email=?",
                (email,)
            ).fetchone()

        if user and check_password_hash(user["password"], password):
            session["user_id"] = user["id"]
            return redirect(url_for("home"))

        flash("Incorrect email or password.", "error")

    return render_template("auth.html", mode="login")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))


def generate_image(prompt):
    token = os.getenv("CF_API_TOKEN")
    account_id = os.getenv("CF_ACCOUNT_ID")
    model = os.getenv("CF_MODEL_ID", "@cf/black-forest-labs/flux-1-schnell")

    if not token or not account_id:
        raise RuntimeError(
            "Cloudflare credentials missing. Add CF_API_TOKEN and CF_ACCOUNT_ID."
        )

    endpoint = (
        f"https://api.cloudflare.com/client/v4/accounts/"
        f"{account_id}/ai/run/{model}"
    )

    response = requests.post(
        endpoint,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "image/png"
        },
        json={"prompt": prompt},
        timeout=180
    )

    if not response.ok:
        raise RuntimeError(
            f"Cloudflare API error ({response.status_code}): "
            f"{response.text[:500]}"
        )

    content_type = response.headers.get("Content-Type", "").lower()

    if "image/" in content_type:
        image_bytes = response.content
    else:
        try:
            data = response.json()
            result = data.get("result", {})
            encoded = (
                result.get("image")
                or result.get("data")
                or data.get("image")
            )

            if isinstance(encoded, list):
                encoded = encoded[0] if encoded else None

            if not encoded:
                raise ValueError("No image data returned by provider.")

            image_bytes = base64.b64decode(encoded)

        except Exception as exc:
            raise RuntimeError(f"Invalid image response: {exc}")

    if not image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        raise RuntimeError("The AI provider did not return a valid PNG image.")

    return image_bytes


@app.route("/generate", methods=["POST"])
@login_required
def generate():
    prompt = request.form.get("prompt", "").strip()

    if not prompt:
        flash("Please enter an image prompt.", "error")
        return redirect(url_for("home"))

    if len(prompt) > 2000:
        flash("Prompt is too long. Maximum 2000 characters.", "error")
        return redirect(url_for("home"))

    user = refresh_usage(get_user())
    plan = get_plan(user)

    if (user["daily_count"] or 0) >= plan["limit"]:
        flash("Your daily image limit has been reached.", "error")
        return redirect(url_for("home"))

    filename = f"{uuid.uuid4().hex}.png"
    filepath = GENERATED_DIR / filename

    try:
        image_bytes = generate_image(prompt)
        filepath.write_bytes(image_bytes)

        # Count usage only after successful generation and database insertion.
        with db() as conn:
            conn.execute("""
                INSERT INTO images
                (user_id, prompt, filename, image_path, created_at)
                VALUES (?, ?, ?, ?, ?)
            """, (
                user["id"],
                prompt,
                filename,
                str(filepath),
                datetime.now().isoformat()
            ))

            conn.execute("""
                UPDATE users
                SET daily_count=COALESCE(daily_count, 0)+1,
                    usage_date=?
                WHERE id=?
            """, (date.today().isoformat(), user["id"]))

            conn.commit()

        flash("Image generated successfully!", "success")

    except Exception as exc:
        if filepath.exists():
            filepath.unlink()

        app.logger.exception("Image generation failed")
        flash(f"Generation failed: {exc}", "error")

    return redirect(url_for("home"))


@app.route("/gallery")
@login_required
def gallery():
    user = get_user()

    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM images WHERE user_id=? ORDER BY id DESC",
            (user["id"],)
        ).fetchall()

    items = []

    for row in rows:
        filename = get_image_value(row, ["filename", "image_filename"])
        path = get_image_value(row, ["image_path", "filepath", "path"])

        if not filename and path:
            filename = os.path.basename(path)

        items.append({
            "id": row["id"],
            "prompt": get_image_value(row, ["prompt", "description"]) or "",
            "filename": filename,
            "created_at": get_image_value(row, ["created_at", "timestamp"]) or ""
        })

    return render_template("history.html", images=items)


@app.route("/generated/<filename>")
@login_required
def generated_file(filename):
    filename = secure_filename(filename)

    with db() as conn:
        row = conn.execute(
            "SELECT * FROM images WHERE user_id=?",
            (session["user_id"],)
        ).fetchall()

    allowed = False

    for item in row:
        saved = get_image_value(item, ["filename", "image_filename"])
        path = get_image_value(item, ["image_path", "filepath", "path"])

        if saved == filename or (
            path and os.path.basename(path) == filename
        ):
            allowed = True
            break

    if not allowed:
        abort(404)

    return send_from_directory(GENERATED_DIR, filename)


@app.route("/pricing")
def pricing():
    return render_template("pricing.html")


@app.route("/select-plan/<plan>")
@login_required
def select_plan(plan):
    if plan not in PLANS:
        abort(404)

    if plan == "free":
        with db() as conn:
            conn.execute(
                "UPDATE users SET plan='free', plan_expires=NULL WHERE id=?",
                (session["user_id"],)
            )
            conn.commit()
        flash("Your plan is now Free.", "success")
    else:
        # Never grant a paid plan without verified payment.
        flash(
            "Paid subscriptions are not connected to a payment gateway yet.",
            "error"
        )

    return redirect(url_for("pricing"))


@app.errorhandler(500)
def server_error(error):
    app.logger.exception("Server error")
    return "Internal Server Error. Check Render logs.", 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=False)
