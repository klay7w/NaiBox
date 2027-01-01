"""Read-only probes for SEU-WLAN and wired Ethernet on Windows."""
import ctypes
import ipaddress
import re
import statistics
import struct
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

import win32api
import win32evtlog as evt
from common import SSID, UNKNOWN_WIFI, WIRED
import runtime

SYSTEM = Path(win32api.GetSystemDirectory())
WIRED_SUPPORTED = True
NAME = 'Name|名称|名稱'
PROFILE = 'Profile|配置文件|設定檔'
PROXY_NET = ipaddress.IPv4Network('198.18.0.0/15')
VIRTUAL_ADAPTER = re.compile(
    r'(?i)(?:loopback|环回|回环|迴圈|bluetooth|蓝牙|藍牙|vethernet|vmware|vmnet|'
    r'virtualbox|vbox|hyper-v|wsl|docker|tailscale|zerotier|wireguard|wintun|'
    r'openvpn|clash|mihomo|sing-box|radmin|hamachi|npcap|teredo|isatap|vpn|'
    r'\btun\d*\b|tun\d*$|\btap\d*\b|\butun\d*\b|wi-fi direct|本地连接\*|local area connection\*)'
)
IPV4_HEADER = re.compile(r'(?mi)^[ \t]*(?:Configuration for interface|接口|介面)[ \t]*["“]([^"”\r\n]+)["”]')
IPV4_IFACE = re.compile(r'^[ \t]*(\d+)[ \t]+(\d+)[ \t]+(\d+)[ \t]+(\S+)[ \t]+(.+?)[ \t]*$')


def run(name, *args, timeout=6):
    try:
        return subprocess.run([SYSTEM / (name + '.exe'), *args], capture_output=True,
                              timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW)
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


def format_link_speed(bps):
    if not bps or bps <= 0 or bps >= 2**63:
        return ''
    mbps = bps / 1_000_000
    return f'{int(mbps)} Mbps' if mbps.is_integer() else f'{mbps:g} Mbps'


def link_details(adapter):
    # netioapi.h MIB_IF_ROW2 (x64): Description[257] at 542, TransmitLinkSpeed at 1192, ReceiveLinkSpeed at 1200.
    if not adapter:
        return '', '', ''
    try:
        api = ctypes.windll.iphlpapi
        entry = ctypes.create_string_buffer(1352)
        if api.ConvertInterfaceAliasToLuid(adapter, entry) or api.GetIfEntry2(entry):
            return '', '', ''
        raw = entry.raw
        desc = raw[542:1056].decode('utf-16-le', 'ignore').split('\x00', 1)[0].strip()
        tx_bps, rx_bps = struct.unpack_from('<QQ', raw, 1192)
        return desc, format_link_speed(rx_bps), format_link_speed(tx_bps)
    except (OSError, ValueError, struct.error):
        return '', '', ''


def renew_wired(adapter):
    name = str(adapter or '').strip()
    if not name:
        raise RuntimeError('未指定有线网卡')
    result = run('ipconfig', '/renew', name, timeout=15)
    if result.returncode == 28:
        raise RuntimeError('DHCP 续租超时')
    if result.returncode:
        raise RuntimeError('DHCP 续租失败')
    return True


def adapters(raw):
    for part in re.split(r'(?mi)(?=^[ \t]*(?:' + NAME + r')[ \t]*[:：])', raw):
        name = field(part, NAME)
        if name:
            yield name, field(part, 'SSID'), part


def missing_ssid(ssid, part):
    return not ssid and field(part, 'State|状态|狀態').lower() in ('connected', '已连接', '已連線')


def _parse_ipv4(value):
    try:
        return ipaddress.IPv4Address(value.strip())
    except ValueError:
        return None


def valid_wired_ip(value):
    addr = _parse_ipv4(value)
    if addr is None:
        return False
    return not (addr.is_loopback or addr.is_unspecified or addr.is_link_local
                or addr.is_multicast or addr in PROXY_NET)


def is_virtual_adapter(name, ip='', gateway=''):
    if not name or VIRTUAL_ADAPTER.search(name):
        return True
    for raw in (ip, gateway):
        addr = _parse_ipv4(raw)
        if addr is not None and (addr.is_loopback or addr in PROXY_NET):
            return True
    return False


def parse_ipv4_addresses(raw):
    matches = list(IPV4_HEADER.finditer(raw))
    result = {}
    for index, match in enumerate(matches):
        name = match[1].strip()
        if not name:
            continue
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(raw)
        part = raw[start:end]
        metric_text = field(part, r'InterfaceMetric|接口跃点数|介面計量')
        result[name] = {
            'adapter': name,
            'ip': field(part, r'IP Address|IP *地址|IP *位址'),
            'gateway': field(part, 'Default Gateway|默认网关|預設閘道'),
            'dhcp': field(part, 'DHCP enabled|已启用 DHCP|DHCP 已启用|DHCP 已啟用|已啟用 DHCP'),
            'metric': int(metric_text) if metric_text.isdigit() else 9999,
        }
    return result


def parse_ipv4_interfaces(raw):
    result = {}
    for line in raw.splitlines():
        match = IPV4_IFACE.match(line)
        if not match:
            continue
        idx, metric, mtu, state, name = match.groups()
        name = name.strip()
        if not name:
            continue
        result[name] = {
            'idx': int(idx),
            'metric': int(metric),
            'mtu': int(mtu),
            'connected': state.lower() in ('connected', '已连接', '已連線'),
        }
    return result


def wlan_names():
    result = run('netsh', 'wlan', 'show', 'interfaces')
    if result.returncode:
        return set()
    return {name for name, _, _ in adapters(decode(result.stdout))}


def wired_candidates(connected_only=True):
    addr_reply = run('netsh', 'interface', 'ipv4', 'show', 'addresses')
    if_reply = run('netsh', 'interface', 'ipv4', 'show', 'interfaces')
    addrs = parse_ipv4_addresses(decode(addr_reply.stdout)) if not addr_reply.returncode and addr_reply.stdout.strip() else {}
    states = parse_ipv4_interfaces(decode(if_reply.stdout)) if not if_reply.returncode and if_reply.stdout.strip() else {}
    addresses_ok = not addr_reply.returncode and bool(addrs)
    if not addrs and not states:
        return []
    wifi = wlan_names()
    names = list(addrs)
    for name in states:
        if name not in addrs:
            names.append(name)
    candidates = []
    for order, name in enumerate(names):
        if name in wifi:
            continue
        info = addrs.get(name) or {'adapter': name, 'ip': '', 'gateway': '', 'dhcp': '', 'metric': 9999}
        if is_virtual_adapter(name, info['ip'], info['gateway']):
            continue
        state = states.get(name)
        connected = state['connected'] if state is not None else bool(info['ip'] and info['gateway'])
        has_route = addresses_ok and valid_wired_ip(info['ip']) and valid_wired_ip(info['gateway'])
        if connected_only and not connected:
            continue
        metric = state['metric'] if state is not None else info['metric']
        candidates.append({
            'adapter': name,
            'ip': info['ip'],
            'gateway': info['gateway'],
            'dhcp': info['dhcp'],
            'metric': metric,
            'connected': connected,
            'has_route': has_route,
            'addresses_ok': addresses_ok,
            '_order': order,
        })
    candidates.sort(key=lambda item: (
        not item['has_route'],
        not item['connected'],
        not valid_wired_ip(item['ip']),
        not bool(item['ip']),
        item['metric'],
        item['_order'],
    ))
    return candidates


def wired_adapters():
    return [item['adapter'] for item in wired_candidates(connected_only=False)]


def wired_network(details=False, adapter=None):
    preferred = runtime.wired_adapter() if adapter is None else adapter
    candidates = wired_candidates(connected_only=True)
    if preferred:
        match = next((item for item in candidates if item['adapter'] == preferred), None)
    else:
        match = candidates[0] if candidates else None
    if not match:
        return {'mode': 'wired', 'wifi': '未连接有线网络'}
    data = dict(mode='wired', wifi=WIRED, adapter=match['adapter'], bssid='', band='',
                signal='', channel='', ip=match['ip'], gateway=match['gateway'],
                has_route=match['has_route'], addresses_ok=match['addresses_ok'])
    if details:
        desc, rx, tx = link_details(match['adapter'])
        data.update(model=desc or match['adapter'], radio='', rx=rx, tx=tx,
                    link_speed=rx or tx, dhcp=match['dhcp'], profile='')
    return data


def network(details=False, mode=None, adapter=None):
    if (mode or runtime.connection_mode()) == 'wired':
        return wired_network(details=details, adapter=adapter)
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
    if data.get('mode') != 'wired' and data.get('wifi') != WIRED:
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
