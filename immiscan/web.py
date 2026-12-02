import hmac
import io
import logging
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, jsonify, render_template, request, send_file
from werkzeug.exceptions import HTTPException
from werkzeug.utils import secure_filename

from . import imaging
from .engine import Engine, HANDLED
from .immich import Immich
from .store import Store


def create_app(root: Path, input_root: Path, password: str) -> Flask:
    if not password or password == "replace-with-a-long-random-password":
        raise ValueError("Set a strong IMMISCAN_PASSWORD before starting ImmiScan.")
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024
    store = Store(root, input_root)
    engine = Engine(store)
    app.extensions["engine"] = engine

    @app.before_request
    def authorize():
        if request.path == "/health":
            return None
        auth = request.authorization
        if not auth or auth.type.lower() != "basic" or not hmac.compare_digest(auth.username or "", "admin") or not hmac.compare_digest((auth.password or "").encode(), password.encode()):
            return ("Authentication required", 401, {"WWW-Authenticate": 'Basic realm="ImmiScan", charset="UTF-8"'})
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = urlsplit(request.headers.get("Origin", ""))
            if origin.netloc != request.host or origin.scheme not in {"http", "https"} or request.headers.get("X-ImmiScan") != "1":
                return jsonify(error="Invalid request origin."), 403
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
        healthy = engine.thread is None or engine.thread.is_alive()
        return jsonify(status="ok" if healthy else "worker stopped"), 200 if healthy else 503

    @app.get("/")
    def index():
        return render_template("index.html")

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
        with engine.lock:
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
