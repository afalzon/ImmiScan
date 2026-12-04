import io
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from immiscan import __version__
from immiscan import imaging
from immiscan.__main__ import main
from immiscan.configuration import apply_environment
from immiscan.engine import Engine
from immiscan.immich import ImportFailure, prepare_upload
from immiscan.store import Store, metadata
from immiscan.profiles import Profiles
from immiscan.web import create_app


def scan_image(backing="#ff00ff"):
    image = Image.new("RGB", (1200, 900), backing)
    draw = ImageDraw.Draw(image)
    draw.rectangle((100, 100, 450, 450), fill="#163d79")
    draw.rectangle((650, 400, 1100, 800), fill="#2b6f41")
    draw.rectangle((125, 125, 175, 175), fill="red")
    return image


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.inbox = self.root / "input"
        self.inbox.mkdir()
        self.store = Store(self.root / "data", self.inbox)
        self.engine = Engine(self.store)

    def tearDown(self):
        self.temp.cleanup()

    def source(self):
        path = self.inbox / "test.png"
        scan_image().save(path)
        os.utime(path, (time.time() - 10, time.time() - 10))
        return path


class ConfigurationTests(Fixture):
    def test_every_setting_and_explicit_startup_precedence(self):
        profiles = Profiles(self.store.root, self.inbox)
        defaults = self.store.defaults()
        environment = {f"IMMISCAN_{key.upper()}": str(value).lower() if isinstance(value, bool) else str(value)
                       for key, value in defaults.items()}
        environment.update(IMMISCAN_MODE="semi", IMMISCAN_BLANK_WHITE_PERCENT="99.5",
                           IMMISCAN_DEFAULT_DESCRIPTION="Scanned family photos")
        apply_environment(profiles, environment)
        self.assertEqual(self.store.config()["mode"], "semi")
        self.assertEqual(self.store.config()["blank_white_percent"], 99.5)
        self.store.save_config({"mode": "manual", "default_tags": "from UI"})
        apply_environment(profiles, {"IMMISCAN_MODE": "semi"})
        self.assertEqual(self.store.config()["mode"], "semi")
        self.assertEqual(self.store.config()["default_tags"], "from UI")
        apply_environment(profiles, {})
        self.assertEqual(self.store.config()["default_description"], "Scanned family photos")
        apply_environment(profiles, {"IMMISCAN_API_KEY": "configured-key"})
        apply_environment(profiles, {"IMMISCAN_API_KEY": ""})
        self.assertEqual(self.store.config()["api_key"], "")

    def test_invalid_settings_fail_before_workers_start(self):
        profiles = Profiles(self.store.root, self.inbox)
        for environment in ({"IMMISCAN_MODE": "auto"}, {"IMMISCAN_WATCH_ENABLED": ""},
                            {"IMMISCAN_MARGIN": "nan"}, {"IMMISCAN_RETENTION_DAYS": "1.5"},
                            {"IMMISCAN_RETENTION_DAYS": "0"}, {"IMMISCAN_PROFILES": "{"},
                            {"IMMISCAN_PROFILES": "{}"}, {"IMMISCAN_MDOE": "semi"},
                            {"IMMISCAN_SECURE_COOKIE": "true"},
                            {"IMMISCAN_MODE": "automatic"},
                            {"IMMISCAN_ORIGINALS": str(self.store.root / "profiles" / "shared")}):
            with self.subTest(environment=environment), self.assertRaises(ValueError):
                apply_environment(profiles, environment)
            self.assertFalse(profiles.running)
            self.assertEqual(self.store.config()["mode"], "manual")
        environment = {"DATA_DIR": str(self.store.root), "INPUT_ROOT": str(self.inbox),
                       "IMMISCAN_PASSWORD": "test-password", "IMMISCAN_MODE": "automatic"}
        with patch.dict(os.environ, environment, clear=True), patch("os.umask"), \
                patch.object(Profiles, "start") as start, patch("immiscan.__main__.serve") as serve:
            with self.assertRaises(ValueError):
                main()
            start.assert_not_called()
            serve.assert_not_called()

    def test_profile_provisioning_isolated_idempotent_and_keeps_password_changes(self):
        family, alice = self.inbox / "family", self.inbox / "alice"
        family.mkdir()
        alice.mkdir()
        entries = [{"name": "Family", "kind": "open", "input_root": str(family),
                    "settings": {"mode": "semi", "default_tags": "family", "cropped": "processed"}},
                   {"name": "Alice", "kind": "user", "username": "alice", "password": "temporary-password",
                    "input_root": str(alice), "settings": {"server_url": "https://immich.example",
                    "api_key": "alice-key", "mode": "automatic"}}]
        environment = {"IMMISCAN_DEFAULT_TAGS": "admin", "IMMISCAN_API_KEY": "admin-key",
                       "IMMISCAN_PROFILES": json.dumps(entries)}
        with patch.dict(os.environ, environment, clear=True):
            app = create_app(self.store.root, self.inbox, "test-password")
        profiles = app.extensions["profiles"]
        by_name = {profile["name"]: profile for profile in profiles.list()}
        family_store = profiles.engines[by_name["Family"]["id"]].store
        alice_id = by_name["Alice"]["id"]
        self.assertEqual(family_store.config()["api_key"], "")
        self.assertEqual(family_store.config()["cropped"], str(family_store.root / "processed"))
        self.assertEqual(profiles.engines[alice_id].store.config()["api_key"], "alice-key")
        profiles.change_password(alice_id, "temporary-password", "new-password-123")
        family_store.save_config({"mode": "manual", "default_description": "from UI"})
        restarted = Profiles(self.store.root, self.inbox)
        apply_environment(restarted, environment)
        self.assertEqual(restarted.list(), profiles.list())
        self.assertEqual(restarted.engines[by_name["Family"]["id"]].store.config()["mode"], "semi")
        self.assertEqual(restarted.engines[by_name["Family"]["id"]].store.config()["default_description"], "from UI")
        self.assertEqual(restarted.item(alice_id)["must_change"], 0)
        restarted.change_password(alice_id, "new-password-123", "another-password-123")
        del entries[1]["password"]
        apply_environment(restarted, {**environment, "IMMISCAN_PROFILES": json.dumps(entries)})
        with self.assertRaises(ValueError):
            restarted.change_password(alice_id, "temporary-password", "another-password-123")

    def test_profile_conflicts_and_unsafe_settings_rejected(self):
        folder = self.inbox / "family"
        folder.mkdir()
        profiles = Profiles(self.store.root, self.inbox)
        entry = {"name": "Family", "kind": "open", "input_root": str(folder)}
        apply_environment(profiles, {"IMMISCAN_PROFILES": json.dumps([entry])})
        for entries in ([entry, {**entry, "name": "family"}],
                        [{**entry, "kind": "user", "username": "alice"}],
                        [{**entry, "input_root": str(self.inbox)}],
                        [{**entry, "settings": {"cropped": "../outside"}}],
                        [{**entry, "settings": {"mode": []}}],
                        [{**entry, "settings": {"unknown": True}}],
                        [{**entry, "username": "unexpected"}],
                        [{**entry, "settings": {"inbox": str(self.inbox)}}]):
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                apply_environment(profiles, {"IMMISCAN_PROFILES": json.dumps(entries)})
        with self.assertRaises(ValueError):
            apply_environment(profiles, {"IMMISCAN_INBOX": str(folder)})
        self.assertEqual(len(profiles.list()), 1)


class ImageTests(Fixture):
    def test_white_percentage_counts_all_channels_and_exact_pixels(self):
        image = Image.new("RGB", (10, 10), (245, 245, 245))
        image.putpixel((0, 0), (244, 255, 255))
        image.putpixel((1, 0), (255, 244, 255))
        self.assertEqual(imaging.white_pixel_percent(image), 98)
        image.putpixel((2, 0), (255, 255, 244))
        self.assertEqual(imaging.white_pixel_percent(image), 97)

    def test_detects_two_photos_and_margin_is_per_photo(self):
        image = scan_image()
        regions = imaging.detect(image, self.store.config())
        self.assertEqual(len(regions), 2)
        first = imaging.crop(image, regions[0], 0)
        self.assertAlmostEqual(first.width, 350, delta=5)
        self.assertAlmostEqual(first.height, 350, delta=5)
        inset = imaging.crop(image, regions[0], -0.1)
        self.assertAlmostEqual(inset.width / first.width, .8, delta=.01)

    def test_edge_detection_without_backing_and_no_silent_fallback(self):
        config = self.store.config()
        config["backing_enabled"] = False
        self.assertEqual(len(imaging.detect(scan_image("white"), config)), 2)
        with self.assertRaisesRegex(ValueError, "No separate photo"):
            imaging.detect(Image.new("RGB", (500, 500), "white"), config)

    def test_crop_preserves_orientation_and_deskews(self):
        canvas = Image.new("RGB", (800, 600), "#ff00ff")
        rectangle = Image.new("RGB", (300, 180), "blue")
        ImageDraw.Draw(rectangle).rectangle((0, 0, 70, 50), fill="red")
        tilted = rectangle.rotate(-8, expand=True, fillcolor="#ff00ff")
        canvas.paste(tilted, (150, 150))
        regions = imaging.detect(canvas, self.store.config())
        result = imaging.crop(canvas, regions[0], -0.01)
        self.assertGreater(result.width, result.height)
        r, g, b = result.getpixel((20, 20))
        self.assertGreater(r, 200)
        self.assertLess(b, 50)

    def test_rejects_nonfinite_crop_coordinates(self):
        for value in (float("nan"), float("inf"), True, -5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                imaging.validate_regions([{"x": value, "y": .5, "w": .5, "h": .5, "angle": 0}])


class ModeTests(Fixture):
    def test_imported_cleanup_waits_for_each_photo_and_preserves_history(self):
        scan_id = self.engine.ingest(self.source())
        self.engine.process(scan_id)
        first, second = self.store.rows("photos")
        original = Path(self.store.item("scans", scan_id)["original"])
        first_path = Path(self.store.item("photos", first["id"])["path"])
        second_path = Path(self.store.item("photos", second["id"])["path"])
        with self.store.connect() as db:
            db.execute("UPDATE scans SET created=datetime('now','-30 days') WHERE id=?", (scan_id,))
            db.execute("UPDATE photos SET status='imported', imported_at=datetime('now','-16 days') WHERE id=?", (first["id"],))
            db.execute("UPDATE photos SET created=datetime('now','-30 days') WHERE id=?", (second["id"],))
        self.engine.cleanup_data()
        self.assertFalse(first_path.exists())
        self.assertTrue(second_path.exists())
        self.assertTrue(original.exists())
        self.assertFalse(next(p for p in self.store.rows("photos") if p["id"] == first["id"])["file_available"])
        with self.store.connect() as db:
            db.execute("UPDATE photos SET status='imported', imported_at=datetime('now','-14 days') WHERE id=?", (second["id"],))
        self.engine.cleanup_data()
        self.assertTrue(original.exists())
        self.assertTrue(second_path.exists())
        with self.store.connect() as db:
            db.execute("UPDATE photos SET imported_at=datetime('now','-16 days') WHERE id=?", (second["id"],))
        self.engine.cleanup_data()
        self.assertFalse(original.exists())
        self.assertFalse(second_path.exists())
        self.assertEqual([p["status"] for p in self.store.rows("photos")], ["imported", "imported"])

    def test_cleanup_modes_and_unimported_age(self):
        scan_id = self.engine.ingest(self.source())
        self.engine.process(scan_id)
        photo = self.store.rows("photos")[0]
        original = Path(self.store.item("scans", scan_id)["original"])
        crop = Path(self.store.item("photos", photo["id"])["path"])
        with self.store.connect() as db:
            db.execute("UPDATE scans SET created=datetime('now','-16 days')")
            db.execute("UPDATE photos SET created=datetime('now','-16 days'), status='imported', imported_at=datetime('now','-16 days')")
        self.store.save_config({"retention_mode": "off"})
        self.engine.cleanup_data()
        self.assertTrue(original.exists())
        self.store.save_config({"retention_mode": "imported_originals"})
        self.engine.cleanup_data()
        self.assertFalse(original.exists())
        self.assertTrue(crop.exists())

        other_id = self.engine.ingest(self.source())
        other = Path(self.store.item("scans", other_id)["original"])
        with self.store.connect() as db:
            db.execute("UPDATE scans SET created=datetime('now','-16 days') WHERE id=?", (other_id,))
        self.store.save_config({"retention_mode": "all"})
        self.engine.tasks.put(("process", other_id, None))
        self.engine.cleanup_data()
        self.assertTrue(other.exists())
        self.engine.tasks.get_nowait()
        self.engine.cleanup_data()
        self.assertFalse(other.exists())
        self.assertEqual(self.store.item("scans", other_id)["status"], "expired")
        self.assertFalse(crop.exists())

    def test_all_cleanup_expires_only_old_unimported_work(self):
        scan_id = self.engine.ingest(self.source())
        self.engine.process(scan_id)
        first, second = self.store.rows("photos")
        original = Path(self.store.item("scans", scan_id)["original"])
        first_path = Path(self.store.item("photos", first["id"])["path"])
        second_path = Path(self.store.item("photos", second["id"])["path"])
        with self.store.connect() as db:
            db.execute("UPDATE scans SET created=datetime('now','-16 days') WHERE id=?", (scan_id,))
            db.execute("UPDATE photos SET created=datetime('now','-16 days') WHERE id=?", (first["id"],))
            db.execute("UPDATE photos SET created=datetime('now','-14 days') WHERE id=?", (second["id"],))
        self.store.save_config({"retention_mode": "all"})
        self.engine.cleanup_data()
        self.assertFalse(first_path.exists())
        self.assertTrue(second_path.exists())
        self.assertTrue(original.exists())
        self.assertEqual(self.store.item("photos", first["id"])["status"], "expired")
        with self.store.connect() as db:
            db.execute("UPDATE photos SET created=datetime('now','-16 days') WHERE id=?", (second["id"],))
        self.engine.cleanup_data()
        self.assertFalse(second_path.exists())
        self.assertFalse(original.exists())

    def test_existing_imports_start_retention_on_upgrade(self):
        scan_id = self.engine.ingest(self.source())
        self.engine.process(scan_id)
        photo = self.store.rows("photos")[0]
        with self.store.connect() as db:
            db.execute("UPDATE photos SET status='imported' WHERE id=?", (photo["id"],))
            db.execute("ALTER TABLE photos DROP COLUMN imported_at")
        upgraded = Store(self.store.root, self.inbox)
        self.assertIsNotNone(upgraded.item("photos", photo["id"])["imported_at"])
        Engine(upgraded).cleanup_data()
        self.assertTrue(Path(upgraded.item("photos", photo["id"])["path"]).is_file())

    def test_cleanup_settings_validation(self):
        for data in ({"retention_mode": "unknown"}, {"retention_days": 0},
                     {"retention_days": 1.5}, {"retention_days": True}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.store.save_config(data)

    def test_blank_filter_legacy_settings_and_validation(self):
        config = self.store.config()
        del config["blank_filter_enabled"]
        del config["blank_white_percent"]
        with self.store.connect() as db:
            db.execute("UPDATE config SET value=? WHERE id=1", (json.dumps(config),))
        self.assertFalse(self.store.config()["blank_filter_enabled"])
        self.assertEqual(self.store.config()["blank_white_percent"], 98)
        for value in (0, 101, True, float("nan")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.store.save_config({"blank_white_percent": value})
        with self.assertRaises(ValueError):
            self.store.save_config({"blank_filter_enabled": "true"})

    def test_blank_filter_applies_to_manual_and_detected_crops(self):
        path = self.inbox / "mixed.png"
        image = Image.new("RGB", (400, 200), "white")
        ImageDraw.Draw(image).rectangle((200, 0, 399, 199), fill="blue")
        image.save(path)
        regions = [{"x": .25, "y": .5, "w": .4, "h": .8, "angle": 0, "margin": 0},
                   {"x": .75, "y": .5, "w": .4, "h": .8, "angle": 0, "margin": 0}]
        scan_id = self.engine.ingest(path)
        self.engine.process(scan_id, regions)
        self.assertEqual(len(self.store.rows("photos")), 2)

        self.store.save_config({"blank_filter_enabled": True, "blank_white_percent": 98})
        for detected in (False, True):
            with self.subTest(detected=detected):
                scan_id = self.engine.ingest(path)
                with patch("immiscan.imaging.detect", return_value=regions):
                    self.engine.process(scan_id, None if detected else regions)
                photos = [p for p in self.store.rows("photos") if p["scan_id"] == scan_id]
                self.assertEqual(len(photos), 1)
                self.assertEqual(photos[0]["name"], "mixed_02.jpg")
                self.assertIn("Skipped 1", self.engine.message)
                self.assertEqual(self.store.item("scans", scan_id)["status"], "processed")

    def test_blank_filter_threshold_and_all_blank_error(self):
        path = self.inbox / "blank.png"
        Image.new("RGB", (100, 100), "white").save(path)
        self.store.save_config({"blank_filter_enabled": True, "blank_white_percent": 98})
        region = {"x": .5, "y": .5, "w": 1, "h": 1, "angle": 0}
        threshold = Image.new("RGB", (10, 10), "white")
        threshold.putpixel((0, 0), (0, 0, 0))
        threshold.putpixel((1, 0), (0, 0, 0))
        scan_id = self.engine.ingest(path)
        with patch("immiscan.imaging.crop", return_value=threshold):
            with self.assertRaisesRegex(ValueError, "All 1 crop"):
                self.engine.process(scan_id, [region])
        self.assertEqual(self.store.item("scans", scan_id)["status"], "error")
        self.assertIn("filtered as blank", self.store.item("scans", scan_id)["error"])
        self.assertTrue(Path(self.store.item("scans", scan_id)["original"]).is_file())
        self.assertEqual(self.store.rows("photos"), [])
        threshold.putpixel((2, 0), (0, 0, 0))
        with patch("immiscan.imaging.crop", return_value=threshold):
            self.engine.process(scan_id, [region])
        self.assertEqual(len(self.store.rows("photos")), 1)

    def test_returned_photo_reprocesses_whole_scan_in_semi_mode(self):
        scan_id = self.engine.ingest(self.source())
        self.engine.process(scan_id)
        first, second = self.store.rows("photos")
        self.engine.update_photo(first["id"], {"date": "1975", "tags": "family"})
        first_path = Path(self.store.item("photos", first["id"])["path"])
        original_path = Path(self.store.item("scans", scan_id)["original"])
        first_bytes, original_bytes = first_path.read_bytes(), original_path.read_bytes()

        self.assertEqual(self.engine.return_photo(first["id"]), scan_id)
        self.assertEqual(self.store.item("scans", scan_id)["status"], "recrop")
        self.assertEqual(self.store.item("photos", first["id"])["status"], "returned")
        self.assertEqual(self.store.item("photos", second["id"])["status"], "review")
        self.assertEqual(first_path.read_bytes(), first_bytes)
        self.assertEqual(original_path.read_bytes(), original_bytes)
        self.assertEqual(json.loads(self.store.item("photos", first["id"])["metadata"])["date"], "1975")

        self.store.save_config({"mode": "semi", "watch_enabled": False})
        restarted = Engine(Store(self.store.root, self.inbox))
        restarted.tick()
        self.assertEqual(self.store.item("scans", scan_id)["status"], "processed")
        with self.assertRaisesRegex(ValueError, "returned"):
            restarted.import_photo(first["id"])
        photos = self.store.rows("photos")
        self.assertEqual([p["status"] for p in photos].count("review"), 3)
        self.assertEqual(self.store.item("photos", second["id"])["status"], "review")

    def test_manual_mode_waits_after_restart_and_allows_manual_crop(self):
        scan_id = self.engine.ingest(self.source())
        self.engine.process(scan_id)
        first, _ = self.store.rows("photos")
        self.engine.return_photo(first["id"])
        self.store.save_config({"mode": "manual", "watch_enabled": False})
        restarted = Engine(Store(self.store.root, self.inbox))
        restarted.tick()
        self.assertEqual(self.store.item("scans", scan_id)["status"], "recrop")
        region = {"x": .23, "y": .3, "w": .3, "h": .4, "angle": 0}
        restarted.tasks.put(("process", scan_id, [region]))
        restarted.tick()
        self.assertEqual(self.store.item("scans", scan_id)["status"], "processed")
        self.assertEqual([p["status"] for p in self.store.rows("photos")].count("review"), 2)

    def test_switch_to_semi_processes_new_and_returned_scans(self):
        first_id = self.engine.ingest(self.source())
        self.engine.process(first_id)
        self.engine.return_photo(self.store.rows("photos")[0]["id"])
        second_id = self.engine.ingest(self.source())
        self.store.save_config({"mode": "manual", "watch_enabled": False})
        self.engine.tick()
        self.assertEqual(self.store.item("scans", first_id)["status"], "recrop")
        self.assertEqual(self.store.item("scans", second_id)["status"], "inbox")
        self.store.save_config({"mode": "semi"})
        self.engine.tick()
        self.engine.tick()
        self.assertEqual(self.store.item("scans", first_id)["status"], "processed")
        self.assertEqual(self.store.item("scans", second_id)["status"], "processed")

    def test_return_rejects_uploaded_and_missing_original_without_changing_queue(self):
        scan_id = self.engine.ingest(self.source())
        self.engine.process(scan_id)
        first, second = self.store.rows("photos")
        with self.store.connect() as db:
            db.execute("UPDATE photos SET status='error', asset_id='uploaded' WHERE id=?", (first["id"],))
        with self.assertRaisesRegex(ValueError, "uploaded"):
            self.engine.return_photo(first["id"])
        Path(self.store.item("scans", scan_id)["original"]).unlink()
        with self.assertRaisesRegex(ValueError, "original scan is unavailable"):
            self.engine.return_photo(second["id"])
        self.assertEqual(self.store.item("scans", scan_id)["status"], "processed")
        self.assertEqual(self.store.item("photos", second["id"])["status"], "review")

    def test_returned_scan_waits_in_fully_automatic_mode(self):
        scan_id = self.engine.ingest(self.source())
        self.engine.process(scan_id)
        first, second = self.store.rows("photos")
        with self.store.connect() as db:
            db.execute("UPDATE photos SET status='imported', asset_id='uploaded' WHERE id=?", (second["id"],))
        self.engine.return_photo(first["id"])
        self.store.save_config({"mode": "automatic", "watch_enabled": False,
                                "server_url": "http://localhost:1", "api_key": "test-key"})
        self.engine.tick()
        self.assertEqual(self.store.item("scans", scan_id)["status"], "recrop")
        self.assertEqual(self.store.item("photos", second["id"])["status"], "imported")
        self.assertEqual(len(self.store.rows("photos")), 2)

    def test_manual_waits_and_watcher_does_not_duplicate_on_restart(self):
        source = self.source()
        original = source.read_bytes()
        self.engine.tick()
        self.engine.tick()
        scans = self.store.rows("scans")
        self.assertEqual(len(scans), 1)
        self.assertEqual(scans[0]["status"], "inbox")
        self.assertEqual(self.store.rows("photos"), [])
        self.assertFalse(source.exists())
        self.assertEqual(Path(self.store.item("scans", scans[0]["id"])["original"]).read_bytes(), original)
        restarted = Engine(Store(self.store.root, self.inbox))
        restarted.tick()
        restarted.tick()
        self.assertEqual(len(self.store.rows("scans")), 1)

    def test_scanner_can_reuse_filename_and_refresh_keeps_copied_scans(self):
        source = self.source()
        self.engine.tick()
        self.engine.tick()
        self.assertFalse(source.exists())
        self.source()
        self.engine.tick()
        self.engine.tick()
        self.assertFalse(source.exists())
        self.assertEqual(len(self.store.rows("scans")), 2)
        self.engine.refresh_scans()
        self.assertEqual([s["status"] for s in self.store.rows("scans")], ["inbox", "inbox"])

    def test_refresh_accepts_a_new_identical_scan_at_the_same_filename(self):
        source = self.source()
        self.engine.tick()
        self.engine.tick()
        self.assertFalse(source.exists())
        self.source()
        self.assertEqual(self.engine.refresh_scans()["added"], 1)
        self.assertEqual(len(self.store.rows("scans")), 2)
        self.assertFalse(source.exists())

    def test_failed_or_replaced_input_is_not_deleted(self):
        source = self.source()
        self.engine.tick()
        with patch("immiscan.engine.imaging.load_image", side_effect=ValueError("Invalid image")):
            self.engine.tick()
        self.assertTrue(source.exists())
        self.assertEqual(self.store.rows("scans")[0]["status"], "error")

    def test_cleanup_failure_retains_saved_original_and_retries(self):
        source = self.source()
        self.engine.tick()
        with patch("pathlib.Path.rename", side_effect=PermissionError("permission denied")):
            self.engine.tick()
        scans = self.store.rows("scans")
        self.assertEqual(len(scans), 1)
        self.assertTrue(source.exists())
        self.assertTrue(Path(self.store.item("scans", scans[0]["id"])["original"]).is_file())
        self.assertIn("permission denied", self.engine.message)
        self.engine.tick()
        self.assertFalse(source.exists())
        self.assertEqual(len(self.store.rows("scans")), 1)

    def test_replaced_scanner_file_is_preserved_and_pending_cleanup_survives_restart(self):
        source = self.source()
        scan_id = self.engine.ingest(source)
        expected = source.stat()
        source.unlink()
        Image.new("RGB", (20, 20), "blue").save(source)
        with self.assertRaisesRegex(ValueError, "kept it as"):
            self.engine.clear_inbox_copy(source, scan_id, expected)
        recovered = list(self.inbox.glob("recovered-*.png"))
        self.assertEqual(len(recovered), 1)
        with Image.open(recovered[0]) as image:
            self.assertEqual(image.size, (20, 20))

        source = self.source()
        scan_id = self.engine.ingest(source)
        pending = source.with_name(f".immiscan-pending-{scan_id}-{'a' * 32}.png")
        source.rename(pending)
        restarted = Engine(Store(self.store.root, self.inbox))
        restarted.tick()
        restarted.tick()
        self.assertFalse(pending.exists())
        self.assertTrue(Path(self.store.item("scans", scan_id)["original"]).is_file())

    def test_refresh_keeps_copied_and_returned_scans_without_losing_photos(self):
        source = self.source()
        returned_scan = self.engine.ingest(source)
        self.engine.process(returned_scan)
        first, second = self.store.rows("photos")
        self.engine.return_photo(first["id"])
        self.engine.return_photo(second["id"])
        self.engine.tick()
        self.engine.tick()
        duplicate = next(s for s in self.store.rows("scans") if s["id"] != returned_scan)
        original = Path(self.store.item("scans", returned_scan)["original"])
        other = self.engine.ingest(original, name="browser-only.png")
        original_bytes = original.read_bytes()

        result = self.engine.refresh_scans()
        self.assertEqual(result["added"], 0)
        self.assertEqual(result["ignored"], 0)
        self.assertEqual(self.store.item("scans", returned_scan)["status"], "recrop")
        self.assertEqual(self.store.item("scans", duplicate["id"])["status"], "inbox")
        self.assertEqual(self.store.item("scans", other)["status"], "inbox")
        self.assertEqual(original.read_bytes(), original_bytes)
        self.assertEqual([p["status"] for p in self.store.rows("photos")], ["returned", "returned"])
        self.engine.tick()
        self.engine.tick()
        self.assertEqual(len(self.store.rows("scans")), 3)

        self.engine.ignore_scan(returned_scan)
        self.assertEqual(self.store.item("scans", returned_scan)["status"], "ignored_recrop")
        self.engine.refresh_scans()
        self.assertEqual(self.store.item("scans", returned_scan)["status"], "ignored_recrop")

    def test_refresh_does_not_requeue_completed_scan_after_file_timestamp_changes(self):
        source = self.source()
        self.engine.tick()
        self.engine.tick()
        scan_id = self.store.rows("scans")[0]["id"]
        self.engine.process(scan_id)
        self.engine.refresh_scans()
        self.engine.tick()
        self.engine.tick()
        self.assertEqual(len(self.store.rows("scans")), 1)
        self.assertEqual(self.store.item("scans", scan_id)["status"], "processed")

    def test_refresh_rejects_queued_work_and_recent_files(self):
        source = self.source()
        scan_id = self.engine.ingest(source)
        self.engine.tasks.put(("process", scan_id, None))
        with self.assertRaisesRegex(ValueError, "queued"):
            self.engine.refresh_scans()
        self.engine.tasks.get_nowait()
        os.utime(source, None)
        with self.assertRaisesRegex(ValueError, "still be copying"):
            self.engine.refresh_scans()
        self.assertEqual(self.store.item("scans", scan_id)["status"], "inbox")

    def test_per_photo_margins_and_default(self):
        self.store.save_config({"margin": -.05})
        scan_id = self.engine.ingest(self.source())
        region = {"x": .5, "y": .5, "w": .25, "h": .25, "angle": 0}
        self.engine.process(scan_id, [dict(region, margin=-.1), dict(region, margin=.1), region])
        sizes = [imaging.load_image(Path(self.store.item("photos", p["id"])["path"])).size
                 for p in self.store.rows("photos")]
        for actual, expected in zip(sizes, ((240, 180), (360, 270), (270, 202))):
            self.assertAlmostEqual(actual[0], expected[0], delta=1)
            self.assertAlmostEqual(actual[1], expected[1], delta=1)
        for invalid in (-.31, .21, True, float("nan")):
            with self.subTest(margin=invalid), self.assertRaises(ValueError):
                imaging.validate_regions([dict(region, margin=invalid)])

    def test_semi_crops_but_does_not_upload(self):
        self.store.save_config({"mode": "semi"})
        self.source()
        self.engine.tick()
        self.engine.tick()
        self.engine.tick()
        self.assertEqual(len(self.store.rows("photos")), 2)
        self.assertEqual({p["status"] for p in self.store.rows("photos")}, {"review"})

    def test_failed_detection_waits_for_manual_regions(self):
        path = self.inbox / "blank.png"
        Image.new("RGB", (500, 500), "#ff00ff").save(path)
        scan_id = self.engine.ingest(path)
        with self.assertRaises(ValueError):
            self.engine.process(scan_id)
        self.assertEqual(self.store.item("scans", scan_id)["status"], "error")
        self.engine.process(scan_id, [{"x": .5, "y": .5, "w": 1, "h": 1, "angle": 0}])
        self.assertEqual(len(self.store.rows("photos")), 1)

    def test_partial_date_validation(self):
        self.assertTrue(metadata({"date": "1975"})["approximate"])
        self.assertFalse(metadata({"date": "1975-06-05"})["approximate"])
        for date in ("1975-02-29", "1975-13", "0000", "yesterday"):
            with self.subTest(date=date), self.assertRaises(ValueError):
                metadata({"date": date})

    def test_description_defaults_and_legacy_photo_metadata(self):
        config = self.store.config()
        del config["default_description"]
        with self.store.connect() as db:
            db.execute("UPDATE config SET value=? WHERE id=1", (json.dumps(config),))
        self.assertEqual(self.store.config()["default_description"], "")
        self.store.save_config({"default_description": " Family picnic "})
        scan_id = self.engine.ingest(self.source())
        self.engine.process(scan_id)
        first, second = self.store.rows("photos")
        self.assertEqual(first["metadata"]["description"], "Family picnic")
        self.engine.update_photo(first["id"], {"date": "1975", "tags": "family", "description": "Garden"})
        self.engine.update_photo(first["id"], {"date": "1976", "tags": "family"})
        self.assertEqual(json.loads(self.store.item("photos", first["id"])["metadata"])["description"], "Garden")
        old = json.loads(self.store.item("photos", second["id"])["metadata"])
        del old["description"]
        with self.store.connect() as db:
            db.execute("UPDATE photos SET metadata=? WHERE id=?", (json.dumps(old), second["id"]))
        self.assertEqual(self.store.rows("photos")[1]["metadata"]["description"], "")
        for invalid in (None, 42, "a" * 2001, "line\nbreak", "bad\x00text"):
            with self.subTest(description=invalid), self.assertRaises(ValueError):
                metadata({"description": invalid})


class FakeImmich(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, code, body):
        content = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        self.respond(200, {"version": self.server.version})

    def do_POST(self):
        self.server.uploads += 1
        self.server.upload_body = self.rfile.read(int(self.headers["Content-Length"]))
        self.respond(201, {"id": "asset-1", "status": "created"})

    def do_PUT(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/tags":
            self.server.tags = data["tags"]
            if self.server.fail_tags:
                self.respond(403, {"message": "Missing required permission: tag.create"})
            else:
                self.respond(200, [{"id": str(i), "value": name} for i, name in enumerate(data["tags"])])
        else:
            self.server.assignments += 1
            self.respond(200, [{"id": "asset-1", "success": True}])


class ImportTests(Fixture):
    def setUp(self):
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeImmich)
        self.server.version = "3.0.0"
        self.server.uploads = 0
        self.server.assignments = 0
        self.server.fail_tags = False
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.store.save_config({"server_url": f"http://127.0.0.1:{self.server.server_port}",
                                "api_key": "test-key", "default_date": "1975-06", "default_tags": "family"})

    def tearDown(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        super().tearDown()

    def photo(self):
        scan_id = self.engine.ingest(self.source())
        self.engine.process(scan_id)
        return self.store.rows("photos")[0]["id"]

    def test_import_verifies_tags_and_preserves_original(self):
        photo_id = self.photo()
        path = Path(self.store.item("photos", photo_id)["path"])
        original = path.read_bytes()
        self.engine.import_photo(photo_id)
        self.assertEqual(self.store.item("photos", photo_id)["status"], "imported")
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(set(self.server.tags), {"scanned", "new", "family", "date-approximate"})
        self.assertEqual(self.server.assignments, 4)
        self.assertNotIn(b'deviceAssetId', self.server.upload_body)
        self.assertIn(b'filename="test_01.jpg"', self.server.upload_body)
        self.engine.import_photo(photo_id)
        self.assertEqual(self.server.uploads, 1)

    def test_tag_failure_is_visible_and_retry_does_not_reupload(self):
        photo_id = self.photo()
        self.server.fail_tags = True
        with self.assertRaisesRegex(ImportFailure, "tag.create"):
            self.engine.import_photo(photo_id)
        self.assertEqual(self.store.item("photos", photo_id)["status"], "error")
        with self.assertRaisesRegex(ValueError, "already uploaded"):
            self.engine.update_photo(photo_id, {"tags": "different"})
        self.server.fail_tags = False
        self.engine.import_photo(photo_id)
        self.assertEqual(self.server.uploads, 1)
        self.assertEqual(self.store.item("photos", photo_id)["status"], "imported")

    def test_v2_upload_uses_legacy_device_fields(self):
        self.server.version = "2.5.0"
        self.engine.import_photo(self.photo())
        self.assertIn(b'deviceAssetId', self.server.upload_body)

    def test_fully_automatic_processes_and_imports(self):
        self.store.save_config({"mode": "automatic"})
        self.source()
        for _ in range(5):
            self.engine.tick()
        photos = self.store.rows("photos")
        self.assertEqual(len(photos), 2)
        self.assertEqual({p["status"] for p in photos}, {"imported"})
        self.assertEqual(self.server.uploads, 2)

    def test_manual_mode_allows_manual_import_then_automatic_continues(self):
        self.store.save_config({"mode": "manual", "watch_enabled": False})
        scan_id = self.engine.ingest(self.source())
        self.engine.tick()
        self.assertEqual(self.store.item("scans", scan_id)["status"], "inbox")
        self.engine.tasks.put(("process", scan_id, None))
        self.engine.tick()
        first, second = self.store.rows("photos")
        self.engine.tick()
        self.assertEqual(self.server.uploads, 0)
        self.engine.tasks.put(("import", first["id"], None))
        self.engine.tick()
        self.assertEqual(self.store.item("photos", first["id"])["status"], "imported")
        self.assertEqual(self.store.item("photos", second["id"])["status"], "review")
        self.store.save_config({"mode": "automatic"})
        self.engine.tick()
        self.assertEqual(self.store.item("photos", second["id"])["status"], "imported")
        self.assertEqual(self.server.uploads, 2)

    def test_new_is_not_embedded_and_capture_precision_is_preserved(self):
        import subprocess

        source, target = self.inbox / "photo.jpg", self.inbox / "upload.jpg"
        Image.new("RGB", (80, 60), "blue").save(source)
        prepare_upload(source, target, metadata({"date": "1975-06", "tags": "new, family"}))
        result = subprocess.run(["exiftool", "-json", "-DateTimeOriginal", "-OffsetTimeOriginal",
                                 "-Keywords", "-TagsList", str(target)], check=True, capture_output=True, text=True)
        info = json.loads(result.stdout)[0]
        self.assertEqual(info["DateTimeOriginal"], "1975:06:01 12:00:00")
        self.assertEqual(info["OffsetTimeOriginal"], "+00:00")
        self.assertNotIn("new", info["Keywords"])
        self.assertIn("scanned", info["TagsList"])

    def test_description_is_embedded_in_upload_copy(self):
        import subprocess

        source, target = self.inbox / "photo.jpg", self.inbox / "upload.jpg"
        Image.new("RGB", (80, 60), "blue").save(source)
        prepare_upload(source, target, metadata({"description": "Café by the sea – 1981"}))
        result = subprocess.run(["exiftool", "-json", "-XMP-dc:Description", str(target)],
                                check=True, capture_output=True, text=True)
        self.assertEqual(json.loads(result.stdout)[0]["Description"], "Café by the sea – 1981")
        self.assertNotEqual(source.read_bytes(), target.read_bytes())

    def test_import_sends_description_in_upload(self):
        photo_id = self.photo()
        self.engine.update_photo(photo_id, {"description": "Family picnic"})
        self.engine.import_photo(photo_id)
        self.assertIn(b"Family picnic", self.server.upload_body)


class WebTests(Fixture):
    def setUp(self):
        super().setUp()
        self.app = create_app(self.store.root, self.inbox, "test-password")
        self.client = self.app.test_client()
        self.headers = {"Origin": "http://localhost", "X-ImmiScan": "1", "X-ImmiScan-Profile": "admin"}
        result = self.client.post("/api/login", json={"username": "admin", "password": "test-password"}, headers=self.headers)
        self.assertEqual(result.status_code, 200)

    def test_authentication_and_origin_protection(self):
        self.assertEqual(self.app.test_client().get("/api/settings").status_code, 401)
        headers = dict(self.headers, Origin="http://other-site")
        self.assertEqual(self.client.post("/api/settings", json={}, headers=headers).status_code, 403)
        self.assertEqual(self.client.get("/health").status_code, 200)

    def test_mode_endpoint_persists_and_validates(self):
        result = self.client.post("/api/mode", json={"mode": []}, headers=self.headers)
        self.assertEqual(result.status_code, 400)
        result = self.client.post("/api/mode", json={"mode": "automatic"}, headers=self.headers)
        self.assertEqual(result.status_code, 400)
        result = self.client.post("/api/mode", json={"mode": "semi"}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(Store(self.store.root, self.inbox).config()["mode"], "semi")
        self.assertEqual(self.client.get("/api/state", headers=self.headers).json["mode"], "semi")
        result = self.client.post("/api/mode", json={"mode": "manual"}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.store.config()["mode"], "manual")

    def test_batch_description_replaces_editable_queue_only(self):
        engine = self.app.extensions["engine"]
        for _ in range(3):
            engine.process(engine.ingest(self.source()))
        photos = self.store.rows("photos")
        engine.update_photo(photos[0]["id"], {"date": "1975", "tags": "family", "description": "Old"})
        with self.store.connect() as db:
            db.execute("UPDATE photos SET status='error', error='keep error' WHERE id=?", (photos[1]["id"],))
            db.execute("UPDATE photos SET status='error', asset_id='partial' WHERE id=?", (photos[2]["id"],))
            db.execute("UPDATE photos SET status='importing' WHERE id=?", (photos[3]["id"],))
            db.execute("UPDATE photos SET status='imported', asset_id='done' WHERE id=?", (photos[4]["id"],))
            db.execute("UPDATE photos SET status='returned' WHERE id=?", (photos[5]["id"],))
        url = "/api/photos/description"
        engine.tasks.put(("import", photos[0]["id"], None))
        self.assertEqual(self.client.post(url, json={"description": "Trip"}, headers=self.headers).status_code, 400)
        engine.tasks.get_nowait()
        self.assertEqual(self.client.post(url, json={"description": 1}, headers=self.headers).status_code, 400)
        result = self.client.post(url, json={"description": "Trip"}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual((result.json["updated"], result.json["protected"]), (2, 2))
        updated = self.store.rows("photos")
        self.assertEqual([p["metadata"]["description"] for p in updated], ["Trip", "Trip", "", "", "", ""])
        self.assertEqual(updated[0]["metadata"]["date"], "1975")
        self.assertEqual(updated[0]["metadata"]["tags"], ["family"])
        self.assertEqual(updated[1]["status"], "error")
        self.assertEqual(updated[1]["error"], "keep error")
        self.assertEqual(self.client.post(url, json={"description": ""}, headers=self.headers).json["updated"], 2)
        self.assertEqual(self.store.rows("photos")[0]["metadata"]["description"], "")
        self.store.save_config({"mode": "automatic", "server_url": "http://localhost:1", "api_key": "test-key"})
        self.assertEqual(self.client.post(url, json={"description": "Too late"}, headers=self.headers).status_code, 400)
        self.assertEqual(self.store.rows("photos")[0]["metadata"]["description"], "")

    def test_branding_assets_are_served(self):
        page = self.client.get("/", headers=self.headers).get_data(as_text=True)
        self.assertIn(f"Version {__version__}", page)
        login_page = self.app.test_client().get("/").get_data(as_text=True)
        self.assertIn(f"Version {__version__}", login_page)
        self.assertIn('src="/static/logo.png" alt="ImmiScan"', page)
        self.assertIn('rel="icon" type="image/png" href="/static/favicon.png"', page)
        for path in ("/static/logo.png", "/static/favicon.png"):
            with self.subTest(path=path):
                result = self.client.get(path, headers=self.headers)
                try:
                    self.assertEqual(result.status_code, 200)
                    self.assertEqual(result.mimetype, "image/png")
                    with Image.open(io.BytesIO(result.data)) as image:
                        image.verify()
                finally:
                    result.close()

    def test_refresh_and_ignore_scan_endpoints(self):
        source = self.source()
        result = self.client.post("/api/scans/refresh", json={}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["added"], 1)
        scan = self.store.rows("scans")[0]
        result = self.client.post(f"/api/scans/{scan['id']}/ignore", json={}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.store.item("scans", scan["id"])["status"], "ignored_inbox")
        self.assertFalse(source.exists())
        result = self.client.post("/api/scans/refresh", json={}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.store.item("scans", scan["id"])["status"], "ignored_inbox")
        self.assertEqual(self.client.get("/api/state", headers=self.headers).json["margin"], self.store.config()["margin"])

    def test_white_measurements_use_real_crops_and_saved_photo(self):
        engine = self.app.extensions["engine"]
        path = self.inbox / "mixed.png"
        image = Image.new("RGB", (400, 200), "white")
        ImageDraw.Draw(image).rectangle((200, 0, 399, 199), fill="blue")
        image.save(path)
        scan_id = engine.ingest(path)
        regions = [{"x": .25, "y": .5, "w": .4, "h": .8, "angle": 0, "margin": -.1},
                   {"x": .75, "y": .5, "w": .4, "h": .8, "angle": 0, "margin": 0},
                   {"x": .5, "y": .5, "w": .4, "h": .8, "angle": 0, "margin": 0}]
        result = self.client.post(f"/api/scans/{scan_id}/whiteness", json={"regions": regions}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        expected = [float(imaging.white_pixel_percent(imaging.crop(image, region, region["margin"]))) for region in regions]
        self.assertEqual(result.json, {"percentages": expected, "threshold": 98, "enabled": False})
        self.assertEqual(expected[:2], [100.0, 0.0])
        self.assertAlmostEqual(expected[2], 50.0, delta=1)
        self.assertEqual(self.store.item("scans", scan_id)["status"], "inbox")
        self.assertEqual(self.store.rows("photos"), [])
        self.assertEqual(self.client.post(f"/api/scans/{scan_id}/whiteness", json={"regions": []}, headers=self.headers).status_code, 400)

        engine.process(scan_id, regions)
        photo = self.store.rows("photos")[0]
        self.store.save_config({"blank_filter_enabled": True, "blank_white_percent": 99.5})
        result = self.client.get(f"/api/photos/{photo['id']}/whiteness", headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json, {"percentage": 100.0, "threshold": 99.5, "enabled": True})
        self.assertEqual(self.store.item("photos", photo["id"])["status"], "review")

    def test_secret_is_not_returned_and_blank_keeps_it(self):
        result = self.client.post("/api/settings", json={"api_key": "private-key"}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertNotIn("private-key", result.get_data(as_text=True))
        result = self.client.post("/api/settings", json={"api_key": "", "margin": -.05}, headers=self.headers)
        self.assertTrue(result.json["api_key_set"])
        self.assertEqual(self.store.config()["api_key"], "private-key")

    def test_paths_are_constrained_and_overlaps_rejected(self):
        for data in ({"inbox": "/etc"}, {"originals": "/tmp"}, {"cropped": str(self.store.root)}):
            result = self.client.post("/api/settings", json=data, headers=self.headers)
            self.assertEqual(result.status_code, 400)
        result = self.client.post("/api/settings", json={"mode": "automatic"}, headers=self.headers)
        self.assertEqual(result.status_code, 400)

    def test_upload_to_manual_crop_and_restart_persistence(self):
        buffer = io.BytesIO()
        scan_image().save(buffer, "PNG")
        buffer.seek(0)
        result = self.client.post("/api/upload", data={"scan": (buffer, "scan.png")}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        scan_id = result.json["id"]
        result = self.client.post(f"/api/scans/{scan_id}/detect", json={}, headers=self.headers)
        self.assertEqual(len(result.json["regions"]), 2)
        result = self.client.post(f"/api/scans/{scan_id}/process", json={"regions": result.json["regions"]}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.app.extensions["engine"].tick()
        restarted = Store(self.store.root, self.inbox)
        self.assertEqual(len(restarted.rows("photos")), 2)

    def test_return_endpoint_and_recrop_processing(self):
        engine = self.app.extensions["engine"]
        scan_id = engine.ingest(self.source())
        engine.process(scan_id)
        photo = self.store.rows("photos")[0]
        result = self.client.post(f"/api/photos/{photo['id']}/return", json={}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["scan_id"], scan_id)
        result = self.client.post(f"/api/photos/{photo['id']}/import", json={}, headers=self.headers)
        self.assertEqual(result.status_code, 400)
        result = self.client.post(f"/api/scans/{scan_id}/process", json={
            "regions": [{"x": .5, "y": .5, "w": .5, "h": .5, "angle": 0}]
        }, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        engine.tick()
        self.assertEqual(self.store.item("scans", scan_id)["status"], "processed")
        self.assertEqual(len([p for p in self.store.rows("photos") if p["status"] == "review"]), 2)

    def test_remove_crop_keeps_original_and_sibling_and_blocks_import(self):
        engine = self.app.extensions["engine"]
        scan_id = engine.ingest(self.source())
        engine.process(scan_id)
        first, second = self.store.rows("photos")
        path = Path(self.store.item("photos", first["id"])["path"])
        upload = path.with_suffix(".upload.jpg")
        upload.write_bytes(b"temporary upload")
        sibling = Path(self.store.item("photos", second["id"])["path"])
        original = Path(self.store.item("scans", scan_id)["original"])
        sibling_bytes, original_bytes = sibling.read_bytes(), original.read_bytes()
        result = self.client.post(f"/api/photos/{first['id']}/remove", json={}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertFalse(path.exists())
        self.assertFalse(upload.exists())
        self.assertEqual(sibling.read_bytes(), sibling_bytes)
        self.assertEqual(original.read_bytes(), original_bytes)
        self.assertEqual(self.store.item("photos", first["id"])["status"], "discarded")
        self.assertEqual(self.store.item("photos", second["id"])["status"], "review")
        self.assertEqual(self.client.post(f"/api/photos/{first['id']}/import", json={}, headers=self.headers).status_code, 400)
        with self.assertRaisesRegex(ValueError, "not available"):
            engine.import_photo(first["id"])
        self.assertEqual(engine.reset_photos()["protected"], 0)

    def test_remove_crop_rejects_protected_queued_and_failed_deletion(self):
        engine = self.app.extensions["engine"]
        scan_id = engine.ingest(self.source())
        engine.process(scan_id)
        photo = self.store.rows("photos")[0]
        url = f"/api/photos/{photo['id']}/remove"
        path = Path(self.store.item("photos", photo["id"])["path"])
        for status, asset_id in (("imported", "done"), ("importing", None), ("error", "partial")):
            with self.subTest(status=status):
                with self.store.connect() as db:
                    db.execute("UPDATE photos SET status=?, asset_id=? WHERE id=?", (status, asset_id, photo["id"]))
                self.assertEqual(self.client.post(url, json={}, headers=self.headers).status_code, 400)
                self.assertTrue(path.is_file())
        with self.store.connect() as db:
            db.execute("UPDATE photos SET status='error', asset_id=NULL, error='prior error' WHERE id=?", (photo["id"],))
        engine.tasks.put(("import", photo["id"], None))
        self.assertEqual(self.client.post(url, json={}, headers=self.headers).status_code, 400)
        engine.tasks.get_nowait()
        with patch.object(Path, "unlink", side_effect=OSError("deletion failed")):
            result = self.client.post(url, json={}, headers=self.headers)
        self.assertEqual(result.status_code, 400)
        self.assertIn("deletion failed", result.json["error"])
        self.assertEqual(self.store.item("photos", photo["id"])["status"], "error")
        self.assertEqual(self.store.item("photos", photo["id"])["error"], "prior error")
        self.assertTrue(path.is_file())

    def test_crop_photo_preserves_review_and_other_images(self):
        engine = self.app.extensions["engine"]
        scan_id = engine.ingest(self.source())
        engine.process(scan_id)
        first, second = self.store.rows("photos")
        engine.update_photo(first["id"], {"date": "1975", "tags": "family"})
        first_path = Path(self.store.item("photos", first["id"])["path"])
        second_path = Path(self.store.item("photos", second["id"])["path"])
        original_path = Path(self.store.item("scans", scan_id)["original"])
        original_size = imaging.load_image(first_path).size
        sibling_bytes, original_bytes = second_path.read_bytes(), original_path.read_bytes()
        url = f"/api/photos/{first['id']}/crop"
        result = self.client.post(url, json={"region": {"x": .5, "y": .5, "w": .5, "h": .5, "angle": 0}}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        size = imaging.load_image(first_path).size
        self.assertAlmostEqual(size[0], original_size[0] / 2, delta=1)
        self.assertAlmostEqual(size[1], original_size[1] / 2, delta=1)
        self.assertEqual(json.loads(self.store.item("photos", first["id"])["metadata"])["tags"], ["family"])
        self.assertEqual(json.loads(self.store.item("photos", first["id"])["metadata"])["date"], "1975")
        self.assertEqual(second_path.read_bytes(), sibling_bytes)
        self.assertEqual(original_path.read_bytes(), original_bytes)

        cropped_bytes = first_path.read_bytes()
        for region in (None, {"x": .1, "y": .5, "w": .5, "h": .5, "angle": 0},
                       {"x": .5, "y": .5, "w": .5, "h": .5, "angle": 10},
                       {"x": .5, "y": .5, "w": .005, "h": .005, "angle": 0}):
            with self.subTest(region=region):
                result = self.client.post(url, json={"region": region}, headers=self.headers)
                self.assertEqual(result.status_code, 400)
                self.assertEqual(first_path.read_bytes(), cropped_bytes)
        with self.store.connect() as db:
            db.execute("UPDATE photos SET status='error', asset_id='uploaded' WHERE id=?", (first["id"],))
        result = self.client.post(url, json={"region": {"x": .5, "y": .5, "w": .5, "h": .5, "angle": 0}}, headers=self.headers)
        self.assertEqual(result.status_code, 400)
        self.assertEqual(first_path.read_bytes(), cropped_bytes)

    def test_reset_photos_preserves_protected_and_reports_missing_originals(self):
        engine = self.app.extensions["engine"]
        scan_ids = []
        for _ in range(3):
            scan_id = engine.ingest(self.source())
            engine.process(scan_id)
            scan_ids.append(scan_id)
        photos = self.store.rows("photos")
        original = Path(self.store.item("scans", scan_ids[0])["original"])
        first_path = Path(self.store.item("photos", photos[0]["id"])["path"])
        original_bytes, first_bytes = original.read_bytes(), first_path.read_bytes()
        with self.store.connect() as db:
            db.execute("UPDATE photos SET status='error', asset_id='partial' WHERE id=?", (photos[2]["id"],))
            db.execute("UPDATE photos SET status='imported', asset_id='done' WHERE id=?", (photos[3]["id"],))
        Path(self.store.item("scans", scan_ids[2])["original"]).unlink()
        url = "/api/photos/reset"
        engine.tasks.put(("import", photos[0]["id"], None))
        result = self.client.post(url, json={}, headers=self.headers)
        self.assertEqual(result.status_code, 400)
        self.assertEqual(self.store.item("photos", photos[0]["id"])["status"], "review")
        engine.tasks.get_nowait()

        result = self.client.post(url, json={}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["returned"], 2)
        self.assertEqual(result.json["protected"], 1)
        self.assertEqual(len(result.json["missing"]), 2)
        self.assertEqual([self.store.item("photos", p["id"])["status"] for p in photos],
                         ["returned", "returned", "error", "imported", "review", "review"])
        self.assertEqual([self.store.item("scans", scan_id)["status"] for scan_id in scan_ids],
                         ["recrop", "processed", "processed"])
        self.assertEqual(original.read_bytes(), original_bytes)
        self.assertEqual(first_path.read_bytes(), first_bytes)
        self.store.save_config({"mode": "manual", "watch_enabled": False})
        engine.tick()
        self.assertEqual(self.store.item("scans", scan_ids[0])["status"], "recrop")

    def test_fine_rotation_validates_and_preserves_photo_state(self):
        engine = self.app.extensions["engine"]
        scan_id = engine.ingest(self.source())
        engine.process(scan_id)
        photo = self.store.rows("photos")[0]
        path = Path(self.store.item("photos", photo["id"])["path"])
        original_size = imaging.load_image(path).size
        url = f"/api/photos/{photo['id']}/rotate"

        for invalid in ("1", True, 181, -181):
            with self.subTest(degrees=invalid):
                result = self.client.post(url, json={"degrees": invalid}, headers=self.headers)
                self.assertEqual(result.status_code, 400)
                self.assertEqual(imaging.load_image(path).size, original_size)
        result = self.client.post(url, json={"degrees": -1.5}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        rotated_size = imaging.load_image(path).size
        self.assertGreater(rotated_size[0], original_size[0])
        self.assertGreater(rotated_size[1], original_size[1])
        self.assertEqual(self.store.item("photos", photo["id"])["status"], "review")
        result = self.client.post(url, json={}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(imaging.load_image(path).size, tuple(reversed(rotated_size)))
        with self.store.connect() as db:
            db.execute("UPDATE photos SET status='imported', asset_id='uploaded' WHERE id=?", (photo["id"],))
        self.assertEqual(self.client.post(url, json={"degrees": 1}, headers=self.headers).status_code, 400)

    def test_large_rotation_buttons_apply_in_both_directions(self):
        engine = self.app.extensions["engine"]
        scan_id = engine.ingest(self.source())
        engine.process(scan_id)
        photo = self.store.rows("photos")[0]
        path = Path(self.store.item("photos", photo["id"])["path"])
        url = f"/api/photos/{photo['id']}/rotate"
        image = Image.new("RGB", (120, 80), "blue")
        ImageDraw.Draw(image).rectangle((0, 0, 25, 25), fill="red")

        for degrees, red_position in ((-90, (10, 110)), (90, (70, 10)), (-180, (110, 70)), (180, (110, 70))):
            with self.subTest(degrees=degrees):
                image.save(path, "JPEG", quality=95)
                result = self.client.post(url, json={"degrees": degrees}, headers=self.headers)
                self.assertEqual(result.status_code, 200)
                rotated = imaging.load_image(path)
                self.assertEqual(rotated.size, (80, 120) if abs(degrees) == 90 else (120, 80))
                red, _, blue = rotated.getpixel(red_position)
                self.assertGreater(red, blue)

        for degrees in (-135, -45, 45, 135):
            with self.subTest(degrees=degrees):
                image.save(path, "JPEG", quality=95)
                result = self.client.post(url, json={"degrees": degrees}, headers=self.headers)
                self.assertEqual(result.status_code, 200)
                rotated = imaging.load_image(path)
                self.assertGreater(rotated.width, image.width)
                self.assertGreater(rotated.height, image.height)


class ProfileTests(Fixture):
    def setUp(self):
        super().setUp()
        self.admin_scan = self.engine.ingest(self.source())
        self.store.save_config({"default_tags": "admin-only", "api_key": "admin-key", "watch_enabled": False})
        self.app = create_app(self.store.root, self.inbox, "test-password")
        self.admin = self.app.test_client()
        self.origin = {"Origin": "http://localhost", "X-ImmiScan": "1"}
        self.headers = {**self.origin, "X-ImmiScan-Profile": "admin"}
        result = self.admin.post("/api/login", json={"username": "admin", "password": "test-password"}, headers=self.origin)
        self.assertEqual(result.status_code, 200)

    def create_profile(self, name, kind, username=None):
        folder = self.inbox / name
        folder.mkdir(exist_ok=True)
        data = {"name": name, "kind": kind, "username": username, "input_root": str(folder)}
        if kind == "user":
            data["password"] = "temporary-password"
        result = self.admin.post("/api/profiles", json=data, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.json)
        return result.json["profile"]

    def login_user(self, username="alice", password="temporary-password"):
        client = self.app.test_client()
        result = client.post("/api/login", json={"username": username, "password": password}, headers=self.origin)
        return client, result

    def test_existing_admin_data_and_open_profile_isolation(self):
        profile = self.create_profile("Family", "open")
        state = self.admin.get("/api/state", headers=self.headers).json
        self.assertEqual([scan["id"] for scan in state["scans"]], [self.admin_scan])
        self.assertTrue(self.admin.get("/api/settings", headers=self.headers).json["api_key_set"])
        result = self.admin.post("/api/profiles/switch", json={"id": profile["id"]}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.admin.get("/api/state", headers=self.headers).status_code, 409)
        active = {**self.origin, "X-ImmiScan-Profile": profile["id"]}
        self.assertEqual(self.admin.get("/api/state", headers=active).json["scans"], [])
        self.assertEqual(self.admin.get("/api/settings", headers=active).json["default_tags"], "")
        self.assertFalse(self.admin.get("/api/settings", headers=active).json["api_key_set"])
        self.assertEqual(self.admin.get(f"/api/image/scans/{self.admin_scan}?profile={profile['id']}", headers=active).status_code, 400)
        self.assertEqual(self.admin.get(f"/api/image/scans/{self.admin_scan}?profile=admin", headers=active).status_code, 409)
        self.assertEqual(self.admin.post("/api/settings", json={"default_tags": "family"}, headers=active).status_code, 200)
        self.assertEqual(self.store.config()["default_tags"], "admin-only")
        self.assertEqual(self.admin.post("/api/profiles/switch", json={"id": "admin"}, headers=active).status_code, 200)
        self.assertEqual(self.admin.get("/api/settings", headers=self.headers).json["default_tags"], "admin-only")

    def test_user_forced_password_reset_and_access_boundaries(self):
        user = self.create_profile("Alice", "user", "alice")
        open_profile = self.create_profile("Family", "open")
        self.assertEqual(self.admin.post("/api/profiles/switch", json={"id": user["id"]}, headers=self.headers).status_code, 400)
        client, result = self.login_user()
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.json["must_change"])
        user_headers = {**self.origin, "X-ImmiScan-Profile": user["id"]}
        self.assertEqual(client.get("/api/state", headers=user_headers).status_code, 403)
        self.assertEqual(client.post("/api/change-password", json={"current_password": "wrong", "new_password": "new-password-123"}, headers=self.origin).status_code, 400)
        result = client.post("/api/change-password", json={"current_password": "temporary-password",
                             "new_password": "new-password-123"}, headers=self.origin)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(client.get("/api/state", headers=user_headers).json["scans"], [])
        self.assertEqual(client.get("/api/state", headers=self.headers).status_code, 409)
        self.assertEqual(client.get("/api/profiles", headers=user_headers).status_code, 403)
        self.assertEqual(client.post("/api/profiles/switch", json={"id": open_profile["id"]}, headers=user_headers).status_code, 403)
        self.assertEqual(client.get(f"/api/image/scans/{self.admin_scan}?profile={user['id']}", headers=user_headers).status_code, 400)
        other_folder = self.inbox / "Family"
        self.assertEqual(client.post("/api/settings", json={"inbox": str(other_folder)}, headers=user_headers).status_code, 400)
        self.assertEqual(client.post("/api/settings", json={"api_key": "alice-key", "default_tags": "alice-only"}, headers=user_headers).status_code, 200)
        self.assertEqual(self.store.config()["api_key"], "admin-key")
        self.assertEqual(self.app.extensions["profiles"].engines[user["id"]].store.config()["api_key"], "alice-key")
        self.assertEqual(self.login_user(password="temporary-password")[1].status_code, 401)

        result = self.admin.post(f"/api/profiles/{user['id']}/reset-password",
                                 json={"password": "replacement-password"}, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(client.get("/api/state", headers=user_headers).status_code, 401)
        self.assertEqual(self.login_user(password="new-password-123")[1].status_code, 401)
        replacement, result = self.login_user(password="replacement-password")
        self.assertTrue(result.json["must_change"])
        self.assertEqual(replacement.get("/api/settings", headers=user_headers).status_code, 403)

    def test_profile_input_validation_and_login_revocation(self):
        user = self.create_profile("Alice", "user", "alice")
        nested = self.inbox / "Alice" / "nested"
        nested.mkdir()
        result = self.admin.post("/api/profiles", json={"name": "nested", "kind": "open", "input_root": str(nested)}, headers=self.headers)
        self.assertEqual(result.status_code, 400)
        result = self.admin.post("/api/profiles", json={"name": "Alice", "kind": "open", "input_root": str(self.inbox)}, headers=self.headers)
        self.assertEqual(result.status_code, 400)
        self.assertEqual(self.admin.post("/api/settings", json={"inbox": user["input_root"]}, headers=self.headers).status_code, 400)
        cookie = self.admin.get_cookie("session").value
        self.assertEqual(self.admin.post("/api/logout", json={}, headers=self.origin).status_code, 200)
        replay = self.app.test_client()
        replay.set_cookie("session", cookie)
        self.assertEqual(replay.get("/api/state", headers=self.headers).status_code, 401)
        self.assertEqual(replay.post("/api/login", json={"username": "admin", "password": "test-password"},
                                     headers={"Origin": "http://other-site", "X-ImmiScan": "1"}).status_code, 403)

    def test_profile_cannot_contain_existing_admin_inbox(self):
        nested = self.inbox / "Family" / "admin"
        nested.mkdir(parents=True)
        self.assertEqual(self.admin.post("/api/settings", json={"inbox": str(nested)}, headers=self.headers).status_code, 200)
        result = self.admin.post("/api/profiles", json={"name": "Family", "kind": "open",
                                 "input_root": str(nested.parent)}, headers=self.headers)
        self.assertEqual(result.status_code, 400)
        self.assertEqual(self.app.extensions["profiles"].list(), [])

    def test_profile_workers_and_restart_persist_independent_state(self):
        profile = self.create_profile("Family", "open")
        manager = self.app.extensions["profiles"]
        worker = manager.engines[profile["id"]]
        worker.store.save_config({"mode": "semi", "default_tags": "family"})
        source = self.inbox / "Family" / "scan.png"
        scan_image().save(source)
        os.utime(source, (time.time() - 10, time.time() - 10))
        worker.tick()
        worker.tick()
        scan_id = worker.store.rows("scans")[0]["id"]
        self.assertEqual(worker.store.item("scans", scan_id)["status"], "processed")
        self.assertEqual(self.store.item("scans", self.admin_scan)["status"], "inbox")
        manager.start()
        try:
            self.assertTrue(all(engine.thread.is_alive() for engine in manager.engines.values()))
        finally:
            manager.stop()
        restarted = create_app(self.store.root, self.inbox, "test-password")
        saved = restarted.extensions["profiles"].engines[profile["id"]].store
        self.assertEqual(saved.config()["default_tags"], "family")
        self.assertEqual(saved.item("scans", scan_id)["status"], "processed")
        self.assertEqual(restarted.extensions["engine"].store.config()["default_tags"], "admin-only")

    def test_login_throttle_and_admin_password_change_invalidate_session(self):
        cookie = self.admin.get_cookie("session").value
        restarted = create_app(self.store.root, self.inbox, "different-admin-password")
        previous = restarted.test_client()
        previous.set_cookie("session", cookie)
        self.assertEqual(previous.get("/api/state", headers=self.headers).status_code, 401)
        with patch("immiscan.web.time.monotonic", return_value=1000):
            for _ in range(10):
                result = self.app.test_client().post("/api/login", json={"username": "admin", "password": "wrong"}, headers=self.origin)
                self.assertEqual(result.status_code, 401)
            result = self.app.test_client().post("/api/login", json={"username": "admin", "password": "test-password"}, headers=self.origin)
            self.assertEqual(result.status_code, 429)
        with patch("immiscan.web.time.monotonic", return_value=1061):
            result = self.app.test_client().post("/api/login", json={"username": "admin", "password": "test-password"}, headers=self.origin)
            self.assertEqual(result.status_code, 200)


if __name__ == "__main__":
    unittest.main()
