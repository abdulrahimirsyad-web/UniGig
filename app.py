import os
import sqlite3
from flask import Flask, jsonify, request, send_from_directory
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__, static_folder="static")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE_DIR, "jobs.db")


def get_db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT,
                pay TEXT,
                location TEXT,
                category TEXT,
                contact TEXT NOT NULL,
                delete_code TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        if db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0:
            samples = [
                ("Library Assistant", "Help shelve books and assist students.", "RM10/hour", "Main Library", "Library", "library@uni.edu"),
                ("Math Tutor", "Tutor first-year students in calculus.", "RM25/hour", "Block B", "Tutoring", "0123456789"),
                ("Cafe Helper", "Serve drinks during lunch hours.", "RM8/hour", "Student Cafe", "Food & Cafe", "cafe@uni.edu"),
            ]
            db.executemany(
                "INSERT INTO jobs (title, description, pay, location, category, contact) VALUES (?,?,?,?,?,?)",
                samples,
            )


@app.route("/")
def home():
    return send_from_directory("static", "index.html")


@app.route("/api/jobs", methods=["GET"])
def list_jobs():
    search = request.args.get("search", "").strip()
    category = request.args.get("category", "").strip()

    query = "SELECT * FROM jobs WHERE 1=1"
    params = []
    if search:
        query += " AND (title LIKE ? OR description LIKE ? OR location LIKE ?)"
        params += [f"%{search}%"] * 3
    if category and category != "All":
        query += " AND category = ?"
        params.append(category)
    query += " ORDER BY id DESC"

    with get_db() as db:
        rows = db.execute(query, params).fetchall()
    return jsonify([{k: v for k, v in dict(r).items() if k != "delete_code"} for r in rows])


@app.route("/api/jobs/<int:job_id>", methods=["GET"])
def get_job(job_id):
    with get_db() as db:
        row = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        return jsonify({"error": "Job not found"}), 404
    return jsonify({k: v for k, v in dict(row).items() if k != "delete_code"})


@app.route("/api/jobs", methods=["POST"])
def create_job():
    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()
    contact = str(data.get("contact", "")).strip()
    code = str(data.get("delete_code", "")).strip()

    if not title or not contact:
        return jsonify({"error": "Title and contact are required"}), 400
    if not (code.isascii() and code.isdigit() and 4 <= len(code) <= 8):
        return jsonify({"error": "Delete code must be 4 to 8 digits (numbers only)"}), 400
    if len(title) > 100 or len(str(data.get("description", ""))) > 2000:
        return jsonify({"error": "Text is too long"}), 400

    with get_db() as db:
        cur = db.execute(
            "INSERT INTO jobs (title, description, pay, location, category, contact, delete_code) VALUES (?,?,?,?,?,?,?)",
            (
                title,
                str(data.get("description", "")).strip(),
                str(data.get("pay", "")).strip(),
                str(data.get("location", "")).strip(),
                str(data.get("category", "Other")).strip(),
                contact,
                generate_password_hash(code),
            ),
        )
        new_id = cur.lastrowid
    return jsonify({"id": new_id}), 201


@app.route("/api/jobs/<int:job_id>", methods=["DELETE"])
def delete_job(job_id):
    data = request.get_json(silent=True) or {}
    code = str(data.get("delete_code", "")).strip()

    with get_db() as db:
        row = db.execute("SELECT delete_code FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            return jsonify({"error": "Job not found"}), 404
        if not row["delete_code"] or not check_password_hash(row["delete_code"], code):
            return jsonify({"error": "Wrong delete code"}), 403
        db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
    return jsonify({"ok": True})


init_db()

if __name__ == "__main__":
    app.run(debug=True)