"""Read-only SEU campus network probes (Wi-Fi and wired Ethernet) shared by both desktops."""
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import json
import re
from urllib.request import getproxies

from backend import probes
from common import SSID, UNKNOWN_WIFI, WIRED, is_campus_link, is_wired
import runtime

network = probes.network
wired_adapters = getattr(probes, 'wired_adapters', lambda: [])
WIRED_SUPPORTED = bool(getattr(probes, 'WIRED_SUPPORTED', False))
octets = probes.octets
ping = probes.ping
wlan_events = probes.wlan_events
run = probes.run
PORTAL = 'https://w.seu.edu.cn/'
STATUS = PORTAL + 'drcom/chkstatus?callback=seucheck'
WIRED_PORTAL = 'http://10.9.10.100/'
WIRED_STATUS = WIRED_PORTAL + 'drcom/chkstatus?callback=seucheck'
PROBE = 'http://www.msftconnecttest.com/connecttest.txt'
CAMPUS = 'https://www.seu.edu.cn/'
BACKUP = 'https://www.baidu.com/robots.txt'


def resolve_wired_portal(ip='', choice=None):
    selected = runtime.wired_portal() if choice is None else choice
    if selected == 'nanjing':
        return PORTAL
    if selected == 'wuxi':
        return WIRED_PORTAL
    return WIRED_PORTAL if str(ip or '').startswith('10.9.') else PORTAL


def portal(wired=None, ip=''):
    if wired is None:
        wired = runtime.connection_mode() == 'wired'
    if not wired:
        return PORTAL
    return resolve_wired_portal(ip)


def supports_wired():
    return bool(getattr(probes, 'WIRED_SUPPORTED', False) and runtime.supports_wired())


def is_https_portal(url):
    return url == PORTAL and str(url).startswith('https://')


def auto_login_supported(wired=None, ip=''):
    return is_https_portal(portal(wired=wired, ip=ip))


def status_url(wired=None, ip=''):
    return portal(wired=wired, ip=ip) + 'drcom/chkstatus?callback=seucheck'


def checkup(title):
    data = network(details=True)
    wired = is_wired(data)
    if wired:
        if data.get('wifi') != WIRED:
            return [('有线网络', '未连接有线网络')]
        speed = data.get('link_speed') or data.get('rx') or data.get('tx') or ''
        portal_url = portal(True, ip=data.get('ip', ''))
        portal_label = '无锡校区 (10.9.10.100)' if portal_url == WIRED_PORTAL else '南京本部 (w.seu.edu.cn)'
        result = [('连接方式', '有线网络（以太网）'),
                  ('网卡', data.get('model') or data.get('adapter') or '—'),
                  ('协商速率', speed or '—'),
                  ('认证入口', portal_label),
                  ('IPv4', data.get('ip') or '—'),
                  ('默认网关', data.get('gateway') or '—'),
                  ('DHCP', data.get('dhcp') or '—')]
    else:
        if data['wifi'] == UNKNOWN_WIFI:
            return [('无线网络', UNKNOWN_WIFI)]
        if data['wifi'] != SSID:
            return [('无线网络', '未连接 SEU-WLAN')]
        result = [(name, data[key] or '—') for key, name in [('model', '网卡'), ('radio', '无线协议'), ('band', '频段'),
                  ('channel', '信道'), ('signal', '信号'), ('bssid', '接入点'), ('rx', '接收速率 (Mbps)'), ('tx', '发送速率 (Mbps)'),
                  ('ip', 'IPv4'), ('gateway', '默认网关'), ('dhcp', 'DHCP')]]
    if title == '连接详情':
        return result
    result.extend(probes.settings(data))
    result.append(('系统代理', '已配置' if any(k in getproxies() for k in ('http', 'https', 'all')) else '未检测到'))
    ip = data['ip']
    if data.get('addresses_ok') is False:
        return result + [('地址探测', '无法读取 IPv4 配置')]
    if not ip or ip.startswith('169.254.'):
        return result + [('地址异常', '检查 DHCP 与有线连接' if wired else '检查 DHCP 与无线连接')]
    def test(url):
        code = fetch(ip, url)[0]
        return {'curl-6': '域名解析失败', 'curl-28': '连接超时', 'curl-60': '证书异常', '200': '可达'}.get(code, code)
    with ThreadPoolExecutor(5) as pool:
        tests = [pool.submit(test, url) for url in (portal(wired, ip=ip), CAMPUS, BACKUP)]
        status = pool.submit(account, ip, wired=wired) if wired else pool.submit(account, ip)
        gw = pool.submit(ping, ip, data['gateway'])
        v6 = run('curl', '-q', '-6', '--noproxy', '*', '-s', '--max-time', '4', '-I', CAMPUS)
    codes = [t.result() for t in tests]
    resolved = '解析失败' if '域名解析失败' in codes else '已解析' if all(c == '可达' for c in codes) else '未确认'
    return result + [('域名解析', resolved), ('网关响应', gw.result()[0]), ('校园网账号', status.result()),
                     ('认证页', codes[0]), ('校内站点', codes[1]), ('外网站点', codes[2]),
                     ('系统 IPv6 · 校内站点', '可达' if not v6.returncode else '未确认')]


def fetch(ip, url):
    # Bind to campus interface IPv4, ignore proxy settings and never follow redirects.
    r = run('curl', '-q', '-4', '--noproxy', '*', '--interface', ip, '-s',
            '--max-time', '4', '--max-filesize', '262144', '-w', '%{http_code}', url)
    if r.returncode:
        return 'curl-' + str(r.returncode), b''
    return r.stdout[-3:].decode('ascii'), r.stdout[:-3]


def account(ip, *, wired=None):
    code, data = fetch(ip, status_url(wired, ip=ip))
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
    wired = is_wired(data)
    if wired:
        if data.get('wifi') != WIRED:
            return dict(data, state='未连接有线网络')
        if data.get('addresses_ok') is False:
            return dict(data, state='有线地址探测失败')
    else:
        if data['wifi'] == UNKNOWN_WIFI:
            return dict(data, state=UNKNOWN_WIFI)
        if data['wifi'] != SSID:
            return dict(data, state='未连接 SEU-WLAN')
    try:
        ip = str(ipaddress.IPv4Address(data['ip']))
    except ValueError:
        return dict(data, state='有线已连接，未获取 IPv4' if wired else '无线已连接，未获取 IPv4')
    if wired and ip.startswith('169.254.'):
        return dict(data, state='有线已连接，未获取有效 IPv4')
    with ThreadPoolExecutor(3) as pool:
        gw = pool.submit(ping, ip, data['gateway'])
        auth = pool.submit(account, ip, wired=wired) if wired else pool.submit(account, ip)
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
        return '网关及校内探测异常，检查有线链路' if is_wired(data) else '网关及校内探测异常，检查无线链路'
    return '外网异常，认证状态未知'


def main():
    print(json.dumps(sample(), ensure_ascii=False, indent=2))
