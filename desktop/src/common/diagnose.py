"""Read-only SEU-WLAN probes shared by both desktops."""
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import json
import re
from urllib.request import getproxies

from backend import probes
from common import SSID, UNKNOWN_WIFI

network = probes.network
octets = probes.octets
ping = probes.ping
wlan_events = probes.wlan_events
run = probes.run
PORTAL = 'https://w.seu.edu.cn/'
STATUS = PORTAL + 'drcom/chkstatus?callback=seucheck'
PROBE = 'http://www.msftconnecttest.com/connecttest.txt'
CAMPUS = 'https://www.seu.edu.cn/'
BACKUP = 'https://www.baidu.com/robots.txt'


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
    result.extend(probes.settings(data))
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


def main():
    print(json.dumps(sample(), ensure_ascii=False, indent=2))
