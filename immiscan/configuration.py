import json
from collections.abc import Mapping
from pathlib import Path

from .profiles import Profiles, validate_password


def apply_environment(profiles: Profiles, environment: Mapping[str, str]):
    defaults = profiles.engines["admin"].store.defaults()
    names = {f"IMMISCAN_{key.upper()}": key for key in defaults}
    allowed = {*names, "IMMISCAN_PASSWORD", "IMMISCAN_SECURE_COOKIE", "IMMISCAN_IMAGE", "IMMISCAN_PROFILES"}
    unknown = sorted(key for key in environment if key.startswith("IMMISCAN_") and key not in allowed)
    if unknown:
        raise ValueError(f"Unknown ImmiScan environment setting: {unknown[0]}.")
    if environment.get("IMMISCAN_SECURE_COOKIE", "0") not in {"0", "1"}:
        raise ValueError("IMMISCAN_SECURE_COOKIE must be 0 or 1.")
    settings = {}
    for name, key in names.items():
        if name not in environment:
            continue
        value = environment[name]
        default = defaults[key]
        if isinstance(default, bool):
            if value.lower() not in {"true", "false", "1", "0"}:
                raise ValueError(f"{name} must be true, false, 1 or 0.")
            settings[key] = value.lower() in {"true", "1"}
        elif isinstance(default, (int, float)):
            try:
                settings[key] = int(value) if key == "retention_days" else float(value)
            except ValueError:
                raise ValueError(f"{name} must be a valid number.") from None
        else:
            settings[key] = value

    entries = []
    if "IMMISCAN_PROFILES" in environment:
        try:
            entries = json.loads(environment["IMMISCAN_PROFILES"])
        except json.JSONDecodeError:
            raise ValueError("IMMISCAN_PROFILES must be valid JSON.") from None
        if not isinstance(entries, list):
            raise ValueError("IMMISCAN_PROFILES must be a JSON array.")
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) - {"name", "kind", "username", "password", "input_root", "settings"}:
            raise ValueError("Each configured profile must be an object with supported profile fields.")
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
            raise ValueError("Each configured profile needs a name of 1-80 characters.")
        identity = name.strip().casefold()
        if identity in seen:
            raise ValueError("Configured profile names must be unique.")
        seen.add(identity)
        if entry.get("kind") not in ("open", "user"):
            raise ValueError("Configured profiles must use kind open or user.")
        if entry["kind"] == "open" and entry.get("username") is not None:
            raise ValueError("Open profiles cannot have a username.")
        if not isinstance(entry.get("settings", {}), dict):
            raise ValueError("Profile settings must be a JSON object.")
        for key, value in entry.get("settings", {}).items():
            if key not in defaults:
                raise ValueError("Unknown profile settings field.")
            default = defaults[key]
            if isinstance(default, bool):
                valid = isinstance(value, bool)
            elif isinstance(default, (int, float)):
                valid = isinstance(value, (int, float)) and not isinstance(value, bool)
            else:
                valid = isinstance(value, str)
            if not valid:
                raise ValueError(f"Invalid type for profile setting {key}.")
        if "password" in entry:
            if entry.get("kind") != "user":
                raise ValueError("Only user accounts can have a configured temporary password.")
            validate_password(entry["password"])

    with profiles.lock:
        if settings:
            profiles.save_settings("admin", settings)
        for entry in entries:
            name = entry["name"].strip()
            existing = next((item for item in profiles.list() if item["name"].casefold() == name.casefold()), None)
            if existing:
                folder = entry.get("input_root")
                username = entry.get("username")
                if (not isinstance(folder, str) or existing["input_root"] != str(Path(folder).resolve())
                        or existing["kind"] != entry.get("kind")
                        or existing["username"] != (username.lower() if isinstance(username, str) else username)):
                    raise ValueError("An existing configured profile's type, username and input root cannot change.")
                profile = existing
            else:
                profile = profiles.create(entry)
            profile_settings = dict(entry.get("settings", {}))
            store = profiles.engines[profile["id"]].store
            for key, root in (("inbox", store.input_root), ("originals", store.root), ("cropped", store.root)):
                value = profile_settings.get(key)
                if isinstance(value, str) and not Path(value).is_absolute():
                    profile_settings[key] = str(root / value)
            if profile_settings:
                profiles.save_settings(profile["id"], profile_settings)
