"""Standalone GTK3 / AppIndicator3 tray helper executed with system /usr/bin/python3.

Must remain compatible with Python 3.8+ (Ubuntu 20.04 system Python).
"""
import json
import os
import socket
import subprocess
import sys

import gi

gi.require_version('Gtk', '3.0')
from gi.repository import GLib, Gtk  # noqa: E402

AppIndicator = None
for _mod in ('AyatanaAppIndicator3', 'AppIndicator3'):
    try:
        gi.require_version(_mod, '0.1')
        if _mod == 'AyatanaAppIndicator3':
            from gi.repository import AyatanaAppIndicator3 as AppIndicator
        else:
            from gi.repository import AppIndicator3 as AppIndicator
        break
    except (ValueError, ImportError):
        continue

if AppIndicator is None:
    raise SystemExit(1)


def _open_panel(panel_cmd, panel_sock):
    if panel_sock and os.path.exists(panel_sock):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(0.5)
        try:
            sock.connect(panel_sock)
            sock.sendall(b'show')
            return
        except OSError:
            pass
        finally:
            try:
                sock.close()
            except OSError:
                pass
    try:
        subprocess.Popen(
            panel_cmd,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        pass


def _open_log(log_path):
    try:
        subprocess.Popen(
            ['xdg-open', log_path],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        pass


def _build_menu(details, panel_cmd, panel_sock, log_path):
    menu = Gtk.Menu()
    for line in (details or 'SEU-WLAN · 正在检测').splitlines():
        item = Gtk.MenuItem(label=line)
        item.set_sensitive(False)
        menu.append(item)
    menu.append(Gtk.SeparatorMenuItem())
    open_item = Gtk.MenuItem(label='打开 NaiBox')
    open_item.connect('activate', lambda *_: _open_panel(panel_cmd, panel_sock))
    menu.append(open_item)
    log_item = Gtk.MenuItem(label='查看诊断日志')
    log_item.connect('activate', lambda *_: _open_log(log_path))
    menu.append(log_item)
    menu.show_all()
    return menu


def main():
    if len(sys.argv) < 5:
        return 1
    icon_png = sys.argv[1]
    log_path = sys.argv[2]
    panel_cmd = json.loads(sys.argv[3])
    panel_sock = sys.argv[4]

    indicator = AppIndicator.Indicator.new(
        'naibox-seu-wlan',
        icon_png,
        AppIndicator.IndicatorCategory.APPLICATION_STATUS,
    )
    indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
    indicator.set_title('NaiBox')
    indicator.set_menu(_build_menu('', panel_cmd, panel_sock, log_path))

    buf = ['']

    def on_stdin(source, condition):
        if condition & GLib.IO_IN:
            chunk = os.read(source.fileno(), 4096)
            if not chunk:
                Gtk.main_quit()
                return False
            buf[0] += chunk.decode('utf-8', 'replace')
            while '\n' in buf[0]:
                line, buf[0] = buf[0].split('\n', 1)
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except ValueError:
                    continue
                tip = data.get('tip') or 'SEU-WLAN'
                details = data.get('details') or tip
                indicator.set_title(tip)
                indicator.set_menu(_build_menu(details, panel_cmd, panel_sock, log_path))
        if condition & (GLib.IO_HUP | GLib.IO_ERR):
            Gtk.main_quit()
            return False
        return True

    GLib.io_add_watch(sys.stdin, GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, on_stdin)
    Gtk.main()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
