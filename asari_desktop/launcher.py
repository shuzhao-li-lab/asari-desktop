"""Starts the local server, opens the browser, shows the tray icon.

Single instance: a lock file in the app data folder records the running
server's port and token. Launching again just reopens the browser.
"""

import argparse
import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

from asari_desktop import __version__, paths
from asari_desktop.jobs import JobManager, JobStore

log = logging.getLogger("asari_desktop")


def free_port(preferred: int) -> int:
    for port in (preferred, 0):
        with socket.socket() as s:
            if sys.platform != "win32":   # same as uvicorn; lets us reuse a port in TIME_WAIT
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("No free port")


def running_instance(lock_path) -> str | None:
    """URL of an already running instance, if any."""
    try:
        info = json.loads(lock_path.read_text())
        req = urllib.request.Request(
            f"http://127.0.0.1:{info['port']}/api/ping",
            headers={"Cookie": f"asari_desktop_session={info['token']}"})
        with urllib.request.urlopen(req, timeout=2) as r:
            if r.status == 200:
                return info["url"]
    except Exception:
        pass
    return None


def setup_logging(data_dir):
    # A windowed (frozen) app has no console: send everything to a log file.
    logfile = open(data_dir / "app.log", "a", buffering=1, encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = logfile
    if sys.stderr is None:
        sys.stderr = logfile
    handlers = [logging.StreamHandler(logfile)]
    if sys.__stderr__ is not None:
        handlers.append(logging.StreamHandler(sys.__stderr__))
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def launch(argv):
    ap = argparse.ArgumentParser(prog="asari-desktop")
    ap.add_argument("--port", type=int, default=8765, help="preferred port (default 8765)")
    ap.add_argument("--no-browser", action="store_true", help="do not open a browser tab")
    ap.add_argument("--no-tray", action="store_true", help="run without the tray icon")
    args = ap.parse_args(argv)

    data_dir = paths.data_dir()
    setup_logging(data_dir)
    lock_path = data_dir / "instance.json"

    url = running_instance(lock_path)
    if url:
        log.info("Already running at %s", url.split("?")[0])
        if not args.no_browser:
            webbrowser.open(url)
        return

    token = secrets.token_urlsafe(32)
    port = free_port(args.port)
    url = f"http://127.0.0.1:{port}/?token={token}"
    lock_path.write_text(json.dumps({"port": port, "token": token, "url": url, "pid": os.getpid()}))

    import uvicorn
    from asari_desktop.server import create_app

    manager = JobManager(JobStore(data_dir / "jobs.sqlite3"), data_dir)
    tray = None
    server = None

    def quit_app():
        log.info("Quitting")
        manager.shutdown()
        if server:
            server.should_exit = True
        if tray:
            tray.stop()

    app = create_app(manager, token, on_quit=quit_app)
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_config=None, log_level="warning"))

    def open_when_ready():
        while not server.started:
            time.sleep(0.1)
        log.info("Asari Desktop %s at http://127.0.0.1:%d", __version__, port)
        if not args.no_browser:
            webbrowser.open(url)

    threading.Thread(target=open_when_ready, daemon=True).start()

    try:
        if not args.no_tray:
            try:
                def open_results():
                    d = paths.default_results_dir()
                    d.mkdir(parents=True, exist_ok=True)
                    paths.reveal(str(d))

                from asari_desktop.tray import create_tray
                tray = create_tray(url, open_results, quit_app)
            except Exception:
                log.warning("Tray icon unavailable; running without it", exc_info=True)
                tray = None

        if tray:
            # The tray needs the main thread on macOS, so the server runs in a thread.
            t = threading.Thread(target=server.run, daemon=True)
            t.start()
            try:
                tray.run()
            except Exception:
                log.warning("Tray icon failed; running without it", exc_info=True)
                t.join()                      # keep serving until Quit from the UI
            server.should_exit = True
            t.join(timeout=10)
        else:
            print(f"Asari Desktop running at {url}\nPress Ctrl+C to quit.")
            server.run()
    finally:
        manager.shutdown()
        try:
            if json.loads(lock_path.read_text()).get("pid") == os.getpid():
                lock_path.unlink()
        except Exception:
            pass
