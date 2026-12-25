"""Create a clickable Windows shortcut (.lnk) on the Desktop (and optionally app folder)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
LAUNCHER = PROJECT_ROOT / "background" / "launcher.pyw"


def _find_pythonw() -> str:
    py_dir = Path(sys.executable).parent
    candidate = py_dir / "pythonw.exe"
    if candidate.exists():
        return str(candidate)
    found = shutil.which("pythonw")
    return found or sys.executable


def _escape_ps(text: str) -> str:
    return text.replace("'", "''")


def create_shortcut(target_lnk: Path, *, icon_path: Path | None = None) -> None:
    pythonw = _find_pythonw()
    target_lnk.parent.mkdir(parents=True, exist_ok=True)
    icon_line = ""
    if icon_path and icon_path.exists():
        icon_line = f"$sc.IconLocation = '{_escape_ps(str(icon_path))},0'"

    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{_escape_ps(str(target_lnk))}'); "
        f"$sc.TargetPath = '{_escape_ps(pythonw)}'; "
        f"$sc.Arguments = '\"{_escape_ps(str(LAUNCHER))}\"'; "
        f"$sc.WorkingDirectory = '{_escape_ps(str(PROJECT_ROOT))}'; "
        "$sc.Description = 'Launch Personal Expense Tracker (127.0.0.1:5000)'; "
        "$sc.WindowStyle = 7; "
        f"{icon_line}; "
        "$sc.Save();"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        check=True,
    )


def main() -> None:
    icon_path = PROJECT_ROOT / "expense_tracker" / "static" / "img" / "app_icon.ico"
    local_lnk = PROJECT_ROOT / "Personal Expense Tracker.lnk"
    create_shortcut(local_lnk, icon_path=icon_path if icon_path.exists() else None)
    print(f"Created local shortcut: {local_lnk}")

    desktop = Path.home() / "Desktop"
    if desktop.exists():
        desk_lnk = desktop / "Personal Expense Tracker.lnk"
        create_shortcut(desk_lnk, icon_path=icon_path if icon_path.exists() else None)
        print(f"Created Desktop shortcut: {desk_lnk}")


if __name__ == "__main__":
    main()
