import hmac
import hashlib
import io
import logging
import os
import secrets
import tempfile
import threading
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, g, jsonify, render_template, request, send_file, session
from werkzeug.exceptions import HTTPException
from werkzeug.local import LocalProxy
from werkzeug.utils import secure_filename

from . import __version__, imaging
from .engine import HANDLED
from .immich import Immich
from .profiles import Profiles


def create_app(root: Path, input_root: Path, password: str) -> Flask:
    if not password or password == "replace-with-a-long-random-password":
        raise ValueError("Set a strong IMMISCAN_PASSWORD before starting ImmiScan.")
    app = Flask(__name__)
    app.jinja_env.globals["app_version"] = __version__
    app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
                      SESSION_COOKIE_SECURE=os.environ.get("IMMISCAN_SECURE_COOKIE") == "1",
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=12), SESSION_REFRESH_EACH_REQUEST=False)
    profiles = Profiles(root, input_root)
    secret_path = profiles.root / ".session-key"
    try:
        fd = os.open(secret_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as file:
            file.write(secrets.token_bytes(32))
    except FileExistsError:
        pass
    secret = secret_path.read_bytes()
    if len(secret) != 32:
        raise ValueError("Invalid session key. Restore the original /data/.session-key.")
    app.secret_key = secret
    admin_version = hmac.new(secret, password.encode(), hashlib.sha256).hexdigest()
    app.extensions["profiles"] = profiles
    app.extensions["engine"] = profiles.engines["admin"]
    login_lock = threading.Lock()
    attempts = {}
    engine = LocalProxy(lambda: g.engine)
    store = LocalProxy(lambda: g.engine.store)

    def identity():
        account = session.get("account")
        if not profiles.session_valid(session.get("token"), account):
            profiles.revoke_session(session.get("token"))
            session.clear()
            return None
        if account == "admin":
            if not hmac.compare_digest(str(session.get("version", "")), admin_version):
                profiles.revoke_session(session.get("token"))
                session.clear()
                return None
            return {"id": "admin", "name": "Admin", "kind": "admin", "must_change": False}
        if not isinstance(account, str):
            return None
        try:
            profile = profiles.item(account)
        except ValueError:
            profiles.revoke_session(session.get("token"))
            session.clear()
            return None
        if profile["kind"] != "user" or profile["version"] != session.get("version"):
            profiles.revoke_session(session.get("token"))
            session.clear()
            return None
        return profile

    @app.before_request
    def authorize():
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = urlsplit(request.headers.get("Origin", ""))
            if origin.netloc != request.host or origin.scheme not in {"http", "https"} or request.headers.get("X-ImmiScan") != "1":
                return jsonify(error="Invalid request origin."), 403
        if request.path in {"/health", "/", "/api/login", "/api/session"} or request.endpoint == "static":
            return None
        account = identity()
        if not account:
            return jsonify(error="Sign in required."), 401
        if request.path in {"/api/logout", "/api/change-password"}:
            g.account = account
            return None
        if account["must_change"]:
            return jsonify(error="Change your temporary password before continuing."), 403
        active = session.get("active", account["id"])
        if account["id"] == "admin" and active != "admin":
            profile = profiles.item(active)
            if profile["kind"] != "open":
                return jsonify(error="This profile cannot be opened by the admin."), 403
        elif account["id"] != "admin" and active != account["id"]:
            return jsonify(error="This profile is not available."), 403
        requested = request.args.get("profile") if request.endpoint == "image" else request.headers.get("X-ImmiScan-Profile")
        if requested != active:
            return jsonify(error="The active profile changed. Reload this page before continuing."), 409
        g.account, g.profile_id = account, active
        g.engine = profiles.engines[active]
        return None

    @app.after_request
    def headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' blob:; style-src 'self'; script-src 'self'; frame-ancestors 'none'"
        return response

    @app.errorhandler(Exception)
    def error_response(error):
        if isinstance(error, HTTPException):
            return jsonify(error=error.description), error.code
        if isinstance(error, HANDLED):
            logging.getLogger(__name__).warning("Request failed: %s", error)
            return jsonify(error=str(error)), 400
        app.logger.exception("Unexpected request failure")
        return jsonify(error="Unexpected server error. Check container logs."), 500

    def body() -> dict:
        data = request.get_json()
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        return data

    @app.get("/health")
    def health():
        healthy = all(worker.thread is None or worker.thread.is_alive() for worker in list(profiles.engines.values()))
        return jsonify(status="ok" if healthy else "worker stopped"), 200 if healthy else 503

    @app.get("/")
    def index():
        account = identity()
        if not account or account["must_change"]:
            return render_template("login.html")
        active = session.get("active", account["id"])
        profile_name = account["name"] if active == account["id"] else profiles.item(active)["name"]
        return render_template("index.html", profile_id=active, is_admin=account["id"] == "admin",
                               account_name=account["name"], profile_name=profile_name)

    @app.get("/api/session")
    def session_info():
        account = identity()
        return jsonify(authenticated=bool(account), must_change=bool(account and account["must_change"]),
                       username=account.get("username") if account and account["id"] != "admin" else "admin" if account else "")

    @app.post("/api/login")
    def login():
        now = time.monotonic()
        address = request.remote_addr or ""
        with login_lock:
            for key in list(attempts):
                attempts[key] = [attempt for attempt in attempts[key] if now - attempt < 60]
                if not attempts[key]:
                    del attempts[key]
            history = attempts.setdefault(address, [])
            if len(history) >= 10:
                return jsonify(error="Too many sign-in attempts. Wait a minute and try again."), 429
            history.append(now)
        data = body()
        username, supplied = data.get("username"), data.get("password")
        if not isinstance(username, str) or len(username) > 32 or not isinstance(supplied, str) or len(supplied) > 256:
            raise ValueError("Enter a valid username and password.")
        if username.lower() == "admin" and hmac.compare_digest(supplied.encode(), password.encode()):
            account, version, must_change = "admin", admin_version, False
        else:
            profile = profiles.authenticate(username, supplied)
            if not profile:
                return jsonify(error="Incorrect username or password."), 401
            account, version, must_change = profile["id"], profile["version"], bool(profile["must_change"])
        with login_lock:
            attempts.pop(address, None)
        profiles.revoke_session(session.get("token"))
        session.clear()
        session.permanent = True
        session.update(account=account, active=account, version=version, token=profiles.create_session(account))
        return jsonify(must_change=must_change)

    @app.post("/api/logout")
    def logout():
        profiles.revoke_session(session.get("token"))
        session.clear()
        return jsonify(message="Signed out.")

    @app.post("/api/change-password")
    def change_password():
        if g.account["id"] == "admin":
            raise ValueError("Change the admin password through IMMISCAN_PASSWORD in the container configuration.")
        data = body()
        version = profiles.change_password(g.account["id"], data.get("current_password"), data.get("new_password"))
        session["version"] = version
        return jsonify(message="Password changed.")

    def require_admin():
        if g.account["id"] != "admin":
            return jsonify(error="Admin access required."), 403
        return None

    @app.get("/api/profiles")
    def list_profiles():
        denied = require_admin()
        if denied:
            return denied
        return jsonify(profiles=profiles.list(), active=g.profile_id)

    @app.post("/api/profiles")
    def create_profile():
        denied = require_admin()
        if denied:
            return denied
        return jsonify(profile=profiles.create(body()))

    @app.post("/api/profiles/<profile_id>/reset-password")
    def reset_password(profile_id):
        denied = require_admin()
        if denied:
            return denied
        profiles.reset_password(profile_id, body().get("password"))
        return jsonify(message="Temporary password set. The user must change it at sign-in.")

    @app.post("/api/profiles/switch")
    def switch_profile():
        denied = require_admin()
        if denied:
            return denied
        profile_id = body().get("id")
        if profile_id != "admin" and (not isinstance(profile_id, str) or profiles.item(profile_id)["kind"] != "open"):
            raise ValueError("Only open profiles can be selected by the admin.")
        session["active"] = profile_id
        return jsonify(message="Profile changed.")

    @app.get("/api/state")
    def state():
        config = store.config()
        return jsonify(scans=store.rows("scans"), photos=store.rows("photos"),
                       active=engine.active, message=engine.message, mode=config["mode"], margin=config["margin"])

    @app.post("/api/mode")
    def set_mode():
        mode = body().get("mode")
        if not isinstance(mode, str):
            raise ValueError("Choose manual, semi or automatic mode.")
        with engine.lock:
            store.save_config({"mode": mode})
            engine.message = "Processing mode changed."
        return jsonify(message=engine.message, mode=mode)

    @app.get("/api/settings")
    def settings():
        return jsonify(store.config(public=True))

    @app.post("/api/settings")
    def save_settings():
        data = body()
        with profiles.lock, engine.lock:
            if "inbox" in data:
                profiles.validate_inbox(g.profile_id, data["inbox"])
            if g.profile_id == "admin":
                for key in ("originals", "cropped"):
                    if key in data and isinstance(data[key], str) and Path(data[key]).resolve().is_relative_to(profiles.root / "profiles"):
                        raise ValueError("Admin output folders cannot be inside another profile's data directory.")
            clear_key = data.pop("clear_api_key", False)
            if not isinstance(clear_key, bool):
                raise ValueError("Invalid clear API key option.")
            if not data.get("api_key") and not clear_key:
                data.pop("api_key", None)
            if clear_key:
                data["api_key"] = ""
            result = store.save_config(data)
            engine.last_cleanup = float("-inf")
            return jsonify(result)

    @app.post("/api/test-connection")
    def test_connection():
        client = Immich(store.config())
        try:
            return jsonify(client.test())
        finally:
            client.close()

    @app.post("/api/upload")
    def upload():
        file = request.files.get("scan")
        if not file or not file.filename:
            raise ValueError("Choose a scan to upload.")
        name = secure_filename(file.filename)
        suffix = Path(name).suffix.lower()
        if suffix not in imaging.EXTENSIONS:
            raise ValueError("Upload a JPEG, PNG, single-page TIFF or BMP image.")
        with tempfile.NamedTemporaryFile(dir=store.root, suffix=suffix) as temp:
            file.save(temp)
            temp.flush()
            scan_id = engine.ingest(Path(temp.name), name=name)
        return jsonify(id=scan_id)

    @app.get("/api/image/<kind>/<item_id>")
    def image(kind, item_id):
        if kind not in {"scans", "photos"}:
            raise ValueError("Invalid image collection.")
        item = store.item(kind, item_id)
        path = item["original"] if kind == "scans" else item["path"]
        if not path:
            raise ValueError("No readable original was captured for this scan.")
        preview = imaging.load_image(Path(path))
        preview.thumbnail((1800, 1800))
        output = io.BytesIO()
        preview.save(output, "JPEG", quality=85)
        output.seek(0)
        return send_file(output, mimetype="image/jpeg")

    @app.post("/api/scans/<scan_id>/detect")
    def detect(scan_id):
        with engine.lock:
            return jsonify(engine.detect(scan_id))

    @app.post("/api/scans/<scan_id>/whiteness")
    def scan_whiteness(scan_id):
        return jsonify(engine.scan_whiteness(scan_id, body().get("regions")))

    @app.get("/api/photos/<photo_id>/whiteness")
    def photo_whiteness(photo_id):
        return jsonify(engine.photo_whiteness(photo_id))

    @app.post("/api/scans/refresh")
    def refresh_scans():
        return jsonify(engine.refresh_scans())

    @app.post("/api/scans/<scan_id>/ignore")
    def ignore_scan(scan_id):
        engine.ignore_scan(scan_id)
        return jsonify(message=engine.message)

    @app.post("/api/scans/<scan_id>/process")
    def process(scan_id):
        data = body()
        regions = data.get("regions")
        if regions is not None:
            regions = imaging.validate_regions(regions)
        with engine.lock:
            scan = store.item("scans", scan_id)
            if scan["status"] not in {"inbox", "error", "recrop"} or not scan["original"]:
                raise ValueError("This scan is not available for processing.")
            engine.tasks.put(("process", scan_id, regions))
        return jsonify(message="Processing queued.")

    @app.post("/api/photos/<photo_id>/save")
    def save_photo(photo_id):
        engine.update_photo(photo_id, body())
        return jsonify(message="Review details saved.")

    @app.post("/api/photos/<photo_id>/rotate")
    def rotate_photo(photo_id):
        data = body()
        engine.rotate_photo(photo_id, data.get("degrees", 90))
        return jsonify(message="Rotation applied.")

    @app.post("/api/photos/<photo_id>/crop")
    def crop_photo(photo_id):
        engine.crop_photo(photo_id, body().get("region"))
        return jsonify(message="Crop applied.")

    @app.post("/api/photos/reset")
    def reset_photos():
        return jsonify(engine.reset_photos())

    @app.post("/api/photos/description")
    def batch_description():
        return jsonify(engine.update_batch_description(body().get("description")))

    @app.post("/api/photos/<photo_id>/return")
    def return_photo(photo_id):
        scan_id = engine.return_photo(photo_id)
        return jsonify(message="Returned to Step 1 for re-cropping.", scan_id=scan_id)

    @app.post("/api/photos/<photo_id>/remove")
    def remove_photo(photo_id):
        engine.remove_photo(photo_id)
        return jsonify(message=engine.message)

    @app.post("/api/photos/<photo_id>/import")
    def import_photo(photo_id):
        with engine.lock:
            photo = store.item("photos", photo_id)
            if photo["status"] not in {"review", "error"}:
                raise ValueError("This photo is not available for import.")
            engine.tasks.put(("import", photo_id, None))
        return jsonify(message="Import queued.")

    @app.post("/api/import")
    def import_all():
        with engine.lock:
            photos = [p for p in store.rows("photos") if p["status"] in {"review", "error"}]
            if not photos:
                raise ValueError("There are no reviewed photos to import.")
            for photo in photos:
                engine.tasks.put(("import", photo["id"], None))
        return jsonify(message=f"Queued {len(photos)} photo(s).")

    return app
