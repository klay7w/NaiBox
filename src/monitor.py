"""Sample and log network health before reconnecting or signing in."""
import json
import logging
from logging.handlers import RotatingFileHandler
import sys
from threading import Thread
import time
from datetime import datetime

if sys.platform == 'win32':
    import pywintypes
    import win32api
    import win32event
    _WLAN_LOG_ERRORS = (pywintypes.error,)
else:
    from linux import diagnose as linux_diagnose
    from linux import ipc as linux_ipc
    _WLAN_LOG_ERRORS = ()

import auth
import diagnose as net
import tray
import wireless
from runtime import DATA

STOP = r'Local\SEU_WLAN_Monitor_Stop_v1'
STATUS = DATA / 'status.json'
LOG = DATA / 'diagnosis.jsonl'
LAST = DATA / 'last-attempt'
logger = logging.getLogger('seu')


def record(**data):
    data.setdefault('time', datetime.now().astimezone().isoformat(timespec='seconds'))
    logger.info(json.dumps(data, ensure_ascii=False))


def stalled(data):
    if data.get('wifi') != net.SSID or not data.get('adapter'):
        return False
    if data.get('ip') == '':
        return True
    # HTTP replies (including redirects) and TLS errors are evidence of connectivity.
    failures = ('curl-6', 'curl-7', 'curl-28')
    return (data.get('ping') in ('无响应', '无网关')
            and data.get('account', '').removeprefix('未知/') in failures
            and all(data.get(k) in failures for k in ('external', 'backup', 'campus')))


class LinkRecovery:
    def __init__(self):
        self.adapter = self.pending = None
        self.since = self.last = self.retry_at = 0

    def check(self, data, now):
        if data.get('wifi') != '未连接或无法读取':
            self.pending = None
        if stalled(data):
            if self.adapter != data['adapter'] or now - self.last > 45:
                self.adapter = data['adapter']
                self.since = now
            self.last = now
            if now - self.since < 60:
                return
        else:
            self.adapter = None
            if not self.pending:
                return
        if now < self.retry_at:
            return
        try:
            # Only retry a connection we dropped. Never override a different network or profile.
            adapter = self.adapter
            self.adapter = None
            expected = wireless.status(self.pending)
            if self.pending and expected != self.pending:
                self.pending = None
                return
            if not self.pending and (expected.adapter != adapter or expected.ssid != net.SSID or not expected.auto):
                return
            self.retry_at = now + 300
            record(action='开始自动重连')
            if not self.pending:
                disconnected = wireless.change('disconnect', expected)
                if disconnected != expected._replace(ssid=''):
                    record(action='自动重连取消，无线状态已变化')
                    return
                self.pending = disconnected
            wireless.change('connect', self.pending)
            self.pending = None
            record(action='自动重连已连接 Wi-Fi，等待联网复查')
        except (RuntimeError, OSError) as e:
            record(action='自动重连未完成/' + str(e))


def eligible(previous, current):
    return (previous.get('state') == current['state'] == '校园网账号离线'
            and current.get('wifi') == net.SSID and current.get('ip')
            and previous.get('adapter') == current.get('adapter')
            and previous.get('ip') == current['ip'] and auth.ENABLED.exists()
            and not auth.PAUSED.exists() and not auth.resume_at()
            and (not LAST.exists() or time.time() - LAST.stat().st_mtime > 300))


def attempt(data, stopping=lambda: False):
    # Pause before submitting so a crash or reboot cannot cause a login loop.
    auth.PAUSED.touch()
    LAST.touch()
    record(action='开始自动认证')
    try:
        result = auth.login(data['ip'], stopping, adapter=data.get('adapter'))
    except Exception as e:
        # Browser exceptions can include a URL with credentials. Never log details.
        result = '认证未完成/' + type(e).__name__
    record(action=result)
    check = net.sample()
    record(action='认证后复查', **check)
    if check.get('account') == '在线':
        auth.PAUSED.unlink(missing_ok=True)
    else:
        record(action='暂停自动认证，手动登录恢复或重新配置')
    return check


def _is_stopped(stop):
    if sys.platform == 'win32':
        return win32event.WaitForSingleObject(stop, 0) == 0
    return stop.is_set()


def _wait_stop(stop, delay):
    if sys.platform == 'win32':
        return win32event.WaitForSingleObject(stop, delay * 1000) == 0
    return stop.wait(delay)


def monitor(stop, watcher=None):
    logger.setLevel(logging.INFO)
    logger.addHandler(RotatingFileHandler(LOG, maxBytes=4_000_000, backupCount=4, encoding='utf-8'))
    record(action='启动监测')
    latest = None
    icon = Thread(target=tray.run, args=(stop, LOG, lambda: latest), daemon=True)
    icon.start()
    previous = {}
    recovery = LinkRecovery()
    since = time.time() - 30
    while True:
        start = time.time()
        try:
            data = net.sample()
            try:
                events = net.wlan_events(since) if watcher is None else watcher.drain()
                for event in events:
                    if watcher is not None or datetime.fromisoformat(event['time']).timestamp() <= start:
                        record(**event)
                        recovery.adapter = None
                        if event['event'] == '8001':
                            recovery.pending = None
                since = start
            except _WLAN_LOG_ERRORS as e:
                data['wlan_log_error'] = e.winerror
            record(**data)
            if data.get('account') == '在线':
                auth.PAUSED.unlink(missing_ok=True)
            if not _is_stopped(stop):
                recovery.check(data, time.monotonic())
                if eligible(previous, data):
                    latest = dict(data, time=datetime.now().isoformat(timespec='seconds'), state='正在自动认证')
                    data = attempt(data, lambda: _is_stopped(stop))
            previous = data
        except Exception as e:
            data = dict(state='采样异常/' + type(e).__name__)
            recovery.adapter = None
            previous = {}
            record(**data)
        latest = dict(data, time=datetime.now().isoformat(timespec='seconds'))
        tmp = STATUS.with_suffix('.tmp')
        tmp.write_text(json.dumps(latest, ensure_ascii=False), encoding='utf-8')
        try:
            tmp.replace(STATUS)
        except PermissionError:
            pass  # The status window may briefly hold the file open.
        delay = 4 if data['state'] == '校园网账号离线' else 10
        if _wait_stop(stop, delay):
            icon.join(timeout=2)
            record(action='停止监测')
            break


def running(stop=False):
    if sys.platform != 'win32':
        return linux_ipc.running(stop=stop)
    try:
        handle = win32event.OpenEvent(2, False, STOP)
    except pywintypes.error as e:
        if e.winerror == 2:
            return False
        raise
    if stop:
        win32event.SetEvent(handle)
    return True


def main():
    if '--stop' in sys.argv:
        running(stop=True)
    elif sys.platform == 'win32':
        event = win32event.CreateEvent(None, True, False, STOP)
        if win32api.GetLastError() != 183:
            monitor(event)
    else:
        stop = linux_ipc.acquire()
        if stop is not None:
            watcher = linux_diagnose.EventWatcher()
            try:
                monitor(stop, watcher)
            finally:
                watcher.close()
                stop.close()


if __name__ == '__main__':
    main()
