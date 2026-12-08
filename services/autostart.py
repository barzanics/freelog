"""Start FreeLog with the computer, quietly in the tray (``--background``). Windows: the per-user Run registry key; Linux: ~/.config/autostart; macOS: a LaunchAgent. Per-user only - no admin rights."""
from __future__ import annotations

import html
import sys
from pathlib import Path
from typing import Any, Optional

NAME = "FreeLog"


def command(root: Path, python: Optional[str] = None) -> str:
    py = python or sys.executable
    pyw = Path(py).with_name("pythonw.exe")
    if Path(py).name.lower() == "python.exe" and pyw.exists():
        py = str(pyw)
    return f'"{py}" "{Path(root) / "FreeLog.pyw"}" --background'


def _desktop(cmd: str, icon: str = "") -> str:
    return (f"[Desktop Entry]\nType=Application\nName={NAME}\nComment=Time tracking and client reporting\nExec={cmd}\n" + (f"Icon={icon}\n" if icon else "") + "X-GNOME-Autostart-enabled=true\nTerminal=false\n")


def _plist(args: list) -> str:
    items = "".join(f"<string>{html.escape(str(a))}</string>" for a in args)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict>'
            f'<key>Label</key><string>com.barzanics.freelog</string><key>ProgramArguments</key><array>{items}</array><key>RunAtLoad</key><true/></dict></plist>\n')


def desktop_text(root: Path, python: Optional[str] = None) -> str:
    return _desktop(command(root, python), str(Path(root) / "assets" / "icons" / "freelog_256.png"))


def plist_text(root: Path, python: Optional[str] = None) -> str:
    return _plist([python or sys.executable, Path(root) / "FreeLog.pyw", "--background"])


# ---- the original simple API (kept: the command is given as-is) ---------------------------------
def _file(home, platform: str) -> Optional[Path]:
    plat = "linux" if str(platform).startswith("linux") else platform
    return _paths(plat, Path(home))


def enable(home, platform: str, command_line: str) -> Optional[Path]:
    """Write the autostart entry for ``command_line`` (Linux .desktop / macOS LaunchAgent); returns the file written."""
    f = _file(home, platform)
    if f is None:
        return None
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(_desktop(command_line) if f.suffix == ".desktop" else _plist([command_line]), encoding="utf-8")
    return f


def disable(home, platform: str) -> bool:
    f = _file(home, platform)
    if f is not None and f.exists():
        f.unlink(); return True
    return False


def is_enabled(home, platform: str) -> bool:
    f = _file(home, platform)
    return bool(f and f.exists())


def _paths(platform: str, home: Path):
    return {"linux": home / ".config" / "autostart" / "freelog.desktop", "darwin": home / "Library" / "LaunchAgents" / "com.barzanics.freelog.plist"}.get(platform if platform != "linux2" else "linux")


def is_on(platform: str = sys.platform, home: Optional[Path] = None, winreg_mod: Any = None) -> bool:
    home = home or Path.home()
    if platform == "win32":
        try:
            wr = winreg_mod or __import__("winreg")
            with wr.OpenKey(wr.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as k:
                wr.QueryValueEx(k, NAME)
            return True
        except OSError:
            return False
    p = _paths("linux" if platform.startswith("linux") else platform, home)
    return bool(p and p.exists())


def set_enabled(on: bool, root: Path, python: Optional[str] = None, platform: str = sys.platform, home: Optional[Path] = None, winreg_mod: Any = None) -> bool:
    """Turn autostart on / off. Returns the resulting state."""
    home = home or Path.home()
    if platform == "win32":
        wr = winreg_mod or __import__("winreg")
        with wr.OpenKey(wr.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, wr.KEY_SET_VALUE) as k:
            if on:
                wr.SetValueEx(k, NAME, 0, wr.REG_SZ, command(root, python))
            else:
                try:
                    wr.DeleteValue(k, NAME)
                except OSError:
                    pass
        return on
    plat = "linux" if platform.startswith("linux") else platform
    p = _paths(plat, home)
    if p is None:
        return False
    if on:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(desktop_text(root, python) if plat == "linux" else plist_text(root, python), encoding="utf-8")
    elif p.exists():
        p.unlink()
    return on
