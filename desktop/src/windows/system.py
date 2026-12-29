import os
import subprocess
import winreg

import pythoncom
import pywintypes
import win32api
import win32event
from runtime import MONITOR, PANEL
from win32com.propsys import propsys, pscon
from win32com.shell import shell
from windows import tray

STARTUP = subprocess.list2cmdline(MONITOR)
RUN = r'Software\Microsoft\Windows\CurrentVersion\Run'
KEY = 'SEU_WLAN_Monitor'
APP_ID = 'SEU.WLAN.NetworkAssistant'
KEYSTORE = 'Windows 凭据管理器'
WIFI_HINT = '请打开 Windows 设置 → 网络和 Internet → Wi-Fi'
EventError = pywintypes.error
STOP = r'Local\SEU_WLAN_Monitor_Stop_v1'


def running(stop=False):
    try:
        handle = win32event.OpenEvent(2, False, STOP)
    except pywintypes.error as e:
        if e.winerror == 2:
            return False
        raise
    if stop:
        win32event.SetEvent(handle)
    return True


def run(monitor, log, latest):
    event = win32event.CreateEvent(None, True, False, STOP)
    if win32api.GetLastError() != 183:
        icon = tray.start(event, log, lambda: latest.data)
        monitor(event, latest)
        icon.join(timeout=2)


def wait(stop, seconds=0):
    return win32event.WaitForSingleObject(stop, seconds * 1000) == 0


def start():
    subprocess.Popen(MONITOR, creationflags=subprocess.CREATE_NO_WINDOW)


def open_wifi():
    os.startfile('ms-settings:network-wifi')


def open_log(log):
    subprocess.Popen(['notepad.exe', str(log)])


def prepare(smoke):
    if not smoke and tray.gui.FindWindow(None, tray.TITLE):
        tray.open_panel()
        return False
    shell.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    return True


def taskbar_icon(window):
    from PySide6.QtWidgets import QApplication
    # Tell Explorer how to display and reopen this window independently of pythonw.exe.
    store = propsys.SHGetPropertyStoreForWindow(int(window.winId()),propsys.IID_IPropertyStore)
    properties = {
        pscon.PKEY_AppUserModel_RelaunchCommand: subprocess.list2cmdline(PANEL),
        pscon.PKEY_AppUserModel_RelaunchDisplayNameResource: tray.TITLE,
        pscon.PKEY_AppUserModel_RelaunchIconResource: str(tray.ICON)+',0',
        pscon.PKEY_AppUserModel_ID: APP_ID,
    }
    for key,value in properties.items():
        store.SetValue(key,propsys.PROPVARIANTType(value,pythoncom.VT_LPWSTR))

    def clear():
        for key in properties:
            store.SetValue(key,propsys.PROPVARIANTType(None,pythoncom.VT_EMPTY))
    QApplication.instance().aboutToQuit.connect(clear)


def startup_enabled():
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        return winreg.QueryValueEx(key, KEY)[0] == STARTUP


def autostart(checked):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        if checked:
            winreg.SetValueEx(key,KEY,0,winreg.REG_SZ,STARTUP)
        else:
            try:
                winreg.DeleteValue(key,KEY)
            except FileNotFoundError:
                pass
