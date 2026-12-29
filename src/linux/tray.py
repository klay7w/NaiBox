"""Lightweight Linux tray runner delegating to system Python + AppIndicator3, or headless fallback."""
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess

from linux import desktop, extract_icon_png
from runtime import ICON, LOCAL, PANEL

SYSTEM_PYTHON = '/usr/bin/python3'
HELPER = Path(__file__).resolve().with_name('tray_helper.py')


def open_panel():
    if desktop.focus_existing_panel():
        return
    subprocess.Popen(
        PANEL,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _has_appindicator():
    if not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        return False
    if not Path(SYSTEM_PYTHON).is_file():
        return False
    probe = (
        'import gi\n'
        'for mod in ("AyatanaAppIndicator3", "AppIndicator3"):\n'
        '    try:\n'
        '        gi.require_version(mod, "0.1")\n'
        '        __import__("gi.repository." + mod)\n'
        '        break\n'
        '    except (ValueError, ImportError):\n'
        '        pass\n'
        'else:\n'
        '    raise SystemExit(1)\n'
        'gi.require_version("Gtk", "3.0")\n'
        'from gi.repository import Gtk, GLib\n'
    )
    try:
        res = subprocess.run(
            [SYSTEM_PYTHON, '-c', probe],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def run(stop, log, latest):
    from tray import describe

    if not _has_appindicator():
        stop.wait()
        return

    try:
        icon_png = extract_icon_png(ICON, LOCAL / 'NaiBox.png')
    except (OSError, ValueError):
        stop.wait()
        return

    panel_sock = str(desktop.panel_socket_path())
    try:
        proc = subprocess.Popen(
            [SYSTEM_PYTHON, str(HELPER), str(icon_png), str(log), json.dumps(PANEL), panel_sock],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except OSError:
        stop.wait()
        return

    last_payload = ''
    try:
        while not stop.is_set() and proc.poll() is None:
            now = datetime.now()
            sample = latest()
            payload = json.dumps({
                'tip': describe(sample, now, details=False),
                'details': describe(sample, now, details=True),
            }, ensure_ascii=False)
            if payload != last_payload:
                try:
                    proc.stdin.write(payload + '\n')
                    proc.stdin.flush()
                    last_payload = payload
                except (BrokenPipeError, OSError):
                    break
            stop.wait(1.5)
    finally:
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                except OSError:
                    pass
