"""Windows login startup shortcut manager (Startup folder, no admin rights required)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER_PATH = PROJECT_ROOT / "background" / "launcher.pyw"
ICON_PATH = PROJECT_ROOT / "expense_tracker" / "static" / "img" / "app_icon.ico"
SHORTCUT_NAME = "Personal Expense Tracker.lnk"


def get_startup_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    return Path.home() / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def get_startup_shortcut_path() -> Path:
    return get_startup_dir() / SHORTCUT_NAME


def is_startup_enabled() -> bool:
    return get_startup_shortcut_path().exists()


def _find_pythonw() -> str:
    py_dir = Path(sys.executable).parent
    candidate = py_dir / "pythonw.exe"
    if candidate.exists():
        return str(candidate)
    return shutil.which("pythonw") or sys.executable


def _escape_ps(text: str) -> str:
    return text.replace("'", "''")


def enable_startup() -> Path:
    if sys.platform != "win32":
        raise RuntimeError("Windows login startup is only supported on Windows.")
    target = get_startup_shortcut_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    pythonw = _find_pythonw()
    icon_line = f"$sc.IconLocation = '{_escape_ps(str(ICON_PATH))},0';" if ICON_PATH.exists() else ""
    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{_escape_ps(str(target))}'); "
        f"$sc.TargetPath = '{_escape_ps(pythonw)}'; "
        f"$sc.Arguments = '\"{_escape_ps(str(LAUNCHER_PATH))}\" --background'; "
        f"$sc.WorkingDirectory = '{_escape_ps(str(PROJECT_ROOT))}'; "
        "$sc.Description = 'Personal Expense Tracker silent background runner and reminders'; "
        "$sc.WindowStyle = 7; "
        f"{icon_line} "
        "$sc.Save();"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        check=True,
        capture_output=True,
        text=True,
    )
    return target


def disable_startup() -> bool:
    target = get_startup_shortcut_path()
    if target.exists():
        target.unlink()
        return True
    return False
