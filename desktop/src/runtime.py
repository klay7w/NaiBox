"""Paths and launch commands shared by the panel, monitor and tray."""
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
WINDOWS = sys.platform == 'win32'
VERSION = '1.0.4' if WINDOWS else '1.1.0-beta.3'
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
CONNECTION = DATA / 'connection.json'
MODES = ('wifi', 'wired')
INTERVALS = (10, 30, 60)
DEFAULT_INTERVAL = 10
PORTALS = ('auto', 'nanjing', 'wuxi')
DEFAULT_PORTAL = 'auto'
WIRED_SUPPORTED = WINDOWS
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


def supports_wired():
    return bool(WIRED_SUPPORTED)


def connection_config():
    try:
        data = json.loads(CONNECTION.read_text(encoding='utf-8'))
        if isinstance(data, dict):
            mode = data.get('mode')
            adapter = data.get('adapter')
            raw_interval = data.get('interval', DEFAULT_INTERVAL)
            interval = raw_interval if type(raw_interval) is int and raw_interval in INTERVALS else DEFAULT_INTERVAL
            raw_portal = data.get('portal', DEFAULT_PORTAL)
            portal = raw_portal if isinstance(raw_portal, str) and raw_portal in PORTALS else DEFAULT_PORTAL
            raw_renew = data.get('wired_renew', False)
            renew = raw_renew if type(raw_renew) is bool else False
            if mode in MODES:
                if mode == 'wired' and not supports_wired():
                    mode = 'wifi'
                    adapter = ''
                return {'mode': mode, 'adapter': adapter.strip() if isinstance(adapter, str) else '',
                        'interval': interval, 'portal': portal, 'wired_renew': renew}
    except (OSError, ValueError):
        pass
    return {'mode': 'wifi', 'adapter': '', 'interval': DEFAULT_INTERVAL,
            'portal': DEFAULT_PORTAL, 'wired_renew': False}


def connection_mode():
    return connection_config()['mode']


def wired_adapter():
    return connection_config()['adapter']


def poll_interval():
    return connection_config()['interval']


def wired_portal():
    return connection_config()['portal']


def wired_renew():
    return connection_config()['wired_renew']


def stale_after(interval=None):
    gap = poll_interval() if interval is None else interval
    return max(45, gap * 2 + 15)


def save_connection(mode='wifi', adapter='', interval=None, portal=None, wired_renew=None):
    if mode not in MODES:
        raise ValueError('不支持的连接方式')
    if mode == 'wired' and not supports_wired():
        raise ValueError('当前平台不支持有线模式')
    existing = connection_config()
    if interval is None:
        interval = existing['interval']
    elif type(interval) is not int or interval not in INTERVALS:
        raise ValueError('不支持的监测间隔')
    if portal is None:
        portal = existing['portal']
    elif not isinstance(portal, str) or portal not in PORTALS:
        raise ValueError('不支持的认证入口')
    if wired_renew is None:
        wired_renew = existing['wired_renew']
    elif type(wired_renew) is not bool:
        raise ValueError('不支持的续租设置')
    payload = {'mode': mode, 'adapter': str(adapter or '').strip(), 'interval': interval,
               'portal': portal, 'wired_renew': wired_renew}
    CONNECTION.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONNECTION.with_suffix('.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(CONNECTION)
    return payload


def windows_edge():
    roots = (os.environ.get('PROGRAMFILES(X86)'), os.environ.get('PROGRAMFILES'), os.environ.get('LOCALAPPDATA'))
    for base in roots:
        if not base:
            continue
        candidate = Path(base) / 'Microsoft' / 'Edge' / 'Application' / 'msedge.exe'
        if candidate.is_file():
            return str(candidate)
    return None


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
        if CHANNEL:
            return {'channel': CHANNEL}
        executable = getattr(getattr(pw, 'chromium', None), 'executable_path', '')
        if (not executable or not os.path.isfile(executable)) and windows_edge():
            return {'channel': 'msedge'}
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
