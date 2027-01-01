"""Read Linux connection details, traffic counters and gateway latency."""
import errno
import json
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from statistics import median

from common import SSID, UNKNOWN_WIFI
from linux.wireless import campus_profiles, interfaces, nm

WIRED_SUPPORTED = False


def run(name, *args):
    try:
        return subprocess.run([name, *args], env=dict(os.environ, LC_ALL='C'), capture_output=True, timeout=6, check=False)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess([], 28, b'')
    except FileNotFoundError:
        return subprocess.CompletedProcess([], 127, b'')


def link_info(adapter, bssid):
    reply = run('iw', 'dev', adapter, 'link')
    text = reply.stdout.decode('utf-8', 'replace')
    peer = re.search(r'^Connected to (\S+)', text, re.MULTILINE)
    if reply.returncode or not peer or peer[1].lower() != bssid.lower():
        return '', '', ''
    rates = {}
    modes = set()
    for direction, rate, flags in re.findall(r'(?im)^\s*(rx|tx) bitrate:\s*([\d.]+) MBit/s(.*)$', text):
        rates[direction.lower()] = rate
        modes.update(re.findall(r'\b(?:EHT-|HE-|VHT-)?MCS\b', flags))
    radio = next((name for flag, name in [('EHT-MCS','802.11be'), ('HE-MCS','802.11ax'),
                  ('VHT-MCS','802.11ac'), ('MCS','802.11n')] if flag in modes), '')
    return radio, rates.get('rx', ''), rates.get('tx', '')


def mac_mode(cfg):
    mode = cfg.get('802-11-wireless.cloned-mac-address', '')
    if not mode:
        mode = cfg.get('802-11-wireless.mac-address-randomization', '')
    if re.fullmatch(r'(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}', mode.replace(r'\:', ':')):
        return '指定地址'
    return {'random':'每次连接随机', 'stable':'稳定随机', 'stable-ssid':'按 SSID 稳定随机',
            'permanent':'使用硬件地址', 'preserve':'保留当前地址', 'always':'已开启',
            'never':'已关闭', 'default':'跟随系统设置'}.get(mode, '未确认')


def network(details=False, mode=None, adapter=None):
    try:
        devices = interfaces()
        data = devices[0]
        if data['wifi'] != SSID:
            return {'wifi': '其他网络' if any(d['wifi'] for d in devices) else '未连接或无法读取'}
        name = data['adapter']
        rows = nm('-f', 'GENERAL.CON-UUID,GENERAL.PRODUCT,IP4', 'device', 'show', name)
        cfg = dict(line.split(':', 1) for line in rows if ':' in line)
        if cfg.get('GENERAL.CON-UUID') != data['profile']:
            return {'wifi': UNKNOWN_WIFI}
        data.update(ip=cfg.get('IP4.ADDRESS[1]', '').split('/')[0], gateway=cfg.get('IP4.GATEWAY', ''))
        # An unreadable address must not trigger stalled-link recovery.
        if not data['ip'] and not any(k.startswith('IP4.') for k in cfg):
            return {'wifi': UNKNOWN_WIFI}
        if details:
            try:
                rows = nm('-f', 'ipv4.method,802-11-wireless.cloned-mac-address,802-11-wireless.mac-address-randomization',
                          'connection', 'show', 'uuid', data['profile'])
            except RuntimeError:
                rows = []
            profile = dict(line.split(':', 1) for line in rows if ':' in line)
            method = profile.get('ipv4.method')
            radio, rx, tx = link_info(name, data['bssid'])
            data.update(model=cfg.get('GENERAL.PRODUCT') or name, radio=radio, rx=rx, tx=tx,
                        dhcp='是' if method == 'auto' else '否' if method else '', mac=mac_mode(profile),
                        dns='、'.join(v for k,v in cfg.items() if k.startswith('IP4.DNS')))
        return data
    except (RuntimeError, OSError):
        return {'wifi': UNKNOWN_WIFI}


def wired_adapters():
    return []


def renew_wired(adapter):
    raise RuntimeError('Linux 暂不支持有线 DHCP 续租')


def settings(data):
    return [('随机硬件地址', data['mac']), ('DNS 服务器', data['dns'] or '未确认')]


def octets(adapter):
    if not adapter or '/' in adapter or adapter in ('.', '..'):
        return None
    folder = Path('/sys/class/net') / adapter / 'statistics'
    try:
        return tuple(int((folder / key).read_text()) for key in ('rx_bytes', 'tx_bytes'))
    except (OSError, ValueError):
        return None


def ping(ip, gateway):
    if not gateway:
        return '无网关', []
    reply = run('ping', '-4', '-n', '-I', ip, '-c', '3', '-W', '1', gateway)
    if b'3 packets transmitted' not in reply.stdout:
        return '探测失败', []
    values = [float(v) for v in re.findall(rb'time[=<]\s*(\d+(?:\.\d+)?)\s*ms', reply.stdout, re.I)]
    if not values:
        return ('无响应', [None] * 3) if b' 0 received' in reply.stdout else ('探测失败', [])
    delay = median(values)
    return ('<1ms' if delay < 1 else f'{delay:g}ms'), values + [None] * (3 - len(values))


def journal(start):
    # ponytail: cap the result for busy systems. Use journal cursors for longer histories.
    reply = run('journalctl', '-u', 'NetworkManager.service', '--no-pager', '-o', 'json',
                '--output-fields=MESSAGE,NM_CONNECTION,_PID', '--since', start, '-n', '5000',
                '--grep', 'device .*: (Activation: starting connection|state change:)')
    if reply.returncode == 1 and not reply.stderr:
        return b''  # journalctl --grep found no matches.
    if reply.returncode or (not reply.stdout and reply.stderr):
        raise OSError(errno.EIO, '无法读取 NetworkManager 日志')
    return reply.stdout


def wlan_events(since):
    # Most 10-second polls are empty. Fetch earlier activation context only for new transitions.
    if time.time() - since < 60 and not journal('@' + str(int(since))):
        return []
    active = {}
    events = []
    campus = None
    for line in journal('30 days ago').splitlines():
        try:
            entry = json.loads(line)
            stamp = int(entry['__REALTIME_TIMESTAMP']) / 1_000_000
            message = entry['MESSAGE']
            if not isinstance(message, str):
                continue
            device = re.search(r'device \(([^)]+)\): (.*)', message)
            if not device:
                continue
            key = entry['_BOOT_ID'], entry.get('_PID'), device[1]
            if not isinstance(key[0], str) or not isinstance(key[1], (str, type(None))):
                continue
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
        start = re.fullmatch(r"Activation: starting connection '.*' \(([^)]+)\)", device[2])
        if start:
            active[key] = start[1]
            continue
        state = re.match(r"state change: ([\w-]+) -> ([\w-]+) \(reason '([^']*)'", device[2])
        if not state:
            continue
        old, new, reason = state.groups()
        uuid = entry.get('NM_CONNECTION') or active.get(key)
        if isinstance(uuid, str):
            active[key] = uuid
        if new in ('disconnected', 'unavailable', 'unmanaged', 'failed', 'deactivating'):
            active.pop(key, None)
        if stamp <= since or not isinstance(uuid, str):
            continue
        if old == 'activated':
            code = '8003'
        elif new == 'activated':
            code = '8001'
        elif new == 'failed' and old != 'deactivating':
            code = '8002'
        else:
            continue
        if campus is None:
            try:
                campus = {p['connection.uuid'] for p in campus_profiles()}
            except RuntimeError as error:
                raise OSError(errno.EIO, '无法核实无线配置') from error
        if uuid in campus:
            try:
                when = datetime.fromtimestamp(stamp).astimezone()
            except (ValueError, OverflowError, OSError):
                continue
            events.append({'time': when.isoformat(timespec='microseconds'), 'adapter': device[1],
                           'event': code, 'source': 'NetworkManager', 'reason': '' if reason == 'none' else reason})
    return events
