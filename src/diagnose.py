"""Read-only probes for SEU-WLAN on Windows."""
import ctypes
import ipaddress
import json
import re
import statistics
import struct
import subprocess
import sys
from urllib.request import getproxies
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

if sys.platform == 'win32':
    import win32api
    import win32evtlog as evt

    SYSTEM = Path(win32api.GetSystemDirectory())
PORTAL = 'https://w.seu.edu.cn/'
STATUS = PORTAL + 'drcom/chkstatus?callback=seucheck'
PROBE = 'http://www.msftconnecttest.com/connecttest.txt'
SSID = 'SEU-WLAN'
UNKNOWN_WIFI = '无线状态未知'
NAME = 'Name|名称|名稱'
PROFILE = 'Profile|配置文件|設定檔'
CAMPUS = 'https://www.seu.edu.cn/'
BACKUP = 'https://www.baidu.com/robots.txt'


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


def checkup(title):
    data = network(details=True)
    if data['wifi'] == UNKNOWN_WIFI:
        return [('无线网络',UNKNOWN_WIFI)]
    if data['wifi'] != SSID:
        return [('无线网络','未连接 SEU-WLAN')]
    result = [(name,data[key] or '—') for key,name in [('model','网卡'),('radio','无线协议'),('band','频段'),
              ('channel','信道'),('signal','信号'),('bssid','接入点'),('rx','接收速率 (Mbps)'),('tx','发送速率 (Mbps)'),
              ('ip','IPv4'),('gateway','默认网关'),('dhcp','DHCP')]]
    if title == '连接详情':
        return result
    name = data['adapter']
    profile = run('netsh','wlan','show','profile','name='+(data.get('profile') or SSID),'interface='+name)
    random_mac = field(decode(profile.stdout),'MAC 随机化|MAC Randomization|MAC 隨機化')
    result.append(('随机硬件地址',random_mac or '未确认'))
    dns = run('netsh','interface','ipv4','show','dnsservers','name='+name)
    servers = re.findall(r'\b(?:\d{1,3}\.){3}\d{1,3}\b',decode(dns.stdout))
    result.append(('DNS 服务器','、'.join(servers) or '未确认'))
    result.append(('系统代理','已配置' if any(k in getproxies() for k in ('http','https','all')) else '未检测到'))
    ip = data['ip']
    if not ip or ip.startswith('169.254.'):
        return result + [('地址异常','检查 DHCP 与无线连接')]
    def test(url):
        code = fetch(ip,url)[0]
        return {'curl-6':'域名解析失败','curl-28':'连接超时','curl-60':'证书异常','200':'可达'}.get(code,code)
    with ThreadPoolExecutor(5) as pool:
        tests = [pool.submit(test,url) for url in (PORTAL, CAMPUS, BACKUP)]
        status = pool.submit(account,ip)
        gw = pool.submit(ping,ip,data['gateway'])
        v6 = run('curl','-q','-6','--noproxy','*','-s','--max-time','4','-I',CAMPUS)
    codes = [t.result() for t in tests]
    resolved = '解析失败' if '域名解析失败' in codes else '已解析' if all(c=='可达' for c in codes) else '未确认'
    return result + [('域名解析',resolved),('网关响应',gw.result()[0]),('校园网账号',status.result()),
                     ('认证页',codes[0]),('校内站点',codes[1]),('外网站点',codes[2]),
                     ('系统 IPv6 · 校内站点','可达' if not v6.returncode else '未确认')]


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


def fetch(ip, url):
    # Bind to WLAN IPv4, ignore proxy settings and never follow redirects.
    r = run('curl', '-q', '-4', '--noproxy', '*', '--interface', ip, '-s',
            '--max-time', '4', '--max-filesize', '262144', '-w', '%{http_code}', url)
    if r.returncode:
        return 'curl-' + str(r.returncode), b''
    return r.stdout[-3:].decode('ascii'), r.stdout[:-3]


def account(ip):
    code, data = fetch(ip, STATUS)
    if code != '200':
        return '未知/' + code
    m = re.fullmatch(rb'\s*seucheck\((.*)\)\s*;?\s*', data, re.S)
    if not m:
        return '未知/非预期响应'
    try:
        result = json.loads(m[1].decode('gb18030', 'replace'))
        if isinstance(result, dict):
            return {'0': '离线', '1': '在线'}.get(str(result.get('result')), '未知')
    except ValueError:
        pass
    return '未知'


def external(ip):
    code, body = fetch(ip, PROBE)
    if code == '200' and body.strip() == b'Microsoft Connect Test':
        return '正常'
    if code == '200' or code.startswith('3'):
        return '疑似门户/' + code
    return code


def sample():
    data = network()
    if data['wifi'] == UNKNOWN_WIFI:
        return dict(data, state=UNKNOWN_WIFI)
    if data['wifi'] != SSID:
        return dict(data, state='未连接 SEU-WLAN')
    try:
        ip = str(ipaddress.IPv4Address(data['ip']))
    except ValueError:
        return dict(data, state='无线已连接，未获取 IPv4')
    with ThreadPoolExecutor(3) as pool:
        gw = pool.submit(ping, ip, data['gateway'])
        auth = pool.submit(account, ip)
        web = pool.submit(external, ip)
        data['ping'], data['probes'] = gw.result()
        data.update(account=auth.result(), external=web.result())
        if data['external'] != '正常':
            campus = pool.submit(fetch, ip, CAMPUS)
            data['backup'] = fetch(ip, BACKUP)[0]
            data['campus'] = campus.result()[0]
    data['state'] = classify(data)
    return data


def classify(data):
    if data['external'] == '正常' or data.get('backup') == '200':
        return '正常' if data['account'] == '在线' else '外网可达，认证状态待核实'
    if data['account'] == '离线':
        return '校园网账号离线'
    if data['account'] == '在线':
        return '账号在线，外网探测异常'
    if data['ping'] in ('无响应', '无网关') and data['campus'] != '200':
        return '网关及校内探测异常，检查无线链路'
    return '外网异常，认证状态未知'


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


if sys.platform != 'win32':
    from linux.diagnose import (checkup, fetch, network, octets, parse_ping,
                                ping, run, wlan_events)


if __name__ == '__main__':
    print(json.dumps(sample(), ensure_ascii=False, indent=2))
