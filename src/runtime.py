"""Paths and launch commands shared by the panel, monitor and tray."""
import os
from pathlib import Path
import sys

VERSION = '1.0.4'
ROOT = Path(__file__).resolve().parent
if sys.platform == 'win32':
    LOCAL = Path(os.environ['LOCALAPPDATA']) / 'SEU-WLAN'
    if getattr(sys, 'frozen', False):
        DATA = LOCAL
        ICON = ROOT / 'NaiBox.ico'
        DATA.mkdir(parents=True, exist_ok=True)
        PANEL = [sys.executable]
        MONITOR = [sys.executable, '--monitor']
        PROFILE = LOCAL / 'SelfServiceEdge'
        CHANNEL = 'msedge'
    else:
        DATA = ROOT.parent
        ICON = DATA / 'assets' / 'NaiBox.ico'
        pythonw = str(Path(sys.executable).with_name('pythonw.exe'))
        PANEL = [pythonw, str(ROOT / 'control.pyw')]
        MONITOR = [pythonw, str(ROOT / 'monitor.py')]
        PROFILE = LOCAL / 'SelfService'
        CHANNEL = None
else:
    LOCAL = Path(os.environ.get('XDG_DATA_HOME') or (Path.home() / '.local' / 'share')) / 'SEU-WLAN'
    DATA = ROOT.parent
    ICON = DATA / 'assets' / 'NaiBox.ico'
    PANEL = [sys.executable, str(ROOT / 'control.pyw')]
    MONITOR = [sys.executable, str(ROOT / 'monitor.py')]
    PROFILE = LOCAL / 'SelfService'
    CHANNEL = None
