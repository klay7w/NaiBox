"""Playwright browser launcher preferring bundled Chromium, falling back to non-Snap Chrome/Edge."""
from pathlib import Path
import shutil

from playwright.sync_api import Error

CANDIDATES = (
    '/usr/bin/google-chrome-stable',
    '/usr/bin/google-chrome',
    '/usr/bin/microsoft-edge-stable',
    '/usr/bin/microsoft-edge',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
)
CANDIDATE_NAMES = (
    'google-chrome-stable',
    'google-chrome',
    'microsoft-edge-stable',
    'microsoft-edge',
    'chromium',
    'chromium-browser',
)


def _is_snap(path):
    p = Path(path)
    if '/snap/' in str(p):
        return True
    try:
        resolved = p.resolve()
    except OSError:
        return True
    if '/snap/' in str(resolved):
        return True
    try:
        with resolved.open('rb') as handle:
            head = handle.read(1024)
    except OSError:
        return True
    if head.startswith(b'#!') and b'snap' in head.lower():
        return True
    return False


def find_system_chromium():
    seen = set()
    paths = list(CANDIDATES)
    for name in CANDIDATE_NAMES:
        found = shutil.which(name)
        if found:
            paths.append(found)
    for raw in paths:
        if raw in seen:
            continue
        seen.add(raw)
        p = Path(raw)
        if not p.is_file():
            continue
        if _is_snap(p):
            continue
        return str(p)
    return None


def _is_missing_browser_error(exc):
    msg = str(exc)
    return (
        "Executable doesn't exist" in msg
        or 'Please run the following command to download new browsers' in msg
        or 'browserType.launch' in msg
    )


def launch(pw, **kwargs):
    try:
        return pw.chromium.launch(**kwargs)
    except Error as exc:
        if not _is_missing_browser_error(exc):
            raise
        exe = find_system_chromium()
        if not exe:
            raise
        fallback = {k: v for k, v in kwargs.items() if k != 'channel'}
        return pw.chromium.launch(executable_path=exe, **fallback)


def launch_persistent_context(pw, profile, **kwargs):
    try:
        return pw.chromium.launch_persistent_context(profile, **kwargs)
    except Error as exc:
        if not _is_missing_browser_error(exc):
            raise
        exe = find_system_chromium()
        if not exe:
            raise
        fallback = {k: v for k, v in kwargs.items() if k != 'channel'}
        return pw.chromium.launch_persistent_context(profile, executable_path=exe, **fallback)
