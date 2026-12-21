"""
Web UI: title -> Myanmar knowledge video (Myanmar voice + Myanmar subtitle
+ matching visuals).

Local:       python app.py                 -> http://127.0.0.1:5000
Production:  gunicorn -w 1 --threads 8 -b 0.0.0.0:$PORT app:app
             (see Dockerfile / DEPLOY.md)

Environment variables:
  APP_PASSWORD        if set, the site asks for this password (recommended online)
  SECRET_KEY          session signing key (set a long random value online)
  OPENAI_API_KEY      optional, better Myanmar scripts
  PEXELS_API_KEY      optional, stock videos instead of images
  MAX_CONCURRENT_JOBS video renders at once (default 1; rendering is CPU-heavy)
  MAX_JOBS_PER_HOUR   per-IP job limit (default 10)
  JOB_TTL_HOURS       delete finished job files after this long (default 24)
  PORT                port to listen on (default 5000)
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import shutil
import threading
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path

from flask import (Flask, abort, jsonify, redirect, render_template, request,
                   send_from_directory, session, url_for)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

import pipeline

BASE = Path(__file__).resolve().parent
JOBS_DIR = BASE / "jobs"
JOBS_DIR.mkdir(exist_ok=True)

_env = BASE / ".env"
if _env.exists():
    for line in _env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "") == "1",
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,
)

APP_PASSWORD = os.environ.get("APP_PASSWORD", "")
MAX_CONCURRENT = max(1, int(os.environ.get("MAX_CONCURRENT_JOBS", "1")))
MAX_PER_HOUR = max(1, int(os.environ.get("MAX_JOBS_PER_HOUR", "10")))
JOB_TTL_HOURS = float(os.environ.get("JOB_TTL_HOURS", "24"))

jobs: dict[str, dict] = {}
jobs_lock = threading.Lock()
render_slots = threading.Semaphore(MAX_CONCURRENT)
job_starts: dict[str, deque] = defaultdict(deque)
rate_lock = threading.Lock()


# --------------------------------------------------------------------------- #
# auth (single shared password; leave APP_PASSWORD empty for local use)
# --------------------------------------------------------------------------- #
def logged_in() -> bool:
    return not APP_PASSWORD or session.get("auth") is True


@app.before_request
def require_login():
    if request.endpoint in {"login", "healthz", "static"}:
        return None
    if logged_in():
        return None
    if request.path.startswith("/api/"):
        return jsonify(error="Login လိုပါတယ်။"), 401
    return redirect(url_for("login", next=request.path))


@app.route("/login", methods=["GET", "POST"])
def login():
    if not APP_PASSWORD:
        return redirect(url_for("index"))
    error = ""
    if request.method == "POST":
        supplied = request.form.get("password", "")
        if hmac.compare_digest(
                hashlib.sha256(supplied.encode()).digest(),
                hashlib.sha256(APP_PASSWORD.encode()).digest()):
            session["auth"] = True
            return redirect(request.args.get("next") or url_for("index"))
        error = "Password မှားနေပါတယ်။"
        time.sleep(1)  # slow down guessing
    return render_template("login.html", error=error)


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.get("/healthz")
def healthz():
    return jsonify(ok=True)


# --------------------------------------------------------------------------- #
# jobs
# --------------------------------------------------------------------------- #
def _set_job(job_id: str, **fields) -> None:
    with jobs_lock:
        jobs.setdefault(job_id, {}).update(fields)
        snapshot = dict(jobs[job_id])
    (JOBS_DIR / job_id).mkdir(parents=True, exist_ok=True)
    (JOBS_DIR / job_id / "job.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")


def _worker(job_id: str, title: str, options: dict) -> None:
    _set_job(job_id, status="queued", progress=0,
             message="အလှည့်စောင့်နေပါတယ်…")
    with render_slots:  # only N renders at a time; the rest queue here
        try:
            _set_job(job_id, status="running", progress=0,
                     message="စတင်နေပါတယ်…")
            result = pipeline.run_job(
                JOBS_DIR / job_id, title, options,
                progress=lambda pct, msg: _set_job(
                    job_id, status="running", progress=pct, message=msg),
            )
            _set_job(job_id, status="done", progress=100,
                     message="ပြီးပါပြီ။", result=result)
        except Exception as exc:
            _set_job(job_id, status="error", message=str(exc))


def _rate_limited(ip: str) -> bool:
    now = time.time()
    with rate_lock:
        starts = job_starts[ip]
        while starts and starts[0] < now - 3600:
            starts.popleft()
        if len(starts) >= MAX_PER_HOUR:
            return True
        starts.append(now)
        return False


def _cleanup_loop() -> None:
    while True:
        time.sleep(3600)
        cutoff = time.time() - JOB_TTL_HOURS * 3600
        for job_dir in JOBS_DIR.iterdir():
            try:
                if job_dir.is_dir() and job_dir.stat().st_mtime < cutoff:
                    shutil.rmtree(job_dir, ignore_errors=True)
                    with jobs_lock:
                        jobs.pop(job_dir.name, None)
            except OSError:
                pass


threading.Thread(target=_cleanup_loop, daemon=True).start()


@app.get("/")
def index():
    return render_template("index.html", auth_enabled=bool(APP_PASSWORD))


@app.post("/api/jobs")
def create_job():
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    if not title:
        return jsonify(error="ခေါင်းစဉ် ထည့်ပေးပါ။"), 400
    if len(title) > 200:
        return jsonify(error="ခေါင်းစဉ် ရှည်လွန်းပါတယ်။"), 400
    if len(data.get("custom_script") or "") > 30000:
        return jsonify(error="Script ရှည်လွန်းပါတယ်။"), 400
    if _rate_limited(request.remote_addr or "unknown"):
        return jsonify(
            error=f"တစ်နာရီအတွင်း {MAX_PER_HOUR} ပုဒ်ပဲ ထုတ်လို့ရပါတယ်။ "
                  "ခဏနေမှ ပြန်စမ်းပါ။"), 429

    minutes = float(data.get("minutes", 1))
    options = {
        "minutes": minutes if minutes in {1, 3, 5, 10} else 1,
        "voice": data.get("voice") if data.get("voice") in {"thiha", "nilar"}
                 else "thiha",
        "speed": min(1.25, max(0.9, float(data.get("speed", 1.0)))),
        "ratio": data.get("ratio") if data.get("ratio") in {"9:16", "16:9", "1:1"}
                 else "9:16",
        "style": data.get("style")
                 if data.get("style") in {"documentary", "fun", "story"}
                 else "documentary",
        "burn_subtitle": bool(data.get("burn_subtitle", True)),
        "subtitle_size": min(30, max(14, int(data.get("subtitle_size", 20)))),
        "custom_script": data.get("custom_script", ""),
    }
    job_id = uuid.uuid4().hex[:12]
    _set_job(job_id, status="queued", progress=0, message="စောင့်နေပါတယ်…",
             title=title)
    threading.Thread(target=_worker, args=(job_id, title, options),
                     daemon=True).start()
    return jsonify(job_id=job_id)


@app.get("/api/jobs/<job_id>")
def job_status(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
    if job is None:
        saved = JOBS_DIR / job_id / "job.json"
        if not saved.exists():
            abort(404)
        job = json.loads(saved.read_text(encoding="utf-8"))
    return jsonify(job)


@app.get("/download/<job_id>/<filename>")
def download(job_id: str, filename: str):
    safe = secure_filename(filename)
    if not (JOBS_DIR / job_id / safe).exists():
        abort(404)
    return send_from_directory(JOBS_DIR / job_id, safe, as_attachment=True)


@app.get("/watch/<job_id>/<filename>")
def watch(job_id: str, filename: str):
    safe = secure_filename(filename)
    if not (JOBS_DIR / job_id / safe).exists():
        abort(404)
    return send_from_directory(JOBS_DIR / job_id, safe)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    host = os.environ.get("HOST", "127.0.0.1")
    app.run(host=host, port=port, debug=False, threaded=True)
