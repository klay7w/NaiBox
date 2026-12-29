"""User-session integration without root or a systemd service."""
import fcntl
import os
import shutil
import subprocess
from pathlib import Path
from threading import Event, Thread

from linux.events import watch
from runtime import DATA, MONITOR

KEYSTORE = '系统密钥环 (Secret Service)'
WIFI_HINT = '请在系统网络设置中打开 Wi-Fi'
EventError = OSError
AUTOSTART = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'autostart/naibox.desktop'
LOCK = DATA / 'monitor.lock'
STOP = DATA / 'monitor.stop'


def panel_server(app):
    from PySide6.QtNetwork import QLocalServer, QLocalSocket

    display = os.environ.get('WAYLAND_DISPLAY') or os.environ.get('DISPLAY', '')
    name = f'naibox-{os.getuid()}-{display}'
    server = QLocalServer(app)
    # Linux abstract sockets disappear on exit, including after a crash.
    server.setSocketOptions(QLocalServer.SocketOption.AbstractNamespaceOption)
    if server.listen(name):
        return server
    client = QLocalSocket()
    client.setSocketOptions(QLocalSocket.SocketOption.AbstractNamespaceOption)
    client.connectToServer(name)
    if client.waitForConnected(500):
        client.disconnectFromServer()
        return None
    if not server.listen(name):
        raise OSError(server.errorString())
    return server


def watch_panel(server, window):
    def activate():
        server.nextPendingConnection().deleteLater()
        if window.isMinimized():
            window.showNormal()
        window.raise_()
        window.activateWindow()

    server.newConnection.connect(activate)


def running(stop=False):
    with LOCK.open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            if stop:
                STOP.touch()
            return True
    return False


def run(monitor, log, latest):
    with LOCK.open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        STOP.unlink(missing_ok=True)
        stop = Event()
        with watch() as events:
            if not os.environ.get('DISPLAY') and not os.environ.get('WAYLAND_DISPLAY'):
                monitor(stop, latest, events)
                return
            from linux import tray
            worker = Thread(target=monitor, args=(stop, latest, events))
            worker.start()
            try:
                tray.run(worker, log, lambda: latest.data)
            finally:
                stop.set()
                worker.join()


def wait(stop, seconds=0):
    for _ in range(seconds * 2):
        if STOP.exists() or stop.wait(.5):
            return True
    return STOP.exists() or stop.is_set()


def start():
    subprocess.Popen(MONITOR, start_new_session=True)


def open_wifi():
    if shutil.which('gnome-control-center'):
        subprocess.Popen(['gnome-control-center', 'wifi'])
    else:
        subprocess.Popen(['nm-connection-editor'])


def open_log(log):
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(log)))


def desktop_entry():
    def quote(arg):
        if '\n' in arg or '\r' in arg:
            raise OSError('无效的启动路径')
        arg = arg.replace('%', '%%')
        for char in '\\"$`':
            arg = arg.replace(char, '\\' + char)
        return '"' + arg.replace('\\', '\\\\') + '"'
    command = ' '.join(map(quote, MONITOR))
    return '[Desktop Entry]\nType=Application\nName=NaiBox\nExec=' + command + '\n'


def startup_enabled():
    return AUTOSTART.read_text('utf-8') == desktop_entry()


def autostart(checked):
    if checked:
        AUTOSTART.parent.mkdir(parents=True, exist_ok=True)
        AUTOSTART.write_text(desktop_entry(), encoding='utf-8')
    else:
        AUTOSTART.unlink(missing_ok=True)
