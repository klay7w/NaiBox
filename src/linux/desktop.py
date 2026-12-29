"""Ubuntu/XDG desktop integration: autostart, log viewer, Wi-Fi settings, and panel IPC."""
import os
from pathlib import Path
import shlex
import shutil
import socket
import subprocess
from threading import Thread

from linux import extract_icon_png
import runtime

AUTOSTART_DIR = Path(os.environ.get('XDG_CONFIG_HOME') or (Path.home() / '.config')) / 'autostart'
AUTOSTART_FILE = AUTOSTART_DIR / 'naibox.desktop'


def autostart_enabled(monitor_cmd):
    if not AUTOSTART_FILE.is_file():
        return False
    expected = 'Exec=' + shlex.join(monitor_cmd)
    try:
        lines = AUTOSTART_FILE.read_text('utf-8').splitlines()
    except OSError:
        return False
    return expected in lines


def set_autostart(enabled, monitor_cmd, icon_ico, local_dir):
    if not enabled:
        AUTOSTART_FILE.unlink(missing_ok=True)
        return
    icon_path = ''
    try:
        icon_path = str(extract_icon_png(icon_ico, Path(local_dir) / 'NaiBox.png'))
    except (OSError, ValueError):
        pass
    AUTOSTART_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        '[Desktop Entry]',
        'Type=Application',
        'Name=NaiBox',
        'Comment=东南大学校园网后台监测',
        'Exec=' + shlex.join(monitor_cmd),
    ]
    if icon_path:
        lines.append('Icon=' + icon_path)
    lines.extend([
        'Terminal=false',
        'X-GNOME-Autostart-enabled=true',
    ])
    tmp = AUTOSTART_FILE.with_suffix('.tmp')
    tmp.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    tmp.replace(AUTOSTART_FILE)


def open_log(log_path):
    target = Path(log_path)
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()
    subprocess.Popen(
        ['xdg-open', str(target)],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def open_wifi_settings():
    for cmd in (['gnome-control-center', 'wifi'], ['nm-connection-editor']):
        if shutil.which(cmd[0]):
            try:
                subprocess.Popen(
                    cmd,
                    start_new_session=True,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return True
            except OSError:
                continue
    return False


def panel_socket_path():
    xdg = os.environ.get('XDG_RUNTIME_DIR')
    if xdg:
        runtime_dir = Path(xdg)
        if runtime_dir.is_dir() and os.access(runtime_dir, os.W_OK | os.X_OK):
            return runtime_dir / 'naibox-panel.sock'
    return runtime.DATA / '.panel.sock'


def focus_existing_panel():
    path = panel_socket_path()
    if not path.exists():
        return False
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(0.5)
    try:
        sock.connect(str(path))
        sock.sendall(b'show')
        return True
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def start_panel_listener(on_show):
    path = panel_socket_path()
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    os.chmod(path, 0o600)
    server.listen(4)
    closed = [False]

    def _serve():
        while not closed[0]:
            try:
                conn, _ = server.accept()
            except OSError:
                break
            try:
                conn.settimeout(0.5)
                if conn.recv(16).startswith(b'show'):
                    on_show()
            except OSError:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    thread = Thread(target=_serve, daemon=True)
    thread.start()

    def cleanup():
        if closed[0]:
            return
        closed[0] = True
        try:
            server.close()
        except OSError:
            pass
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        thread.join(timeout=1)

    return cleanup
