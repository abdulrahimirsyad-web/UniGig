import os
import re
import sqlite3
from flask import Flask, jsonify, request, send_from_directory, session
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__, static_folder="static")

# Secret key signs the login cookie. On the live site it comes from the WSGI file.
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-change-me")
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE_DIR, "jobs.db")

# Set to "utm.my" (or your uni domain) to accept only university emails. "" = any email.
ALLOWED_EMAIL_DOMAIN = ""

CATEGORIES = ["Tutoring", "Food & Cafe", "Library", "Admin", "Other"]
WORK_TYPES = ["Part-time", "Internship", "Freelance"]


def get_db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                description TEXT,
                pay TEXT,
                location TEXT,
                category TEXT,
                work_type TEXT DEFAULT 'Part-time',
                contact TEXT NOT NULL,
                status TEXT DEFAULT 'Open',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                phone TEXT,
                message TEXT,
                decision TEXT DEFAULT 'Pending',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Older databases created before the decision column existed
        try:
            db.execute("ALTER TABLE applications ADD COLUMN decision TEXT DEFAULT 'Pending'")
        except sqlite3.OperationalError:
            pass
        db.execute("""
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                type TEXT NOT NULL,
                message TEXT NOT NULL,
                job_id INTEGER,
                is_read INTEGER DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS saved_jobs (
                user_id INTEGER NOT NULL,
                job_id INTEGER NOT NULL,
                PRIMARY KEY (user_id, job_id)
            )
        """)

        # Sample jobs belong to a demo account that nobody can log in to
        if db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0:
            cur = db.execute(
                "INSERT OR IGNORE INTO users (username, email, password_hash) VALUES (?,?,?)",
                ("unigig_team", "team@unigig.invalid", generate_password_hash(os.urandom(16).hex())),
            )
            demo_id = db.execute("SELECT id FROM users WHERE username = 'unigig_team'").fetchone()["id"]
            samples = [
                (demo_id, "Library Assistant", "Help shelve books and assist students.", "RM10/hour", "Main Library", "Library", "Part-time", "library@uni.edu"),
                (demo_id, "Math Tutor", "Tutor first-year students in calculus.", "RM25/hour", "Block B", "Tutoring", "Freelance", "0123456789"),
                (demo_id, "Cafe Helper", "Serve drinks during lunch hours.", "RM8/hour", "Student Cafe", "Food & Cafe", "Part-time", "cafe@uni.edu"),
            ]
            db.executemany(
                "INSERT INTO jobs (user_id, title, description, pay, location, category, work_type, contact) VALUES (?,?,?,?,?,?,?,?)",
                samples,
            )


def current_user_id():
    return session.get("user_id")


def notify(db, user_id, ntype, message, job_id=None):
    db.execute(
        "INSERT INTO notifications (user_id, type, message, job_id) VALUES (?,?,?,?)",
        (user_id, ntype, message, job_id),
    )


def job_to_dict(row):
    d = dict(row)
    uid = current_user_id()
    job_id = d["id"]
    d["is_owner"] = (d.pop("user_id") == uid)
    d["applicant_count"] = 0
    d["saved"] = False
    d["applied"] = False
    with get_db() as db:
        if d["is_owner"]:
            d["applicant_count"] = db.execute(
                "SELECT COUNT(*) FROM applications WHERE job_id = ?", (job_id,)
            ).fetchone()[0]
        if uid:
            d["saved"] = db.execute(
                "SELECT 1 FROM saved_jobs WHERE user_id = ? AND job_id = ?", (uid, job_id)
            ).fetchone() is not None
            d["applied"] = db.execute(
                "SELECT 1 FROM applications WHERE user_id = ? AND job_id = ?", (uid, job_id)
            ).fetchone() is not None
    return d


JOB_SELECT = """
    SELECT j.id, j.user_id, j.title, j.description, j.pay, j.location, j.category,
           j.work_type, j.contact, j.status, j.created_at, u.username AS poster
    FROM jobs j JOIN users u ON u.id = j.user_id
"""


@app.route("/")
def home():
    return send_from_directory("static", "index.html")


# ---------- Accounts ----------

@app.route("/api/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))

    if not re.fullmatch(r"[A-Za-z0-9_]{3,20}", username):
        return jsonify({"error": "Username must be 3-20 letters, numbers or underscores"}), 400
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 120:
        return jsonify({"error": "Please enter a valid email"}), 400
    if ALLOWED_EMAIL_DOMAIN and not email.endswith("@" + ALLOWED_EMAIL_DOMAIN):
        return jsonify({"error": "Please use your @" + ALLOWED_EMAIL_DOMAIN + " email"}), 400
    if len(password) < 8 or len(password) > 100:
        return jsonify({"error": "Password must be 8 to 100 characters"}), 400

    try:
        with get_db() as db:
            cur = db.execute(
                "INSERT INTO users (username, email, password_hash) VALUES (?,?,?)",
                (username, email, generate_password_hash(password)),
            )
            new_id = cur.lastrowid
    except sqlite3.IntegrityError:
        return jsonify({"error": "That username or email is already used"}), 409

    session.clear()
    session["user_id"] = new_id
    return jsonify({"id": new_id, "username": username}), 201


@app.route("/api/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))

    with get_db() as db:
        user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if user is None or not check_password_hash(user["password_hash"], password):
        return jsonify({"error": "Wrong email or password"}), 401

    session.clear()
    session["user_id"] = user["id"]
    return jsonify({"id": user["id"], "username": user["username"]})


@app.route("/api/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"ok": True})


@app.route("/api/me", methods=["GET"])
def me():
    uid = current_user_id()
    if not uid:
        return jsonify({"user": None})
    with get_db() as db:
        user = db.execute("SELECT id, username, email FROM users WHERE id = ?", (uid,)).fetchone()
    if user is None:
        session.clear()
        return jsonify({"user": None})
    return jsonify({"user": dict(user)})


# ---------- Jobs ----------

@app.route("/api/jobs", methods=["GET"])
def list_jobs():
    search = request.args.get("search", "").strip()
    category = request.args.get("category", "").strip()
    mine = request.args.get("mine", "") == "1"

    query = JOB_SELECT + " WHERE 1=1"
    params = []
    if search:
        query += " AND (j.title LIKE ? OR j.description LIKE ? OR j.location LIKE ?)"
        params += [f"%{search}%"] * 3
    if category and category != "All":
        query += " AND j.category = ?"
        params.append(category)
    if mine:
        if not current_user_id():
            return jsonify({"error": "Please log in"}), 401
        query += " AND j.user_id = ?"
        params.append(current_user_id())
    query += " ORDER BY j.id DESC"

    with get_db() as db:
        rows = db.execute(query, params).fetchall()
    return jsonify([job_to_dict(r) for r in rows])


@app.route("/api/jobs/<int:job_id>", methods=["GET"])
def get_job(job_id):
    with get_db() as db:
        row = db.execute(JOB_SELECT + " WHERE j.id = ?", (job_id,)).fetchone()
    if row is None:
        return jsonify({"error": "Job not found"}), 404
    return jsonify(job_to_dict(row))


@app.route("/api/jobs", methods=["POST"])
def create_job():
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Please log in to post a job"}), 401

    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()
    contact = str(data.get("contact", "")).strip()
    description = str(data.get("description", "")).strip()
    category = str(data.get("category", "Other")).strip()
    work_type = str(data.get("work_type", "Part-time")).strip()

    if not title or not contact:
        return jsonify({"error": "Title and contact are required"}), 400
    if len(title) > 100 or len(description) > 2000 or len(contact) > 120:
        return jsonify({"error": "Text is too long"}), 400
    if category not in CATEGORIES:
        category = "Other"
    if work_type not in WORK_TYPES:
        work_type = "Part-time"

    with get_db() as db:
        cur = db.execute(
            "INSERT INTO jobs (user_id, title, description, pay, location, category, work_type, contact) VALUES (?,?,?,?,?,?,?,?)",
            (
                uid,
                title,
                description,
                str(data.get("pay", "")).strip()[:50],
                str(data.get("location", "")).strip()[:100],
                category,
                work_type,
                contact,
            ),
        )
        new_id = cur.lastrowid
    return jsonify({"id": new_id}), 201


@app.route("/api/jobs/<int:job_id>", methods=["DELETE"])
def delete_job(job_id):
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Please log in"}), 401

    with get_db() as db:
        row = db.execute("SELECT user_id FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            return jsonify({"error": "Job not found"}), 404
        if row["user_id"] != uid:
            return jsonify({"error": "You can only delete your own jobs"}), 403
        db.execute("DELETE FROM applications WHERE job_id = ?", (job_id,))
        db.execute("DELETE FROM saved_jobs WHERE job_id = ?", (job_id,))
        db.execute("DELETE FROM notifications WHERE job_id = ?", (job_id,))
        db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
    return jsonify({"ok": True})


# ---------- Apply, Activity, Status, Saved ----------

APPLICATION_SELECT = """
    SELECT a.id, a.job_id, a.user_id, a.name, a.email, a.phone, a.message, a.decision, a.created_at,
           j.title, j.category, j.location, j.pay, j.contact, j.status, u.username AS applicant_username
    FROM applications a JOIN jobs j ON j.id = a.job_id JOIN users u ON u.id = a.user_id
"""


@app.route("/api/jobs/<int:job_id>/apply", methods=["POST"])
def apply_job(job_id):
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Please log in to apply"}), 401

    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()
    phone = str(data.get("phone", "")).strip()
    message = str(data.get("message", "")).strip()

    if not name or len(name) > 100:
        return jsonify({"error": "Please enter your name (max 100 characters)"}), 400
    if not phone or len(phone) > 30:
        return jsonify({"error": "Please enter your phone number"}), 400
    if not message or len(message) > 1000:
        return jsonify({"error": "Please write a short message (max 1000 characters)"}), 400

    with get_db() as db:
        job = db.execute("SELECT user_id, status, title FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if job is None:
            return jsonify({"error": "Job not found"}), 404
        if job["user_id"] == uid:
            return jsonify({"error": "You cannot apply to your own gig"}), 400
        if job["status"] == "Filled":
            return jsonify({"error": "This gig is already filled"}), 400
        already = db.execute(
            "SELECT 1 FROM applications WHERE job_id = ? AND user_id = ?", (job_id, uid)
        ).fetchone()
        if already:
            return jsonify({"error": "You already applied to this gig"}), 409
        user = db.execute("SELECT username, email FROM users WHERE id = ?", (uid,)).fetchone()
        # Email always comes from the signed-in account, never typed by the applicant
        email = user["email"]
        cur = db.execute(
            "INSERT INTO applications (job_id, user_id, name, email, phone, message) VALUES (?,?,?,?,?,?)",
            (job_id, uid, name, email, phone, message),
        )
        new_id = cur.lastrowid
        notify(
            db,
            job["user_id"],
            "new_application",
            f'{user["username"]} applied to your gig "{job["title"]}".',
            job_id,
        )
    return jsonify({"id": new_id}), 201


@app.route("/api/applications/mine", methods=["GET"])
def my_applications():
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Please log in"}), 401
    with get_db() as db:
        rows = db.execute(
            APPLICATION_SELECT + " WHERE a.user_id = ? ORDER BY a.id DESC", (uid,)
        ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/applications/received", methods=["GET"])
def received_applications():
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Please log in"}), 401
    with get_db() as db:
        rows = db.execute(
            APPLICATION_SELECT + " WHERE j.user_id = ? ORDER BY a.id DESC", (uid,)
        ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/applications/<int:app_id>/decision", methods=["PATCH"])
def decide_application(app_id):
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Please log in"}), 401
    data = request.get_json(silent=True) or {}
    decision = str(data.get("decision", "")).strip().capitalize()
    if decision not in ("Accepted", "Rejected"):
        return jsonify({"error": "Decision must be Accepted or Rejected"}), 400

    with get_db() as db:
        row = db.execute(
            """SELECT a.id, a.user_id AS applicant_id, a.name, a.decision AS decision_col,
                      j.id AS job_id, j.title, j.user_id AS owner_id
               FROM applications a JOIN jobs j ON j.id = a.job_id WHERE a.id = ?""",
            (app_id,),
        ).fetchone()
        if row is None:
            return jsonify({"error": "Application not found"}), 404
        if row["owner_id"] != uid:
            return jsonify({"error": "You can only decide on applications to your own gigs"}), 403
        if row["decision_col"] == decision:
            return jsonify({"ok": True, "decision": decision})
        db.execute("UPDATE applications SET decision = ? WHERE id = ?", (decision, app_id))

        if decision == "Accepted":
            # Winner gets good news, everyone else on the same gig gets told it's filled
            notify(db, row["applicant_id"], "accepted",
                   f'Good news! {row["name"]}, you were ACCEPTED for "{row["title"]}". Contact the poster to start.',
                   row["job_id"])
            others = db.execute(
                "SELECT id, user_id FROM applications WHERE job_id = ? AND id != ? AND decision = 'Pending'",
                (row["job_id"], app_id),
            ).fetchall()
            for o in others:
                notify(db, o["user_id"], "rejected",
                       f'Not selected this time: "{row["title"]}" was filled by another applicant. Keep browsing — new gigs appear daily!',
                       row["job_id"])
                db.execute("UPDATE applications SET decision = 'Rejected' WHERE id = ?", (o["id"],))
            db.execute("UPDATE jobs SET status = 'Filled' WHERE id = ?", (row["job_id"],))
        else:
            notify(db, row["applicant_id"], "rejected",
                   f'Not selected this time: your application for "{row["title"]}" was declined. Don\'t give up!',
                   row["job_id"])
    return jsonify({"ok": True, "decision": decision})


@app.route("/api/notifications", methods=["GET"])
def list_notifications():
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Please log in"}), 401
    with get_db() as db:
        rows = db.execute(
            "SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 100", (uid,)
        ).fetchall()
        unread = db.execute(
            "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0", (uid,)
        ).fetchone()[0]
    return jsonify({"notifications": [dict(r) for r in rows], "unread": unread})


@app.route("/api/notifications/read", methods=["POST"])
def read_notifications():
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Please log in"}), 401
    data = request.get_json(silent=True) or {}
    ids = data.get("ids")
    with get_db() as db:
        if isinstance(ids, list) and ids:
            marks = ",".join("?" for _ in ids)
            db.execute(
                f"UPDATE notifications SET is_read = 1 WHERE user_id = ? AND id IN ({marks})",
                [uid] + [int(i) for i in ids],
            )
        else:
            db.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ?", (uid,))
    return jsonify({"ok": True})


# ---- FIX: this route was missing its decorator, so it was unreachable ----
@app.route("/api/jobs/<int:job_id>/status", methods=["PATCH"])
def set_job_status(job_id):
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Please log in"}), 401
    data = request.get_json(silent=True) or {}
    status = str(data.get("status", "")).strip()
    if status not in ("Open", "Filled"):
        return jsonify({"error": "Status must be Open or Filled"}), 400

    with get_db() as db:
        row = db.execute("SELECT user_id, status FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            return jsonify({"error": "Job not found"}), 404
        if row["user_id"] != uid:
            return jsonify({"error": "You can only change your own jobs"}), 403
        db.execute("UPDATE jobs SET status = ? WHERE id = ?", (status, job_id))
    return jsonify({"ok": True, "status": status})


@app.route("/api/saved", methods=["GET"])
def list_saved():
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Please log in"}), 401
    with get_db() as db:
        rows = db.execute(
            JOB_SELECT + " JOIN saved_jobs s ON s.job_id = j.id WHERE s.user_id = ? ORDER BY j.id DESC",
            (uid,),
        ).fetchall()
    return jsonify([job_to_dict(r) for r in rows])


@app.route("/api/jobs/<int:job_id>/save", methods=["POST", "DELETE"])
def save_job(job_id):
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Please log in to save jobs"}), 401
    with get_db() as db:
        if db.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone() is None:
            return jsonify({"error": "Job not found"}), 404
        if request.method == "POST":
            db.execute("INSERT OR IGNORE INTO saved_jobs (user_id, job_id) VALUES (?,?)", (uid, job_id))
        else:
            db.execute("DELETE FROM saved_jobs WHERE user_id = ? AND job_id = ?", (uid, job_id))
    return jsonify({"ok": True})


init_db()

if __name__ == "__main__":
    app.run(debug=True)