"""Read-only probes for SEU-WLAN on Windows."""
import ctypes
import re
import statistics
import struct
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

import win32api
import win32evtlog as evt
from common import SSID, UNKNOWN_WIFI

SYSTEM = Path(win32api.GetSystemDirectory())
NAME = 'Name|名称|名稱'
PROFILE = 'Profile|配置文件|設定檔'


def run(name, *args):
    try:
        return subprocess.run([SYSTEM / (name + '.exe'), *args], capture_output=True,
                              timeout=6, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess([], 28, b'')


def decode(raw):
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        return raw.decode('utf-16', 'replace')
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        return raw.decode('oem', 'replace')


def field(text, key):
    m = re.search(r'(?mi)^[ \t]*(?:' + key + r')[ \t]*[:：][ \t]*([^\r\n]*)', text)
    return m[1].strip() if m else ''


def octets(adapter):
    # netioapi.h MIB_IF_ROW2, 64-bit InOctets and OutOctets.
    api = ctypes.windll.iphlpapi
    entry = ctypes.create_string_buffer(1352)
    if not api.ConvertInterfaceAliasToLuid(adapter, entry) and not api.GetIfEntry2(entry):
        return struct.unpack_from('=Q64xQ', entry, 1208)


def adapters(raw):
    for part in re.split(r'(?mi)(?=^[ \t]*(?:' + NAME + r')[ \t]*[:：])', raw):
        name = field(part, NAME)
        if name:
            yield name, field(part, 'SSID'), part


def missing_ssid(ssid, part):
    return not ssid and field(part, 'State|状态|狀態').lower() in ('connected', '已连接', '已連線')


def network(details=False):
    result = run('netsh', 'wlan', 'show', 'interfaces')
    interfaces = list(adapters(decode(result.stdout)))
    if result.returncode or not interfaces:
        return {'wifi': UNKNOWN_WIFI}
    for name, ssid, part in interfaces:
        if ssid != SSID:
            continue
        cfg = run('netsh', 'interface', 'ipv4', 'show', 'addresses', 'name=' + name)
        if cfg.returncode or not cfg.stdout.strip():
            raise RuntimeError('无法读取无线 IPv4 配置')
        cfg = decode(cfg.stdout)
        ip = field(cfg, r'IP Address|IP *地址|IP *位址')
        dhcp = field(cfg, 'DHCP enabled|已启用 DHCP|DHCP 已启用|DHCP 已啟用|已啟用 DHCP')
        if not ip and not dhcp:
            raise RuntimeError('无法识别无线 IPv4 配置')
        data = dict(wifi=SSID, adapter=name, bssid=field(part, 'BSSID|AP BSSID'),
                    band=field(part, 'Band|频带|频段|波段|頻帶|頻段'),
                    signal=field(part, 'Signal|信号|訊號'), channel=field(part, 'Channel|频道|信道|通道|頻道'),
                    ip=ip, gateway=field(cfg, 'Default Gateway|默认网关|預設閘道'))
        if details:
            data.update(model=field(part, 'Description|描述|说明|說明'), radio=field(part, 'Radio type|无线电类型|無線電類型'),
                        rx=field(part, r'(?:Receive rate|接收速率).*?'), tx=field(part, r'(?:Transmit rate|传输速率|发送速率|傳輸速率).*?'),
                        dhcp=dhcp, profile=field(part, PROFILE))
        return data
    if any(missing_ssid(ssid, part) for _, ssid, part in interfaces):
        return {'wifi': UNKNOWN_WIFI}
    return dict(wifi='其他网络' if any(ssid for _, ssid, _ in interfaces) else '未连接或无法读取')


def settings(data):
    result = []
    name = data['adapter']
    profile = run('netsh','wlan','show','profile','name='+(data.get('profile') or SSID),'interface='+name)
    random_mac = field(decode(profile.stdout),'MAC 随机化|MAC Randomization|MAC 隨機化')
    result.append(('随机硬件地址',random_mac or '未确认'))
    dns = run('netsh','interface','ipv4','show','dnsservers','name='+name)
    servers = re.findall(r'\b(?:\d{1,3}\.){3}\d{1,3}\b',decode(dns.stdout))
    result.append(('DNS 服务器','、'.join(servers) or '未确认'))
    return result


def ping(ip, gateway):
    if not gateway:
        return '无网关', []
    reply = run('ping', '-4', '-S', ip, '-n', '3', '-w', '1000', gateway)
    return parse_ping(reply.stdout)


def parse_ping(output):
    # A failed command must not count as three missed replies.
    if not any(b'%' in line and re.findall(rb'= *([0-9]+)', line)[:1] == [b'3']
               for line in output.splitlines()):
        return '探测失败', []
    values = []
    for line in output.upper().splitlines():
        if b'TTL=' in line:
            match = re.search(rb'([<=])([0-9]+) *MS', line)
            if not match:
                return '探测失败', []
            values.append(0.5 if match[1] == b'<' else int(match[2]))
    if not values:
        return '无响应', [None] * 3
    median = statistics.median(values)
    return ('<1ms' if median < 1 else f'{median:g}ms'), values + [None] * (3 - len(values))


def wlan_events(since):
    # A brief disconnect can occur entirely between two samples.
    query = evt.EvtQuery('Microsoft-Windows-WLAN-AutoConfig/Operational',
                         evt.EvtQueryChannelPath | evt.EvtQueryReverseDirection,
                         '*[System[(EventID=8003 or EventID=8001 or EventID=8002)]]')
    events = []
    for e in iter_events(query):
        xml = ET.fromstring(evt.EvtRender(e, evt.EvtRenderEventXml))
        stamp = datetime.fromisoformat(xml.find('.//{*}TimeCreated').get('SystemTime'))
        if stamp.timestamp() <= since:
            break
        fields = {x.get('Name'): x.text for x in xml.findall('.//{*}Data')}
        if fields.get('SSID') == SSID:
            events.append(dict(time=stamp.astimezone().isoformat(timespec='milliseconds'),
                               event=xml.findtext('.//{*}EventID'), reason=fields.get('Reason', '')))
    return list(reversed(events))


def iter_events(query):
    while batch := evt.EvtNext(query, 64):
        yield from batch
