"""Unix Domain Socket single-instance lock and instant stop signal (0% idle CPU)."""
import os
from pathlib import Path
import signal
import socket
from threading import Event, Thread

import runtime


def _socket_path():
    xdg = os.environ.get('XDG_RUNTIME_DIR')
    if xdg:
        runtime_dir = Path(xdg)
        if runtime_dir.is_dir() and os.access(runtime_dir, os.W_OK | os.X_OK):
            return runtime_dir / 'naibox-monitor.sock'
    return runtime.DATA / '.monitor.sock'


class StopSignal:
    def __init__(self, path, server):
        self.path = path
        self._server = server
        self._event = Event()
        self._closed = False
        self._thread = Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        while not self._closed:
            try:
                conn, _ = self._server.accept()
            except OSError:
                break
            try:
                conn.settimeout(0.5)
                data = conn.recv(16)
                if data.startswith(b'stop'):
                    self._event.set()
            except OSError:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def is_set(self):
        return self._event.is_set()

    def wait(self, timeout=None):
        return self._event.wait(timeout)

    def set(self):
        self._event.set()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._event.set()
        try:
            self._server.close()
        except OSError:
            pass
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass
        self._thread.join(timeout=1)


def running(stop=False):
    path = _socket_path()
    if not path.exists():
        return False
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(0.5)
    try:
        sock.connect(str(path))
        if stop:
            sock.sendall(b'stop')
        return True
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def acquire():
    path = _socket_path()
    if running():
        return None
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        server.bind(str(path))
        os.chmod(path, 0o600)
        server.listen(4)
    except OSError:
        server.close()
        return None

    signal_obj = StopSignal(path, server)

    def _handle_sig(signum, frame):
        signal_obj.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _handle_sig)
        except (ValueError, OSError):
            pass
    return signal_obj
