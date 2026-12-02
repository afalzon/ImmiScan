import logging
import os
import signal
from pathlib import Path

from waitress import serve

from .web import create_app


def main():
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = Path(os.environ.get("DATA_DIR", "/data"))
    inbox = Path(os.environ.get("INPUT_ROOT", "/input"))
    if not inbox.is_dir():
        raise SystemExit(f"Input directory does not exist: {inbox}")
    app = create_app(root, inbox, os.environ.get("IMMISCAN_PASSWORD", ""))
    profiles = app.extensions["profiles"]
    profiles.start()

    def stop(signum, frame):
        profiles.stop()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        serve(app, host="0.0.0.0", port=8088, threads=4)
    finally:
        profiles.stop()


if __name__ == "__main__":
    main()
