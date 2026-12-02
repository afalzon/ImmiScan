import datetime as dt
import subprocess
from pathlib import Path

import requests


class ImportFailure(Exception):
    pass


class Immich:
    def __init__(self, config: dict):
        if not config["server_url"] or not config["api_key"]:
            raise ImportFailure("Set the Immich server URL and API key in Settings.")
        self.base = config["server_url"].rstrip("/")
        if not self.base.endswith("/api"):
            self.base += "/api"
        self.session = requests.Session()
        self.session.headers["x-api-key"] = config["api_key"]

    def close(self):
        self.session.close()

    def call(self, method: str, path: str, **kwargs):
        try:
            response = self.session.request(method, self.base + path, timeout=(15, 300),
                                            allow_redirects=False, **kwargs)
        except requests.RequestException as error:
            raise ImportFailure("Cannot reach Immich. Check its URL, network and TLS certificate.") from error
        if not 200 <= response.status_code < 300:
            try:
                body = response.json()
                detail = body.get("message", "") if isinstance(body, dict) else ""
            except ValueError:
                detail = ""
            detail = str(detail).replace(self.session.headers["x-api-key"], "[redacted]")[:500]
            raise ImportFailure(f"Immich {method} {path}: HTTP {response.status_code}. {detail}")
        try:
            return response.json()
        except ValueError as error:
            raise ImportFailure("Immich returned invalid JSON; check the server URL.") from error

    def test(self):
        result = self.call("GET", "/server/about")
        return {"message": "Connected to Immich.", "version": result.get("version", "unknown")}

    def upload(self, path: Path, photo_id: str, date: str, name: str) -> str:
        timestamp = dt.datetime.now(dt.timezone.utc).isoformat()
        taken = timestamp
        if date:
            parts = date.split("-")
            taken = dt.datetime(int(parts[0]), int(parts[1]) if len(parts) > 1 else 1,
                                int(parts[2]) if len(parts) > 2 else 1, 12, tzinfo=dt.timezone.utc).isoformat()
        about = self.call("GET", "/server/about")
        version = str(about.get("version", "")).lstrip("v").split(".")[0]
        if not version.isdigit() or int(version) < 2:
            raise ImportFailure("ImmiScan requires Immich 2.x or 3.x with a readable server version.")
        data = {"fileCreatedAt": taken, "fileModifiedAt": timestamp}
        if int(version) < 3:
            data.update(deviceAssetId=photo_id, deviceId="immiscan")
        with path.open("rb") as file:
            result = self.call("POST", "/assets", data=data,
                               files={"assetData": (name, file, "image/jpeg")})
        if not isinstance(result, dict) or not isinstance(result.get("id"), str) or not result["id"]:
            raise ImportFailure("Immich did not return an asset ID. The photo remains queued.")
        return result["id"]

    def tag(self, asset_id: str, tags: list[str]):
        result = self.call("PUT", "/tags", json={"tags": tags})
        if not isinstance(result, list) or len(result) != len(tags):
            raise ImportFailure("Immich did not confirm all requested tags.")
        for tag in result:
            if not isinstance(tag, dict) or not isinstance(tag.get("id"), str):
                raise ImportFailure("Immich returned an invalid tag.")
            updates = self.call("PUT", f"/tags/{tag['id']}/assets", json={"ids": [asset_id]})
            if not isinstance(updates, list) or not any(
                item.get("id") == asset_id and (item.get("success") is True or item.get("error") == "duplicate")
                for item in updates if isinstance(item, dict)
            ):
                raise ImportFailure("Immich did not confirm the tag assignment. Retry the import.")


def prepare_upload(source: Path, target: Path, info: dict):
    from shutil import copyfile

    copyfile(source, target)
    tags = list(dict.fromkeys(["scanned", *info["tags"]]))
    if info["approximate"]:
        tags.append("date-approximate")
    args = ["exiftool", "-overwrite_original", "-charset", "IPTC=UTF8", "-IPTC:CodedCharacterSet=UTF8"]
    if info["date"]:
        parts = info["date"].split("-")
        date = f"{parts[0]}:{parts[1] if len(parts) > 1 else '01'}:{parts[2] if len(parts) > 2 else '01'} 12:00:00"
        args += [f"-DateTimeOriginal={date}", f"-CreateDate={date}", "-OffsetTimeOriginal=+00:00", "-OffsetTimeDigitized=+00:00"]
    if info.get("description"):
        args.append(f"-XMP-dc:Description={info['description']}")
    for tag in tags:
        if tag != "new":
            args += [f"-IPTC:Keywords+={tag}", f"-XMP-digiKam:TagsList+={tag}"]
    try:
        subprocess.run([*args, str(target)], check=True, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        raise ImportFailure("Could not write upload metadata with ExifTool. Check container logs and file permissions.") from error
