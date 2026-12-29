"""Paths and launch commands shared by the panel, monitor and tray."""
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
WINDOWS = sys.platform == 'win32'
VERSION = '1.0.4' if WINDOWS else '1.1.0-beta.2'
FROZEN = getattr(sys, 'frozen', False)
REPO = ROOT.parents[1]
if WINDOWS:
    LOCAL = Path(os.environ['LOCALAPPDATA']) / 'SEU-WLAN'
    DATA = LOCAL if FROZEN else REPO
else:
    DATA = LOCAL = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share') / 'NaiBox'
    if FROZEN:
        cache = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache')
        os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH', str(cache / 'ms-playwright'))
        # System programs must load their own libraries, not PyInstaller's copies.
        os.environ['LD_LIBRARY_PATH'] = os.environ.get('LD_LIBRARY_PATH_ORIG', '')
if DATA != REPO:
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
ICON = (ROOT if FROZEN else REPO / 'assets') / 'NaiBox.ico'
CHANNEL = 'msedge' if WINDOWS and FROZEN else None
PROFILE = LOCAL / ('SelfServiceEdge' if CHANNEL else 'SelfService')
if FROZEN:
    PANEL = [sys.executable]
else:
    python = str(Path(sys.executable).with_name('pythonw.exe')) if WINDOWS else sys.executable
    PANEL = [python, str(ROOT / 'control.pyw')]
MONITOR = PANEL + ['--monitor']
if WINDOWS and not FROZEN:
    MONITOR = [python, str(REPO / 'src' / 'monitor.py')]


def is_snap(path):
    executable = Path(path)
    if '/snap/' in path or '/snap/' in str(executable.resolve()):
        return True
    try:
        with executable.open('rb') as handle:
            head = handle.read(1024)
    except OSError:
        return False
    return head.startswith(b'#!') and b'snap' in head.lower()


def browser_options(pw):
    if WINDOWS:
        return {'channel': CHANNEL}
    # One full Chromium handles both interactive queries and headless authentication.
    if not os.access(pw.chromium.executable_path, os.X_OK):
        snap = None
        for path in ('/usr/bin/google-chrome-stable', '/usr/bin/google-chrome',
                     '/usr/bin/microsoft-edge-stable', '/usr/bin/microsoft-edge', '/usr/bin/chromium',
                     '/usr/bin/chromium-browser', '/snap/bin/chromium'):
            if os.path.isfile(path) and os.access(path, os.X_OK):
                if is_snap(path):
                    snap = snap or path
                    continue
                return {'executable_path': path}
        if snap:
            return {'executable_path': snap}
    return {'channel': 'chromium'}
