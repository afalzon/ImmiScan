import contextlib
import hashlib
import re
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

from .engine import Engine
from .store import Store


def validate_password(password: object) -> str:
    if not isinstance(password, str) or not 10 <= len(password) <= 256 or "\x00" in password:
        raise ValueError("Password must be 10–256 characters.")
    return password


class Profiles:
    def __init__(self, root: Path, input_root: Path):
        self.root, self.input_root = root.resolve(), input_root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = self.root / "profiles.sqlite3"
        with self.connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS profiles (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
                    username TEXT UNIQUE COLLATE NOCASE, password_hash TEXT,
                    must_change INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 0,
                    input_root TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY, account TEXT NOT NULL, expires REAL NOT NULL
                )
            """)
        self.db.chmod(0o600)
        self.dummy_hash = generate_password_hash(secrets.token_urlsafe(32))
        self.engines = {"admin": Engine(Store(self.root, self.input_root))}
        for profile in self.list():
            self.engines[profile["id"]] = Engine(Store(self.root / "profiles" / profile["id"],
                                                       Path(profile["input_root"])))
        self.running = False

    @contextlib.contextmanager
    def connect(self):
        with self.lock:
            db = sqlite3.connect(self.db)
            db.row_factory = sqlite3.Row
            try:
                with db:
                    yield db
            finally:
                db.close()

    def list(self) -> list[dict]:
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT id, name, kind, username, input_root FROM profiles ORDER BY name COLLATE NOCASE, id")]

    def item(self, profile_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT * FROM profiles WHERE id=?", (profile_id,)).fetchone()
        if row is None:
            raise ValueError("Profile not found.")
        return dict(row)

    def authenticate(self, username: str, password: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM profiles WHERE kind='user' AND username=?", (username,)).fetchone()
        valid = check_password_hash(row["password_hash"] if row is not None else self.dummy_hash, password)
        if row is None or not valid:
            return None
        return dict(row)

    def create_session(self, account: str) -> str:
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self.connect() as db:
            db.execute("DELETE FROM sessions WHERE expires <= ?", (time.time(),))
            db.execute("INSERT INTO sessions VALUES (?,?,?)", (digest, account, time.time() + 12 * 60 * 60))
        return token

    def session_valid(self, token: object, account: object) -> bool:
        if not isinstance(token, str) or not isinstance(account, str):
            return False
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self.connect() as db:
            return db.execute("SELECT 1 FROM sessions WHERE token_hash=? AND account=? AND expires>?",
                              (digest, account, time.time())).fetchone() is not None

    def revoke_session(self, token: object):
        if isinstance(token, str):
            with self.connect() as db:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))

    def validate_inbox(self, profile_id: str, value: object):
        if not isinstance(value, str):
            raise ValueError("Inbox must be a directory path.")
        path = Path(value).resolve()
        for other in self.list():
            if other["id"] == profile_id:
                continue
            if path.is_relative_to(Path(other["input_root"])):
                raise ValueError("Inbox must not be inside another profile's input folder.")
        if profile_id != "admin":
            admin_inbox = Path(self.engines["admin"].store.config()["inbox"])
            if path == admin_inbox:
                raise ValueError("This input folder is already used by the admin profile.")

    def save_settings(self, profile_id: str, data: dict) -> dict:
        engine = self.engines[profile_id]
        with self.lock, engine.lock:
            if "inbox" in data:
                self.validate_inbox(profile_id, data["inbox"])
            if profile_id == "admin":
                for key in ("originals", "cropped"):
                    if key in data and isinstance(data[key], str) and Path(data[key]).resolve().is_relative_to(self.root / "profiles"):
                        raise ValueError("Admin output folders cannot be inside another profile's data directory.")
            result = engine.store.save_config(data)
            engine.last_cleanup = float("-inf")
            return result

    def create(self, data: dict) -> dict:
        name, kind, username, input_folder = (data.get(key) for key in ("name", "kind", "username", "input_root"))
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
            raise ValueError("Profile name must be 1–80 characters.")
        if not isinstance(kind, str) or kind not in {"open", "user"}:
            raise ValueError("Choose an open profile or a user account.")
        password_hash = None
        if kind == "user":
            if not isinstance(username, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{2,31}", username) or username.lower() == "admin":
                raise ValueError("Username must be 3–32 letters, numbers, dots, underscores or hyphens and cannot be admin.")
            password_hash = generate_password_hash(validate_password(data.get("password")))
            username = username.lower()
        else:
            username = None
        if not isinstance(input_folder, str) or not input_folder:
            raise ValueError("Choose an existing input folder.")
        folder = Path(input_folder).resolve()
        if not folder.is_relative_to(self.input_root) or folder == self.input_root or not folder.is_dir():
            raise ValueError(f"Choose an existing subfolder inside {self.input_root}.")
        with self.lock:
            for other in self.list():
                if other["name"].casefold() == name.strip().casefold():
                    raise ValueError("That profile name is already in use.")
                existing = Path(other["input_root"])
                if folder.is_relative_to(existing) or existing.is_relative_to(folder):
                    raise ValueError("Input folders for profiles cannot overlap.")
            admin_inbox = Path(self.engines["admin"].store.config()["inbox"])
            if name.strip().casefold() == "admin":
                raise ValueError("That profile name is reserved for the admin.")
            if admin_inbox.is_relative_to(folder):
                raise ValueError("The admin inbox cannot be inside another profile's input folder.")
            if username:
                with self.connect() as db:
                    if db.execute("SELECT 1 FROM profiles WHERE username=?", (username,)).fetchone():
                        raise ValueError("That username is already in use.")
            profile_id = uuid.uuid4().hex
            engine = Engine(Store(self.root / "profiles" / profile_id, folder))
            with self.connect() as db:
                db.execute("INSERT INTO profiles(id,name,kind,username,password_hash,must_change,input_root) VALUES (?,?,?,?,?,?,?)",
                           (profile_id, name.strip(), kind, username, password_hash, int(kind == "user"), str(folder)))
            self.engines[profile_id] = engine
            if self.running:
                engine.start()
            return {"id": profile_id, "name": name.strip(), "kind": kind, "username": username, "input_root": str(folder)}

    def reset_password(self, profile_id: str, password: object):
        hashed = generate_password_hash(validate_password(password))
        with self.lock:
            profile = self.item(profile_id)
            if profile["kind"] != "user":
                raise ValueError("Only user accounts have passwords.")
            with self.connect() as db:
                db.execute("UPDATE profiles SET password_hash=?, must_change=1, version=version+1 WHERE id=?",
                           (hashed, profile_id))

    def change_password(self, profile_id: str, current: object, new: object) -> int:
        if not isinstance(current, str):
            raise ValueError("Enter your current password.")
        new = validate_password(new)
        with self.lock:
            profile = self.item(profile_id)
            if profile["kind"] != "user" or not check_password_hash(profile["password_hash"], current):
                raise ValueError("Current password is incorrect.")
            if check_password_hash(profile["password_hash"], new):
                raise ValueError("Choose a different password.")
            hashed = generate_password_hash(new)
            with self.connect() as db:
                db.execute("UPDATE profiles SET password_hash=?, must_change=0, version=version+1 WHERE id=?",
                           (hashed, profile_id))
            return profile["version"] + 1

    def start(self):
        with self.lock:
            self.running = True
            for engine in self.engines.values():
                engine.start()

    def stop(self):
        with self.lock:
            self.running = False
            for engine in self.engines.values():
                engine.stop()
