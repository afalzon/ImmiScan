import hashlib
import json
import logging
import math
import os
import queue
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

from PIL import Image
import cv2

from . import imaging
from .immich import Immich, ImportFailure, prepare_upload
from .store import Store, metadata

log = logging.getLogger(__name__)
HANDLED = (OSError, ValueError, ImportFailure, cv2.error, Image.DecompressionBombError)


def source_fingerprint(source: Path, stat: os.stat_result) -> str:
    signature = (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_dev, stat.st_ino)
    return hashlib.sha256(f"{source.resolve()}:{signature}".encode()).hexdigest()


def file_hash(path: Path) -> str:
    before = path.stat()
    with path.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    after = path.stat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
        raise ValueError(f"{path.name} changed while refreshing. Wait until copying finishes and try again.")
    return digest


class Engine:
    def __init__(self, store: Store):
        self.store = store
        self.lock = threading.RLock()
        self.tasks = queue.Queue()
        self.stop_event = threading.Event()
        self.thread = None
        self.observed = {}
        self.message = ""
        self.active = ""
        self.last_cleanup = float("-inf")

    def start(self):
        self.thread = threading.Thread(target=self.run, name="immiscan-worker", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=25)

    def error(self, table: str, item_id: str, error: Exception):
        message = str(error)[:1000]
        log.error("%s %s: %s", table, item_id, message)
        with self.store.connect() as db:
            db.execute(f"UPDATE {table} SET status='error', error=? WHERE id=?", (message, item_id))
        self.message = message

    def ingest(self, source: Path, fingerprint: str | None = None, name: str | None = None) -> str:
        with self.lock:
            if fingerprint:
                with self.store.connect() as db:
                    old = db.execute("SELECT id FROM scans WHERE fingerprint=?", (fingerprint,)).fetchone()
                    stat = source.stat()
                    legacy = hashlib.sha256(f"{source.resolve()}:{(stat.st_size, stat.st_mtime_ns)}".encode()).hexdigest()
                    previous = db.execute("SELECT id, original FROM scans WHERE fingerprint=?", (legacy,)).fetchone()
                if old:
                    return old[0]
                if previous and previous["original"] and Path(previous["original"]).is_file():
                    if file_hash(source) == file_hash(Path(previous["original"])):
                        return previous["id"]
            config = self.store.config()
            scan_id = uuid.uuid4().hex
            directory = Path(config["originals"])
            directory.mkdir(parents=True, exist_ok=True)
            destination = directory / (scan_id + source.suffix.lower())
            temporary = destination.with_suffix(".partial")
            before = source.stat()
            try:
                with source.open("rb") as src, temporary.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                    dst.flush()
                    os.fsync(dst.fileno())
                after = source.stat()
                if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                        after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                    raise ValueError("Scan changed during copying; wait until the scanner finishes.")
                imaging.load_image(temporary)
                os.replace(temporary, destination)
                with self.store.connect() as db:
                    db.execute("INSERT INTO scans(id,fingerprint,name,original,status) VALUES (?,?,?,?, 'inbox')",
                               (scan_id, fingerprint, name or source.name, str(destination)))
            except HANDLED:
                temporary.unlink(missing_ok=True)
                destination.unlink(missing_ok=True)
                raise
            return scan_id

    def finish_inbox_copy(self, pending: Path, scan_id: str, expected: os.stat_result | None = None):
        scan = self.store.item("scans", scan_id)
        original = Path(scan["original"]) if scan["original"] else None
        stat = pending.lstat()
        same_file = expected is None or (
            stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns
        ) == (expected.st_dev, expected.st_ino, expected.st_size, expected.st_mtime_ns)
        if (pending.is_symlink() or not pending.is_file() or not same_file or not original
                or not original.is_file() or file_hash(pending) != file_hash(original)):
            recovered = pending.parent / f"recovered-{uuid.uuid4().hex}{pending.suffix}"
            os.link(pending, recovered, follow_symlinks=False)
            pending.unlink()
            raise ValueError(f"Scanner file changed or its saved copy is unavailable; kept it as {recovered.name}.")
        pending.unlink()
        with self.store.connect() as db:
            db.execute("UPDATE scans SET fingerprint=NULL WHERE id=?", (scan_id,))

    def clear_inbox_copy(self, source: Path, scan_id: str, expected: os.stat_result):
        pending = source.with_name(f".immiscan-pending-{scan_id}-{uuid.uuid4().hex}{source.suffix.lower()}")
        source.rename(pending)
        self.finish_inbox_copy(pending, scan_id, expected)

    def watch(self):
        config = self.store.config()
        if not config["watch_enabled"]:
            return
        inbox = Path(config["inbox"])
        seen = {}
        for source in sorted(inbox.iterdir()):
            pending = re.fullmatch(r"\.immiscan-pending-([0-9a-f]{32})-[0-9a-f]{32}\.[a-z]+", source.name)
            if pending:
                try:
                    stat = source.lstat()
                    signature = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
                    seen[str(source)] = signature
                    if self.observed.get(str(source)) != signature or time.time() - stat.st_mtime < 5:
                        continue
                    self.finish_inbox_copy(source, pending.group(1))
                except HANDLED as error:
                    self.message = f"Cannot clear scanner file {source.name}: {error}"
                    log.error("%s", self.message)
                continue
            if source.is_symlink() or not source.is_file() or source.suffix.lower() not in imaging.EXTENSIONS:
                continue
            stat = source.stat()
            signature = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
            seen[str(source)] = signature
            if not stat.st_size or self.observed.get(str(source)) != signature or time.time() - stat.st_mtime < 5:
                continue
            fingerprint = source_fingerprint(source, stat)
            try:
                scan_id = self.ingest(source, fingerprint)
            except HANDLED as error:
                # Remember failed files so an unreadable scan does not retry forever.
                with self.store.connect() as db:
                    db.execute("INSERT OR IGNORE INTO scans(id,fingerprint,name,original,status,error) VALUES (?,?,?,?, 'error',?)",
                               (uuid.uuid4().hex, fingerprint, source.name, "", str(error)[:1000]))
                self.message = f"{source.name}: {error}"
                log.error("Inbox scan rejected: %s", self.message)
                continue
            try:
                self.clear_inbox_copy(source, scan_id, stat)
            except HANDLED as error:
                self.message = f"Cannot clear scanner file {source.name}: {error}"
                log.error("%s", self.message)
        self.observed = seen

    def ignore_scan(self, scan_id: str):
        with self.lock:
            if not self.tasks.empty():
                raise ValueError("Wait for queued processing and imports to finish before ignoring a scan.")
            scan = self.store.item("scans", scan_id)
            if scan["status"] not in {"inbox", "error", "recrop"}:
                raise ValueError("This scan is not available to ignore.")
            with self.store.connect() as db:
                db.execute("UPDATE scans SET status=? WHERE id=?", ("ignored_" + scan["status"], scan_id))
            self.message = f"Ignored {scan['name']} in Step 1. Its saved original and photos were kept."

    def refresh_scans(self) -> dict:
        with self.lock:
            if not self.tasks.empty():
                raise ValueError("Wait for queued processing and imports to finish before refreshing Step 1.")
            inbox = Path(self.store.config()["inbox"])
            sources = []
            for source in sorted(inbox.iterdir()):
                if source.name.startswith(".immiscan-pending-"):
                    raise ValueError("A scanner file is awaiting cleanup. Wait for the worker and check its message.")
                if source.is_symlink() or not source.is_file() or source.suffix.lower() not in imaging.EXTENSIONS:
                    continue
                stat = source.stat()
                if not stat.st_size or time.time() - stat.st_mtime < 5:
                    raise ValueError(f"{source.name} may still be copying. Wait until it is finished and refresh again.")
                sources.append((source, source_fingerprint(source, stat), stat))

            with self.store.connect() as db:
                existing = {row["id"] for row in db.execute("SELECT id FROM scans")}
            added = 0
            for source, fingerprint, stat in sources:
                scan_id = self.ingest(source, fingerprint)
                added += scan_id not in existing
                scan = self.store.item("scans", scan_id)
                if scan["status"].startswith("ignored_"):
                    with self.store.connect() as db:
                        db.execute("UPDATE scans SET status=? WHERE id=?", (scan["status"].removeprefix("ignored_"), scan_id))
                self.clear_inbox_copy(source, scan_id, stat)
            self.message = f"Step 1 refreshed from the watched folder. Added {added} scan(s); existing scans and photos were kept."
            return {"message": self.message, "added": added, "ignored": 0}

    def detect(self, scan_id: str) -> dict:
        scan = self.store.item("scans", scan_id)
        if not scan["original"]:
            raise ValueError("This scan could not be copied. Upload a readable image instead.")
        image = imaging.load_image(Path(scan["original"]))
        return {"regions": imaging.detect(image, self.store.config()), "width": image.width, "height": image.height}

    def scan_whiteness(self, scan_id: str, regions: object) -> dict:
        regions = imaging.validate_regions(regions)
        with self.lock:
            scan = self.store.item("scans", scan_id)
            if not scan["original"]:
                raise ValueError("This scan has no readable original.")
            config = self.store.config()
            image = imaging.load_image(Path(scan["original"]))
            percentages = [
                float(imaging.white_pixel_percent(imaging.crop(image, region, region.get("margin", config["margin"]))))
                for region in regions
            ]
            return {"percentages": percentages, "threshold": config["blank_white_percent"],
                    "enabled": config["blank_filter_enabled"]}

    def photo_whiteness(self, photo_id: str) -> dict:
        with self.lock:
            photo = self.store.item("photos", photo_id)
            config = self.store.config()
            image = imaging.load_image(Path(photo["path"]))
            return {"percentage": float(imaging.white_pixel_percent(image)), "threshold": config["blank_white_percent"],
                    "enabled": config["blank_filter_enabled"]}

    def process(self, scan_id: str, regions=None):
        with self.lock:
            scan = self.store.item("scans", scan_id)
            if scan["status"] not in {"inbox", "error", "recrop"} or not scan["original"]:
                raise ValueError("This scan cannot be processed again. Its existing photos are in Cropped & rotated.")
            with self.store.connect() as db:
                db.execute("UPDATE scans SET status='processing', error='' WHERE id=?", (scan_id,))
            try:
                config = self.store.config()
                image = imaging.load_image(Path(scan["original"]))
                regions = imaging.validate_regions(regions) if regions is not None else imaging.detect(image, config)
                folder = Path(config["cropped"]) / scan_id
                folder.mkdir(parents=True, exist_ok=True)
                info = metadata({"date": config["default_date"], "tags": config["default_tags"],
                                 "description": config["default_description"]})
                photos = []
                skipped = 0
                for index, region in enumerate(regions, start=1):
                    cropped = imaging.crop(image, region, region.get("margin", config["margin"]))
                    if config["blank_filter_enabled"] and imaging.white_pixel_percent(cropped) >= config["blank_white_percent"]:
                        skipped += 1
                        continue
                    photo_id = uuid.uuid4().hex
                    name = f"{Path(scan['name']).stem}_{index:02}.jpg"
                    path = folder / f"{photo_id}.jpg"
                    cropped.save(path, "JPEG", quality=95, subsampling=0)
                    photos.append((photo_id, scan_id, name, str(path), json.dumps(info)))
                if not photos:
                    raise ValueError(f"All {skipped} crop(s) were filtered as blank. Adjust the filter or crop regions and retry.")
                with self.store.connect() as db:
                    db.executemany("INSERT INTO photos(id,scan_id,name,path,metadata,status) VALUES (?,?,?,?,?,'review')", photos)
                    db.execute("UPDATE scans SET status='processed' WHERE id=?", (scan_id,))
                self.message = f"Created {len(photos)} photo(s) from {scan['name']}."
                if skipped:
                    self.message += f" Skipped {skipped} near-white crop(s)."
            except HANDLED as error:
                self.error("scans", scan_id, error)
                raise

    def update_photo(self, photo_id: str, data: dict):
        with self.lock:
            photo = self.store.item("photos", photo_id)
            if photo["status"] not in {"review", "error"} or photo["asset_id"]:
                raise ValueError("This photo is already uploaded. Retry failed tags or edit it in Immich.")
            if "description" not in data:
                data = {**data, "description": json.loads(photo["metadata"]).get("description", "")}
            info = metadata(data)
            with self.store.connect() as db:
                db.execute("UPDATE photos SET metadata=?, status='review', error='' WHERE id=?", (json.dumps(info), photo_id))

    def update_batch_description(self, description: object) -> dict:
        description = metadata({"description": description})["description"]
        with self.lock:
            if self.store.config()["mode"] == "automatic":
                raise ValueError("Switch to manual or semi automatic mode before changing the queue.")
            if not self.tasks.empty():
                raise ValueError("Wait for queued processing and imports to finish before changing the queue.")
            with self.store.connect() as db:
                rows = db.execute("""
                    SELECT id, metadata, status, asset_id FROM photos
                    WHERE status NOT IN ('imported', 'returned', 'discarded', 'expired')
                """).fetchall()
                updates = []
                protected = 0
                for row in rows:
                    if row["status"] not in {"review", "error"} or row["asset_id"]:
                        protected += 1
                        continue
                    info = json.loads(row["metadata"])
                    info["description"] = description
                    updates.append((json.dumps(info), row["id"]))
                if not updates:
                    raise ValueError("There are no editable photos in the queue.")
                db.executemany("UPDATE photos SET metadata=? WHERE id=?", updates)
            self.message = f"Updated the description for {len(updates)} photo(s)."
            if protected:
                self.message += f" Kept {protected} importing or partially uploaded photo(s) unchanged."
            return {"message": self.message, "updated": len(updates), "protected": protected}

    def rotate_photo(self, photo_id: str, degrees: float = 90):
        if (isinstance(degrees, bool) or not isinstance(degrees, (int, float))
                or not math.isfinite(degrees) or not -180 <= degrees <= 180):
            raise ValueError("Rotation must be between -180 and 180 degrees.")
        with self.lock:
            photo = self.store.item("photos", photo_id)
            if photo["status"] not in {"review", "error"} or photo["asset_id"]:
                raise ValueError("This photo is already uploaded. Rotate it in Immich.")
            if degrees == 0:
                return
            path = Path(photo["path"])
            temp = path.with_suffix(".tmp.jpg")
            image = imaging.load_image(path)
            rotated = image.rotate(-degrees, expand=True) if degrees % 90 == 0 else imaging.rotate_fine(image, degrees)
            rotated.save(temp, "JPEG", quality=95, subsampling=0)
            os.replace(temp, path)

    def crop_photo(self, photo_id: str, region: object):
        region = imaging.validate_regions([region])[0]
        if "margin" in region:
            raise ValueError("Draw the crop boundaries directly on the current photo.")
        if (region["angle"] != 0 or region["x"] - region["w"] / 2 < -1e-9
                or region["x"] + region["w"] / 2 > 1 + 1e-9
                or region["y"] - region["h"] / 2 < -1e-9
                or region["y"] + region["h"] / 2 > 1 + 1e-9):
            raise ValueError("The crop must fit inside the current photo.")
        with self.lock:
            photo = self.store.item("photos", photo_id)
            if photo["status"] not in {"review", "error"} or photo["asset_id"]:
                raise ValueError("This photo is already uploaded. Crop it in Immich.")
            path = Path(photo["path"])
            temp = path.with_suffix(".tmp.jpg")
            try:
                cropped = imaging.crop(imaging.load_image(path), region, 0)
                cropped.save(temp, "JPEG", quality=95, subsampling=0)
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)

    def reset_photos(self) -> dict:
        with self.lock:
            if not self.tasks.empty():
                raise ValueError("Wait for queued processing and imports to finish before resetting.")
            with self.store.connect() as db:
                rows = db.execute("""
                    SELECT photos.id, photos.name, photos.scan_id, scans.original
                    FROM photos JOIN scans ON scans.id = photos.scan_id
                    WHERE photos.status IN ('review', 'error')
                      AND (photos.asset_id IS NULL OR photos.asset_id = '')
                """).fetchall()
                protected = db.execute("""
                    SELECT COUNT(*) FROM photos
                    WHERE status NOT IN ('imported', 'returned', 'discarded', 'expired')
                      AND (status NOT IN ('review', 'error') OR (asset_id IS NOT NULL AND asset_id != ''))
                """).fetchone()[0]
                eligible, missing = [], []
                for row in rows:
                    if row["original"] and Path(row["original"]).is_file():
                        eligible.append(row)
                    else:
                        missing.append(row["name"])
                db.executemany("UPDATE photos SET status='returned', error='' WHERE id=?",
                               [(row["id"],) for row in eligible])
                db.executemany("UPDATE scans SET status='recrop', error='' WHERE id=?",
                               [(scan_id,) for scan_id in {row["scan_id"] for row in eligible}])
            count = len(eligible)
            self.message = f"Returned {count} photo(s) to Step 1 for re-cropping."
            if missing:
                self.message += f" Skipped {len(missing)} without an available original: {', '.join(missing)}."
            if protected:
                self.message += f" Kept {protected} importing or partially uploaded photo(s)."
            return {"message": self.message, "returned": count, "missing": missing, "protected": protected}

    def return_photo(self, photo_id: str) -> str:
        with self.lock:
            photo = self.store.item("photos", photo_id)
            if photo["status"] not in {"review", "error"} or photo["asset_id"]:
                raise ValueError("An uploaded or importing photo cannot be returned. Check it in Immich.")
            scan = self.store.item("scans", photo["scan_id"])
            if not scan["original"] or not Path(scan["original"]).is_file():
                raise ValueError("The original scan is unavailable; the cropped photo has not been removed.")
            with self.store.connect() as db:
                db.execute("UPDATE photos SET status='returned', error='' WHERE id=?", (photo_id,))
                db.execute("UPDATE scans SET status='recrop', error='' WHERE id=?", (photo["scan_id"],))
            self.message = f"Returned {photo['name']} to Step 1 for re-cropping."
            return photo["scan_id"]

    def remove_photo(self, photo_id: str):
        with self.lock:
            if not self.tasks.empty():
                raise ValueError("Wait for queued processing and imports to finish before removing a photo.")
            photo = self.store.item("photos", photo_id)
            if photo["status"] not in {"review", "error"} or photo["asset_id"]:
                raise ValueError("An uploaded or importing photo cannot be removed here. Check it in Immich.")
            path = Path(photo["path"])
            with self.store.connect() as db:
                db.execute("UPDATE photos SET status='discarded', error='' WHERE id=?", (photo_id,))
            try:
                path.with_suffix(".upload.jpg").unlink(missing_ok=True)
                path.unlink()
            except OSError:
                with self.store.connect() as db:
                    db.execute("UPDATE photos SET status=?, error=? WHERE id=?", (photo["status"], photo["error"], photo_id))
                raise
            self.message = f"Removed {photo['name']}. The original scan was kept."

    def import_photo(self, photo_id: str):
        with self.lock:
            photo = self.store.item("photos", photo_id)
            if photo["status"] == "imported":
                return
            if photo["status"] == "returned":
                raise ValueError("This photo was returned for re-cropping and cannot be imported.")
            if photo["status"] not in {"review", "error"}:
                raise ValueError("This photo is not available for import.")
            with self.store.connect() as db:
                db.execute("UPDATE photos SET status='importing', error='' WHERE id=?", (photo_id,))
            client = None
            try:
                client = Immich(self.store.config())
                info = json.loads(photo["metadata"])
                asset_id = photo["asset_id"]
                if not asset_id:
                    source = Path(photo["path"])
                    target = source.with_suffix(".upload.jpg")
                    prepare_upload(source, target, info)
                    asset_id = client.upload(target, photo_id, info["date"], photo["name"])
                    with self.store.connect() as db:
                        db.execute("UPDATE photos SET asset_id=? WHERE id=?", (asset_id, photo_id))
                tags = ["scanned", "new", *info["tags"]]
                if info["approximate"]:
                    tags.append("date-approximate")
                client.tag(asset_id, list(dict.fromkeys(tags)))
                with self.store.connect() as db:
                    db.execute("UPDATE photos SET status='imported', imported_at=CURRENT_TIMESTAMP, error='' WHERE id=?", (photo_id,))
                Path(photo["path"]).with_suffix(".upload.jpg").unlink(missing_ok=True)
                self.message = f"Imported {photo['name']}."
            except HANDLED as error:
                self.error("photos", photo_id, error)
                raise
            finally:
                if client:
                    client.close()

    def cleanup_data(self):
        config = self.store.config()
        mode, days = config["retention_mode"], config["retention_days"]
        if mode == "off" or not self.tasks.empty():
            return
        with self.store.connect() as db:
            scans = [dict(row) for row in db.execute(
                "SELECT *, julianday('now') - julianday(created) >= ? AS old FROM scans", (days,))]
            photos = [dict(row) for row in db.execute("""
                SELECT *, julianday('now') - julianday(
                    CASE WHEN status='imported' THEN imported_at ELSE created END
                ) >= ? AS old FROM photos
            """, (days,))]
        by_scan = {}
        for photo in photos:
            by_scan.setdefault(photo["scan_id"], []).append(photo)

        def remove_file(value):
            if not value:
                return
            path = Path(value)
            if not path.resolve().is_relative_to(self.store.root) or path.resolve() == self.store.root:
                raise ValueError(f"Refusing to clean a file outside the data folder: {path}")
            path.unlink(missing_ok=True)

        removed = 0
        if mode in {"imported_all", "all"}:
            for photo in photos:
                if not photo["path"] or not photo["old"] or (mode != "all" and photo["status"] != "imported"):
                    continue
                path = Path(photo["path"])
                remove_file(str(path.with_suffix(".upload.jpg")))
                remove_file(str(path))
                status = photo["status"] if photo["status"] in {"imported", "returned", "discarded"} else "expired"
                with self.store.connect() as db:
                    db.execute("UPDATE photos SET path='', status=? WHERE id=?", (status, photo["id"]))
                removed += 1
        for scan in scans:
            if not scan["original"] or not scan["old"]:
                continue
            relevant = [photo for photo in by_scan.get(scan["id"], []) if photo["status"] not in {"returned", "discarded"}]
            if mode != "all":
                eligible = (scan["status"] == "processed" and bool(relevant)
                            and all(photo["status"] == "imported" and photo["old"] for photo in relevant))
            else:
                eligible = all(photo["old"] for photo in relevant)
            if not eligible:
                continue
            remove_file(scan["original"])
            status = scan["status"] if scan["status"] == "processed" else "expired"
            with self.store.connect() as db:
                db.execute("UPDATE scans SET original='', status=? WHERE id=?", (status, scan["id"]))
            removed += 1
        if removed:
            self.message = f"Data cleanup removed {removed} expired file(s)."
            log.info("%s", self.message)

    def tick(self):
        with self.lock:
            self.watch()
            now = time.monotonic()
            if now - self.last_cleanup >= 3600 and self.tasks.empty():
                self.cleanup_data()
                self.last_cleanup = now
            try:
                task, item_id, options = self.tasks.get_nowait()
            except queue.Empty:
                config = self.store.config()
                task = None
                if config["mode"] != "manual":
                    with self.store.connect() as db:
                        statuses = ("inbox", "recrop") if config["mode"] == "semi" else ("inbox",)
                        placeholders = ",".join("?" for _ in statuses)
                        scan = db.execute(f"SELECT id FROM scans WHERE status IN ({placeholders}) ORDER BY created, rowid LIMIT 1",
                                          statuses).fetchone()
                        photo = db.execute("SELECT id FROM photos WHERE status='review' ORDER BY created, rowid LIMIT 1").fetchone()
                    if scan:
                        task, item_id, options = "process", scan[0], None
                    elif config["mode"] == "automatic" and photo:
                        task, item_id, options = "import", photo[0], None
                if not task:
                    return
            self.active = f"{task}: {item_id}"
            try:
                if task == "process":
                    self.process(item_id, options)
                elif task == "import":
                    self.import_photo(item_id)
            finally:
                self.active = ""

    def run(self):
        while not self.stop_event.is_set():
            try:
                self.tick()
            except HANDLED as error:
                self.message = str(error)[:1000]
                log.error("Worker: %s", self.message)
            except Exception:
                # Unexpected worker failures are visible and halt automation.
                log.exception("Worker stopped unexpectedly")
                self.message = "Worker stopped unexpectedly. Restart ImmiScan and check container logs."
                return
            self.stop_event.wait(2)
