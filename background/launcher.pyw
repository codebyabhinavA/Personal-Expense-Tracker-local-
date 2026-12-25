"""Silent clickable Windows launcher & background reminder runner.

Modes:
  pythonw background/launcher.pyw               -> Start server (if needed), check reminders, open browser
  pythonw background/launcher.pyw --background  -> Start silently at Windows login (no browser), run reminder loop
  pythonw background/launcher.pyw --no-browser  -> Start server + reminder loop without opening browser
"""

from __future__ import annotations

import ctypes
import logging
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from background.reminders import check_and_notify  # noqa: E402
from config import HOST, PORT, get_data_dir  # noqa: E402
from expense_tracker import create_app  # noqa: E402

APP_URL = f"http://{HOST}:{PORT}"
MUTEX_NAME = "Local\\PersonalExpenseTrackerServerMutex"
ERROR_ALREADY_EXISTS = 183
REMINDER_INTERVAL_SECONDS = 30 * 60  # Check every 30 minutes (deduplicated per day in DB)


def _setup_logging() -> None:
    log_path = get_data_dir() / "app.log"
    logging.basicConfig(
        filename=str(log_path),
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )


def _is_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex((host, port)) == 0


def _wait_and_open_browser(url: str, timeout_s: float = 15.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if 200 <= resp.status < 500:
                    webbrowser.open(url)
                    return
        except Exception:
            time.sleep(0.25)
    logging.warning("Server did not respond within %.1fs; opening browser anyway.", timeout_s)
    webbrowser.open(url)


def _reminder_loop(db_path: str) -> None:
    time.sleep(4)
    while True:
        try:
            res = check_and_notify(db_path)
            if res.get("sent_count"):
                logging.info("Sent %d due reminder popup(s).", res["sent_count"])
        except Exception:
            logging.exception("Reminder check failed.")
        time.sleep(REMINDER_INTERVAL_SECONDS)


def _acquire_single_instance_mutex():
    if sys.platform != "win32":
        return object()
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return None
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return handle


def _release_mutex(handle) -> None:
    if sys.platform == "win32" and handle:
        ctypes.windll.kernel32.CloseHandle(handle)


def main() -> None:
    _setup_logging()
    background_mode = "--background" in sys.argv
    open_browser = not background_mode and ("--no-browser" not in sys.argv)

    # Already running on 127.0.0.1:5000? Never launch a second instance.
    if _is_port_open(HOST, PORT):
        logging.info("Server already listening on %s.", APP_URL)
        if open_browser:
            webbrowser.open(APP_URL)
        return

    mutex = _acquire_single_instance_mutex()
    if mutex is None:
        logging.info("Another launcher instance holds mutex.")
        if open_browser:
            _wait_and_open_browser(APP_URL, timeout_s=8.0)
        return

    try:
        log_file = open(get_data_dir() / "server.log", "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file

        app = create_app()
        db_path = app.config["DB_PATH"]

        threading.Thread(target=_reminder_loop, args=(db_path,), daemon=True).start()
        if open_browser:
            threading.Thread(target=_wait_and_open_browser, args=(APP_URL,), daemon=True).start()

        logging.info("Starting Personal Expense Tracker on %s (background=%s)", APP_URL, background_mode)
        app.run(host=HOST, port=PORT, debug=False, use_reloader=False, threaded=True)
    except Exception:
        logging.exception("Fatal error in Personal Expense Tracker launcher.")
    finally:
        _release_mutex(mutex)


if __name__ == "__main__":
    main()
