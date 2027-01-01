"""Sample and log network health before reconnecting or signing in."""
from datetime import datetime
import json
import logging
from logging.handlers import RotatingFileHandler
import sys
import time
from types import SimpleNamespace

from backend import probes, system, wireless
from common import auth, diagnose as net
import runtime
from runtime import DATA

running = system.running
STATUS = DATA / 'status.json'
LOG = DATA / 'diagnosis.jsonl'
LAST = DATA / 'last-attempt'
logger = logging.getLogger('seu')


def record(**data):
    data.setdefault('time', datetime.now().astimezone().isoformat(timespec='seconds'))
    logger.info(json.dumps(data, ensure_ascii=False))


def stalled(data):
    if net.is_wired(data) or data.get('wifi') != net.SSID or not data.get('adapter'):
        return False
    if data.get('ip') == '':
        return True
    # HTTP replies (including redirects) and TLS errors are evidence of connectivity.
    failures = ('curl-6', 'curl-7', 'curl-28')
    return (data.get('ping') in ('无响应', '无网关')
            and data.get('account', '').removeprefix('未知/') in failures
            and all(data.get(k) in failures for k in ('external', 'backup', 'campus')))


def wired_stalled(data):
    if not net.is_wired(data) or data.get('wifi') != net.WIRED or not data.get('adapter'):
        return False
    if data.get('addresses_ok') is False:
        return False
    ip = data.get('ip') or ''
    if not ip or ip.startswith('169.254.'):
        return True
    failures = ('curl-6', 'curl-7', 'curl-28')
    if not data.get('gateway') and all(data.get(k) in failures for k in ('external', 'backup', 'campus')):
        return True
    return (data.get('ping') in ('无响应', '无网关')
            and data.get('account', '').removeprefix('未知/') in failures
            and all(data.get(k) in failures for k in ('external', 'backup', 'campus')))


class LinkRecovery:
    def __init__(self):
        self.adapter = self.pending = None
        self.since = self.last = self.retry_at = 0

    def check(self, data, now):
        if net.is_wired(data):
            self.pending = None
            if not runtime.wired_renew():
                self.adapter = None
                return
            if wired_stalled(data):
                if self.adapter != data['adapter'] or now - self.last > runtime.stale_after():
                    self.adapter = data['adapter']
                    self.since = now
                self.last = now
                if now - self.since < 60:
                    return
            else:
                self.adapter = None
                return
            if now < self.retry_at:
                return
            adapter = self.adapter
            self.adapter = None
            self.retry_at = now + 300
            record(action='开始有线 DHCP 续租')
            try:
                probes.renew_wired(adapter)
                record(action='有线 DHCP 续租已完成，等待联网复查')
            except (RuntimeError, OSError) as e:
                record(action='有线 DHCP 续租未完成/' + str(e))
            return
        if data.get('wifi') != '未连接或无法读取':
            self.pending = None
        if stalled(data):
            if self.adapter != data['adapter'] or now - self.last > runtime.stale_after():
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
            and net.is_campus_link(current) and previous.get('wifi') == current.get('wifi')
            and current.get('ip')
            and net.auto_login_supported(wired=net.is_wired(current), ip=current.get('ip', ''))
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


def monitor(stop, latest, events_since=net.wlan_events):
    logger.setLevel(logging.INFO)
    logger.addHandler(RotatingFileHandler(LOG, maxBytes=4_000_000, backupCount=4, encoding='utf-8'))
    record(action='启动监测')
    previous = {}
    recovery = LinkRecovery()
    since = time.time() - 30
    while True:
        start = time.time()
        try:
            data = net.sample()
            if net.is_wired(data):
                since = start
            else:
                try:
                    events = events_since(since)
                    for event in events:
                        if event.get('source') == 'nmcli' or datetime.fromisoformat(event['time']).timestamp() <= start:
                            record(**event)
                            recovery.adapter = None
                            if event['event'] == '8001':
                                recovery.pending = None
                    since = start
                except system.EventError as e:
                    data['wlan_log_error'] = getattr(e, 'winerror', None) or e.errno
            record(**data)
            if data.get('account') == '在线':
                auth.PAUSED.unlink(missing_ok=True)
            if not system.wait(stop):
                recovery.check(data, time.monotonic())
                if eligible(previous, data):
                    latest.data = dict(data, time=datetime.now().isoformat(timespec='seconds'), state='正在自动认证')
                    data = attempt(data, lambda: system.wait(stop))
            previous = data
        except Exception as e:
            data = dict(state='采样异常/' + type(e).__name__)
            recovery.adapter = None
            previous = {}
            record(**data)
        latest.data = dict(data, time=datetime.now().isoformat(timespec='seconds'))
        tmp = STATUS.with_suffix('.tmp')
        tmp.write_text(json.dumps(latest.data, ensure_ascii=False), encoding='utf-8')
        try:
            tmp.replace(STATUS)
        except PermissionError:
            pass  # The status window may briefly hold the file open.
        delay = 4 if data['state'] == '校园网账号离线' else runtime.poll_interval()
        if system.wait(stop, delay):
            record(action='停止监测')
            break


def main():
    if '--stop' in sys.argv:
        running(stop=True)
    else:
        system.run(monitor, LOG, SimpleNamespace(data=None))


if __name__ == '__main__':
    main()
