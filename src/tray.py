"""Windows notification area for the existing SEU-WLAN monitor."""
from datetime import datetime
import subprocess
import sys
import time

if sys.platform == 'win32':
    import win32api
    import win32con as c
    import win32event
    import win32gui as gui

from health import display_units
from runtime import ICON, PANEL

TITLE = 'NaiBox-东南大学校园网工具箱'
CLASS = 'SEU_WLAN_Tray_v1'
CALLBACK = (c.WM_APP + 1) if sys.platform == 'win32' else 0


def describe(data, now, *, details=False):
    if not data:
        return 'SEU-WLAN · 正在检测'
    stamp = datetime.fromisoformat(data['time'])
    state = '采样超时，请检查监测' if (now - stamp).total_seconds() > 45 else data['state']
    if not details:
        return 'SEU-WLAN · ' + state.split('，')[0]
    lines = [f"SEU-WLAN · {state}  {stamp:%H:%M:%S}"]
    if 'signal' in data:
        lines.append(f"信号 {display_units(data['signal'] or '—')}    网关 {display_units(data.get('ping') or '—')}")
    if 'account' in data:
        external = '备用站可达' if data.get('backup') == '200' else data.get('external', '—')
        lines.append(f"认证 {data['account']}    外网 {external}")
    return '\n'.join(lines)[:127]


def foreground(hwnd):
    try:
        gui.SetForegroundWindow(hwnd)
    except gui.error:
        pass  # Windows may deny focus to a background process.


def open_panel():
    window = gui.FindWindow(None, TITLE)
    if window:
        if gui.IsIconic(window):
            gui.ShowWindow(window, c.SW_RESTORE)
        foreground(window)
    else:
        subprocess.Popen(PANEL)


def popup(hwnd, tip, log):
    menu = gui.CreatePopupMenu()
    try:
        for line in tip.splitlines():
            gui.AppendMenu(menu, c.MF_GRAYED, 0, line)
        gui.AppendMenu(menu, c.MF_SEPARATOR, 0, '')
        gui.AppendMenu(menu, c.MF_STRING, 1, '打开 NaiBox')
        gui.AppendMenu(menu, c.MF_STRING, 2, '查看诊断日志')
        gui.SetMenuDefaultItem(menu, 1, False)
        foreground(hwnd)
        x, y = gui.GetCursorPos()
        choice = gui.TrackPopupMenu(menu, c.TPM_RETURNCMD | c.TPM_RIGHTBUTTON, x, y, 0, hwnd, None)
        gui.PostMessage(hwnd, c.WM_NULL, 0, 0)
    finally:
        gui.DestroyMenu(menu)
    if choice == 1:
        open_panel()
    elif choice == 2:
        subprocess.Popen(['notepad.exe', str(log)])


def run(stop, log, latest):
    created = gui.RegisterWindowMessage('TaskbarCreated')
    tip = ''
    opened = 0.0

    def handle(hwnd, msg, wp, lp):
        nonlocal tip, opened
        if msg == created:
            tip = ''  # Explorer restarted. Add the icon again.
        elif lp == c.WM_LBUTTONUP and time.monotonic() - opened > 1:
            opened = time.monotonic()
            open_panel()
        elif lp == c.WM_RBUTTONUP:
            popup(hwnd, describe(latest(), datetime.now(), details=True), log)
        return 0

    wc = gui.WNDCLASS()
    wc.hInstance = win32api.GetModuleHandle(None)
    wc.lpszClassName = CLASS
    wc.lpfnWndProc = {CALLBACK: handle, created: handle}
    gui.RegisterClass(wc)
    hwnd = gui.CreateWindow(CLASS, CLASS, 0, 0, 0, 0, 0, 0, 0, wc.hInstance, None)
    size = win32api.GetSystemMetrics(c.SM_CXSMICON)
    icon = gui.LoadImage(0, str(ICON), c.IMAGE_ICON, size, size, c.LR_LOADFROMFILE)
    flags = gui.NIF_ICON | gui.NIF_MESSAGE | gui.NIF_TIP
    try:
        while True:
            current = describe(latest(), datetime.now())
            if current != tip:
                try:
                    gui.Shell_NotifyIcon(gui.NIM_MODIFY if tip else gui.NIM_ADD,
                                         (hwnd, 1, flags, CALLBACK, icon, current))
                    tip = current
                except gui.error:
                    tip = ''  # Explorer can take a moment to start on sign-in.
            result = win32event.MsgWaitForMultipleObjects((stop,), False, 1500, c.QS_ALLINPUT)
            if result == win32event.WAIT_OBJECT_0 or gui.PumpWaitingMessages():
                break
    finally:
        try:
            gui.Shell_NotifyIcon(gui.NIM_DELETE, (hwnd, 1))
        finally:
            gui.DestroyIcon(icon)
            gui.DestroyWindow(hwnd)
            gui.UnregisterClass(CLASS, wc.hInstance)


if sys.platform != 'win32':
    from linux.tray import open_panel, run
