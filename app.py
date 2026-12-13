"""FileBox: register, log in and keep any file. Runs locally or on AWS."""
import hashlib
import json
import logging
import os
import re
import secrets
import socket
import time
import urllib.request
from datetime import datetime, timezone
from functools import wraps

from flask import (Flask, abort, g, jsonify, redirect, render_template, request,
                   send_file, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from storage import AwsStore, LocalStore

MODE = os.getenv("FILEBOX_MODE", "local")
MAX_MB = int(os.getenv("MAX_UPLOAD_MB", "100"))
MAX_BYTES = MAX_MB * 1024 * 1024
SESSION_SECONDS = 8 * 3600
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "0") == "1"  # set to 1 once you use HTTPS
STARTED = time.time()

store = (AwsStore(os.getenv("AWS_REGION", "ap-south-2"), os.environ["USER_FILES_BUCKET"])
         if MODE == "aws" else LocalStore(os.getenv("LOCAL_DATA", "local_data")))

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_BYTES + 1024 * 1024
DUMMY_HASH = generate_password_hash("not-a-real-password")

log = logging.getLogger("filebox")
log.setLevel(logging.INFO)
log.addHandler(logging.FileHandler(os.environ["LOG_FILE"]) if os.getenv("LOG_FILE") else logging.StreamHandler())


def event(name, **details):
    """One JSON line per event, so CloudWatch metric filters can count them."""
    log.info(json.dumps({"event": name, "time": now(), **details}))


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def server_identity():
    """Ask EC2 which server this is (IMDSv2). Falls back to the computer's name."""
    if MODE == "aws":
        try:
            base = "http://169.254.169.254/latest/"
            token = urllib.request.urlopen(urllib.request.Request(
                base + "api/token", method="PUT",
                headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"}), timeout=1).read().decode()

            def read(path):
                return urllib.request.urlopen(urllib.request.Request(
                    base + "meta-data/" + path,
                    headers={"X-aws-ec2-metadata-token": token}), timeout=1).read().decode()

            return read("instance-id"), read("placement/availability-zone")
        except OSError:
            pass
    return socket.gethostname(), "local computer"


INSTANCE_ID, ZONE = server_identity()


@app.before_request
def load_session():
    g.user = g.session = None
    g.csrf = request.cookies.get("csrf") or secrets.token_urlsafe(32)
    if request.path == "/health" or request.path.startswith("/static/"):
        return
    sid = request.cookies.get("sid")
    if sid:
        session = store.get_session(hashlib.sha256(sid.encode()).hexdigest())
        if session and session["expiresAt"] > time.time():
            g.session, g.user = session, store.get_user(session["userId"])
    if request.method == "POST":
        sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf", "")
        if not secrets.compare_digest(sent.encode(), request.cookies.get("csrf", "").encode()) or not sent:
            abort(400)


@app.after_request
def secure_headers(response):
    if request.path != "/health" and not request.cookies.get("csrf"):
        response.set_cookie("csrf", g.csrf, httponly=True, samesite="Lax", secure=COOKIE_SECURE)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; connect-src 'self' https://*.amazonaws.com; frame-ancestors 'none'")
    if not request.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.context_processor
def shared_values():
    return {"user": g.get("user"), "csrf": g.get("csrf"), "instance": INSTANCE_ID, "zone": ZONE}


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not g.user:
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapper


@app.template_filter("size")
def size_text(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def user_id_for(email):
    # The same email always gives the same ID, so no extra table or index is needed.
    return "USR" + hashlib.sha256(email.encode()).hexdigest()[:24]


@app.get("/")
def home():
    return redirect(url_for("documents" if g.user else "login"))


@app.get("/health")
def health():
    return "OK", 200


@app.route("/register", methods=["GET", "POST"])
def register():
    error = None
    if request.method == "POST":
        name = request.form.get("name", "").strip()[:80]
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name:
            error = "Enter your name."
        elif len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            error = "Enter a valid email address."
        elif not 8 <= len(password) <= 128:
            error = "Use a password with 8 to 128 characters."
        else:
            uid = user_id_for(email)
            created = store.create_user({
                "userId": uid, "name": name, "email": email, "status": "ACTIVE",
                "passwordHash": generate_password_hash(password), "createdAt": now()})
            if created:
                store.bump("registrations")
                event("REGISTRATION", userId=uid)
                return redirect(url_for("login", created=1))
            error = "An account with this email already exists."
    return render_template("auth.html", mode="register", error=error)


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")[:128]
        account = store.get_user(user_id_for(email))
        matches = check_password_hash(account["passwordHash"] if account else DUMMY_HASH, password)
        if account and matches:
            sid = secrets.token_urlsafe(32)
            store.put_session({"sessionId": hashlib.sha256(sid.encode()).hexdigest(),
                               "userId": account["userId"],
                               "expiresAt": int(time.time()) + SESSION_SECONDS})
            store.bump("logins")
            event("LOGIN_SUCCESS", userId=account["userId"])
            response = redirect(url_for("documents"))
            response.set_cookie("sid", sid, max_age=SESSION_SECONDS, httponly=True,
                                samesite="Lax", secure=COOKIE_SECURE)
            return response
        event("LOGIN_FAILED")
        error = "Wrong email or password."
    return render_template("auth.html", mode="login", error=error, created=request.args.get("created"))


@app.post("/logout")
def logout():
    if g.session:
        store.delete_session(g.session["sessionId"])
    response = redirect(url_for("login"))
    response.delete_cookie("sid")
    return response


def uploaded_docs():
    docs = [d for d in store.list_docs(g.user["userId"]) if d["status"] == "UPLOADED"]
    return sorted(docs, key=lambda d: d["createdAt"], reverse=True)


@app.get("/documents")
@login_required
def documents():
    docs = uploaded_docs()
    return render_template("documents.html", docs=docs, used=sum(int(d["size"]) for d in docs),
                           max_mb=MAX_MB, max_bytes=MAX_BYTES)


@app.get("/profile")
@login_required
def profile():
    docs = uploaded_docs()
    return render_template("profile.html", count=len(docs), used=sum(int(d["size"]) for d in docs))


@app.get("/status")
@login_required
def status():
    return render_template("status.html", stats=store.stats(), mode=MODE,
                           uptime=int(time.time() - STARTED) // 60, served_at=now())


@app.post("/upload")
@login_required
def upload():
    """Step 1: give the browser permission to upload one file."""
    data = request.get_json(silent=True) or {}
    name = re.sub(r"[\x00-\x1f\x7f]", "", str(data.get("fileName", "")).replace("\\", "/").split("/")[-1])[-200:]
    size = data.get("size")
    if not name or not isinstance(size, int) or size < 0:
        return jsonify(error="Choose a file."), 400
    if size > MAX_BYTES:
        return jsonify(error=f"The file is larger than {MAX_MB} MB."), 400
    doc_id = "DOC" + secrets.token_hex(12)
    doc = {"userId": g.user["userId"], "documentId": doc_id, "fileName": name,
           "s3Key": f"users/{g.user['userId']}/documents/{doc_id}",
           "size": size, "status": "PENDING", "createdAt": now()}
    store.put_doc(doc)
    return jsonify(documentId=doc_id, **store.upload_target(doc, MAX_BYTES))


def own_doc(doc_id):
    doc = store.get_doc(g.user["userId"], doc_id)  # looked up under YOUR user ID only
    if not doc:
        abort(404)
    return doc


@app.post("/local-upload/<doc_id>")
@login_required
def local_upload(doc_id):
    """Used only on your laptop. On AWS the browser uploads to S3 instead."""
    doc = own_doc(doc_id)
    file = request.files.get("file")
    if MODE != "local" or doc["status"] != "PENDING" or not file:
        abort(400)
    path = store.path(doc["s3Key"])
    path.parent.mkdir(parents=True, exist_ok=True)
    file.save(path)
    return "", 204


@app.post("/upload/<doc_id>/complete")
@login_required
def upload_complete(doc_id):
    """Step 2: check that the file really arrived, then list it."""
    doc = own_doc(doc_id)
    size = store.file_size(doc["s3Key"])
    if size is None or size > MAX_BYTES:
        event("UPLOAD_FAILED", userId=g.user["userId"])
        return jsonify(error="The upload did not finish. Try again."), 400
    if doc["status"] != "UPLOADED":
        store.put_doc({**doc, "size": size, "status": "UPLOADED"})
        store.bump("uploads")
        event("FILE_UPLOAD", userId=g.user["userId"], documentId=doc_id)
    return jsonify(ok=True)


@app.get("/download/<doc_id>")
@login_required
def download(doc_id):
    doc = own_doc(doc_id)
    if doc["status"] != "UPLOADED":
        abort(404)
    store.bump("downloads")
    event("FILE_DOWNLOAD", userId=g.user["userId"], documentId=doc_id)
    if MODE == "aws":
        return redirect(store.download_url(doc))
    return send_file(store.path(doc["s3Key"]).resolve(), mimetype="application/octet-stream",
                     as_attachment=True, download_name=doc["fileName"])


@app.post("/delete/<doc_id>")
@login_required
def delete(doc_id):
    doc = own_doc(doc_id)
    store.delete_file(doc["s3Key"])
    store.delete_doc(g.user["userId"], doc_id)
    event("FILE_DELETE", userId=g.user["userId"], documentId=doc_id)
    return redirect(url_for("documents"))


@app.errorhandler(400)
@app.errorhandler(404)
@app.errorhandler(413)
@app.errorhandler(500)
def error_page(error):
    code = getattr(error, "code", 500)
    if code == 500:
        event("APPLICATION_ERROR", path=request.path)
    message = {400: "That request could not be checked. Reload the page and try again.",
               404: "We could not find that page or file.",
               413: f"The file is larger than {MAX_MB} MB."}.get(code, "Something went wrong. Try again.")
    return render_template("error.html", message=message), code


if __name__ == "__main__":
    app.run(port=int(os.getenv("PORT", "8000")))
