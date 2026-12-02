import contextlib
import datetime as dt
import json
import math
import re
import sqlite3
import threading
from pathlib import Path
from urllib.parse import urlsplit


def metadata(data: dict) -> dict:
    date = data.get("date", "")
    if not isinstance(date, str) or not re.fullmatch(r"(?:\d{4}(?:-\d{2}(?:-\d{2})?)?)?", date):
        raise ValueError("Date must be blank, YYYY, YYYY-MM or YYYY-MM-DD.")
    if date:
        parts = date.split("-")
        dt.date(int(parts[0]), int(parts[1]) if len(parts) > 1 else 1, int(parts[2]) if len(parts) > 2 else 1)
    tags = data.get("tags", "")
    if not isinstance(tags, str) or len(tags) > 1000 or any(c in tags for c in "\r\n\x00"):
        raise ValueError("Tags must be comma-separated text, at most 1000 characters.")
    description = data.get("description", "")
    if not isinstance(description, str) or len(description) > 2000 or any(c in description for c in "\r\n\x00"):
        raise ValueError("Description must be a single line of text, at most 2000 characters.")
    approximate = data.get("approximate", False)
    if not isinstance(approximate, bool):
        raise ValueError("Approximate must be a boolean.")
    return {"date": date, "tags": list(dict.fromkeys(t.strip() for t in tags.split(",") if t.strip())),
            "approximate": bool(date) and (len(date) < 10 or approximate), "description": description.strip()}


class Store:
    def __init__(self, root: Path, input_root: Path):
        self.root, self.input_root = root.resolve(), input_root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = self.root / "immiscan.sqlite3"
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS scans (
                    id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE, name TEXT NOT NULL,
                    original TEXT NOT NULL, status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '',
                    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS photos (
                    id TEXT PRIMARY KEY, scan_id TEXT NOT NULL REFERENCES scans(id),
                    name TEXT NOT NULL, path TEXT NOT NULL, metadata TEXT NOT NULL,
                    status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '', asset_id TEXT,
                    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(photos)")}
            if "imported_at" not in columns:
                db.execute("ALTER TABLE photos ADD COLUMN imported_at TEXT")
                db.execute("UPDATE photos SET imported_at=CURRENT_TIMESTAMP WHERE status='imported'")
            db.execute("INSERT OR IGNORE INTO config VALUES (1, ?)", (json.dumps(self.defaults()),))
            db.execute("UPDATE scans SET status='error', error='Processing interrupted; retry this scan.' WHERE status='processing'")
            db.execute("UPDATE photos SET status='error', error='Import interrupted; retry to verify the existing upload.' WHERE status='importing'")
        self.db.chmod(0o600)

    def defaults(self) -> dict:
        return {"mode": "manual", "server_name": "Immich", "server_url": "", "api_key": "",
                "inbox": str(self.input_root), "originals": str(self.root / "originals"),
                "cropped": str(self.root / "cropped"), "backing_enabled": True,
                "backing_colour": "#ff00ff", "colour_tolerance": 55,
                "margin": 0.008, "min_photo_area": 0.04, "default_tags": "", "default_date": "", "default_description": "",
                "watch_enabled": True, "blank_filter_enabled": False, "blank_white_percent": 98,
                "retention_mode": "imported_all", "retention_days": 15}

    @contextlib.contextmanager
    def connect(self):
        with self.lock:
            db = sqlite3.connect(self.db)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            try:
                with db:
                    yield db
            finally:
                db.close()

    def config(self, public: bool = False) -> dict:
        with self.connect() as db:
            config = json.loads(db.execute("SELECT value FROM config WHERE id=1").fetchone()[0])
        config.setdefault("blank_filter_enabled", False)
        config.setdefault("blank_white_percent", 98)
        config.setdefault("default_description", "")
        config.setdefault("retention_mode", "imported_all")
        config.setdefault("retention_days", 15)
        if public:
            config["api_key_set"] = bool(config.pop("api_key"))
        return config

    def save_config(self, data: dict) -> dict:
        config = self.config()
        if set(data) - set(config):
            raise ValueError("Unknown settings field.")
        config.update(data)
        if config["retention_mode"] not in {"off", "imported_originals", "imported_all", "all"}:
            raise ValueError("Choose a valid data cleanup option.")
        if (isinstance(config["retention_days"], bool) or not isinstance(config["retention_days"], int)
                or not 1 <= config["retention_days"] <= 36500):
            raise ValueError("Data retention must be between 1 and 36500 days.")
        if config["mode"] not in {"manual", "semi", "automatic"}:
            raise ValueError("Choose manual, semi or automatic mode.")
        for key in ("watch_enabled", "backing_enabled", "blank_filter_enabled"):
            if not isinstance(config[key], bool):
                raise ValueError(f"{key} must be a boolean.")
        for key, low, high in (("margin", -0.3, 0.2), ("colour_tolerance", 1, 200),
                               ("min_photo_area", 0.005, 0.9), ("blank_white_percent", 1, 100)):
            value = config[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f"{key} must be between {low} and {high}.")
        if not isinstance(config["backing_colour"], str) or not re.fullmatch("#[0-9a-fA-F]{6}", config["backing_colour"]):
            raise ValueError("Choose a valid backing colour.")
        if not isinstance(config["server_name"], str) or not 1 <= len(config["server_name"]) <= 80:
            raise ValueError("Server name must be 1–80 characters.")
        for key in ("server_url", "api_key"):
            if not isinstance(config[key], str) or len(config[key]) > 4096 or any(c in config[key] for c in "\r\n\x00"):
                raise ValueError(f"Invalid {key}.")
        config["server_url"] = config["server_url"].strip().rstrip("/")
        if config["server_url"]:
            url = urlsplit(config["server_url"])
            if url.scheme not in {"https", "http"} or not url.netloc or url.username or url.password or url.query or url.fragment:
                raise ValueError("Use an http(s) Immich URL without credentials, query or fragment.")
        metadata({"date": config["default_date"], "tags": config["default_tags"], "description": config["default_description"]})
        paths = []
        for key, parent in (("inbox", self.input_root), ("originals", self.root), ("cropped", self.root)):
            if not isinstance(config[key], str):
                raise ValueError(f"{key} must be a directory path.")
            path = Path(config[key]).resolve()
            if not path.is_relative_to(parent) or (key != "inbox" and path == self.root):
                raise ValueError(f"{key} must be inside {parent}.")
            paths.append(path)
            config[key] = str(path)
        for index, first in enumerate(paths):
            for other in paths[index + 1:]:
                if first.is_relative_to(other) or other.is_relative_to(first):
                    raise ValueError("Inbox, originals and cropped directories cannot overlap.")
        if config["mode"] == "automatic" and (not config["server_url"] or not config["api_key"]):
            raise ValueError("Configure an Immich URL and API key before enabling automatic mode.")
        for path in paths:
            if path == paths[0]:
                if not path.is_dir():
                    raise ValueError("Inbox must exist inside the mounted input directory.")
            else:
                path.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("UPDATE config SET value=? WHERE id=1", (json.dumps(config),))
        return self.config(public=True)

    def rows(self, table: str) -> list[dict]:
        if table not in {"photos", "scans"}:
            raise ValueError("Invalid collection.")
        with self.connect() as db:
            result = [dict(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY created, rowid")]
        for row in result:
            row["file_available"] = bool(row["original" if table == "scans" else "path"])
            for key in ("path", "original", "fingerprint"):
                row.pop(key, None)
            if "metadata" in row:
                row["metadata"] = json.loads(row["metadata"])
                row["metadata"].setdefault("description", "")
        return result

    def item(self, table: str, item_id: str) -> dict:
        if table not in {"photos", "scans"}:
            raise ValueError("Invalid collection.")
        with self.connect() as db:
            row = db.execute(f"SELECT * FROM {table} WHERE id=?", (item_id,)).fetchone()
        if row is None:
            raise ValueError("Item not found.")
        return dict(row)
