"""Read-only network probes and passive NetworkManager monitoring for Linux/Ubuntu."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import os
from pathlib import Path
import re
import statistics
import subprocess
from threading import Lock, Thread
from urllib.request import getproxies

PORTAL = 'https://w.seu.edu.cn/'
STATUS = PORTAL + 'drcom/chkstatus?callback=seucheck'
PROBE = 'http://www.msftconnecttest.com/connecttest.txt'
SSID = 'SEU-WLAN'
UNKNOWN_WIFI = '无线状态未知'
CAMPUS = 'https://www.seu.edu.cn/'
BACKUP = 'https://www.baidu.com/robots.txt'

_MONITOR_USING = re.compile(r"^([^:]+):\s+using connection\s+'(.*)'\s*$")
_MONITOR_STATE = re.compile(r'^([^:]+):\s+(connected|disconnected|unavailable|connection failed)\s*$')


def _clean_env():
    env = os.environ.copy()
    env['LC_ALL'] = 'C'
    env['LANG'] = 'C'
    return env


def split_terse(line):
    """Split an `nmcli -t` line on unescaped colons and unescape \\: and \\\\."""
    parts = []
    current = []
    i = 0
    length = len(line)
    while i < length:
        ch = line[i]
        if ch == '\\' and i + 1 < length and line[i + 1] in (':', '\\'):
            current.append(line[i + 1])
            i += 2
            continue
        if ch == ':':
            parts.append(''.join(current))
            current = []
        else:
            current.append(ch)
        i += 1
    parts.append(''.join(current))
    return parts


def run(name, *args, timeout=6):
    try:
        return subprocess.run(
            [name, *args],
            capture_output=True,
            timeout=timeout,
            env=_clean_env(),
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess([], 28, b'')
    except FileNotFoundError:
        return subprocess.CompletedProcess([], 127, b'', b'command not found')


def decode(raw):
    return (raw or b'').decode('utf-8', 'replace')


def octets(adapter):
    if not adapter or '/' in adapter or '\\' in adapter or '..' in adapter:
        return None
    stats = Path('/sys/class/net') / adapter / 'statistics'
    try:
        rx = int((stats / 'rx_bytes').read_text('ascii').strip())
        tx = int((stats / 'tx_bytes').read_text('ascii').strip())
        return rx, tx
    except (OSError, ValueError):
        return None


def _freq_to_band(freq_mhz):
    if not freq_mhz:
        return ''
    if freq_mhz >= 5925:
        return '6 GHz'
    if freq_mhz >= 4900:
        return '5 GHz'
    if freq_mhz >= 2400:
        return '2.4 GHz'
    return ''


def _parse_freq(text):
    m = re.search(r'(\d{4,5})', text or '')
    return int(m[1]) if m else 0


def _parse_iw_link(text):
    info = {}
    if not text or 'Not connected.' in text:
        return info
    m = re.search(r'(?mi)^\s*Connected to\s+([0-9a-f:]{17})', text)
    if m:
        info['bssid'] = m[1].upper()
    m = re.search(r'(?m)^\s*SSID:\s*(.+)$', text)
    if m:
        info['ssid'] = m[1].strip()
    m = re.search(r'(?m)^\s*freq:\s*(\d+)', text)
    if m:
        info['freq'] = int(m[1])
    m = re.search(r'(?m)^\s*rx bitrate:\s*([0-9.]+)\s*MBit/s', text)
    if m:
        info['rx'] = m[1]
    m = re.search(r'(?m)^\s*tx bitrate:\s*([0-9.]+)\s*MBit/s', text)
    if m:
        info['tx'] = m[1]
    return info


def _iw_link(dev):
    reply = run('iw', 'dev', dev, 'link')
    if reply.returncode:
        return {}
    return _parse_iw_link(decode(reply.stdout))


def _wifi_devices():
    """Return list of (device, state, connection) for Wi-Fi devices, or None on error."""
    reply = run('nmcli', '-t', '-f', 'DEVICE,TYPE,STATE,CONNECTION', 'device')
    if reply.returncode:
        return None
    devices = []
    for line in decode(reply.stdout).splitlines():
        if not line.strip():
            continue
        fields = split_terse(line)
        if len(fields) < 4:
            continue
        dev, kind, state, con = fields[0], fields[1], fields[2], fields[3]
        if kind == 'wifi':
            devices.append((dev, state, con))
    return devices


def _connection_props(con_name):
    reply = run(
        'nmcli', '-t', '-f',
        '802-11-wireless.ssid,ipv4.method,802-11-wireless.mac-address-randomization',
        'connection', 'show', con_name,
    )
    if reply.returncode:
        return {}
    props = {}
    for line in decode(reply.stdout).splitlines():
        parts = split_terse(line)
        if len(parts) >= 2:
            props[parts[0]] = ':'.join(parts[1:])
    return props


def _device_show(dev):
    reply = run(
        'nmcli', '-t', '-f',
        'IP4.ADDRESS,IP4.GATEWAY,IP4.DNS,GENERAL.PRODUCT',
        'device', 'show', dev,
    )
    if reply.returncode or not reply.stdout.strip():
        return None
    info = {'dns': []}
    for line in decode(reply.stdout).splitlines():
        parts = split_terse(line)
        if len(parts) < 2:
            continue
        key, val = parts[0], ':'.join(parts[1:]).strip()
        if not val or val == '--':
            continue
        if key.startswith('IP4.ADDRESS') and 'ip' not in info:
            info['ip'] = val.split('/', 1)[0]
        elif key == 'IP4.GATEWAY' and 'gateway' not in info:
            info['gateway'] = val
        elif key.startswith('IP4.DNS'):
            info['dns'].append(val)
        elif key == 'GENERAL.PRODUCT':
            info['model'] = val
    return info


def _active_wifi_info(dev):
    """Query cached active AP info via nmcli with --rescan no (never triggers active scanning)."""
    reply = run(
        'nmcli', '-t', '-f',
        'ACTIVE,SSID,BSSID,FREQ,CHAN,SIGNAL,RATE',
        'device', 'wifi', 'list', 'ifname', dev, '--rescan', 'no',
    )
    if reply.returncode:
        return {}
    for line in decode(reply.stdout).splitlines():
        fields = split_terse(line)
        if len(fields) >= 7 and fields[0].lower() in ('yes', 'y'):
            return {
                'ssid': fields[1],
                'bssid': fields[2].upper(),
                'freq': _parse_freq(fields[3]),
                'channel': fields[4],
                'signal': (fields[5] + '%') if fields[5].isdigit() else fields[5],
                'rate': fields[6],
            }
    return {}


def network(details=False):
    devices = _wifi_devices()
    if devices is None or not devices:
        return {'wifi': UNKNOWN_WIFI}

    other_connected = False
    for dev, state, con in devices:
        if state != 'connected' or not con:
            continue
        props = _connection_props(con)
        active_ssid = props.get('802-11-wireless.ssid', '')
        ap = _active_wifi_info(dev) if active_ssid in ('', SSID) else {}
        if not active_ssid:
            active_ssid = ap.get('ssid', '')
        if active_ssid != SSID:
            if active_ssid or state == 'connected':
                other_connected = True
            continue

        cfg = _device_show(dev)
        if cfg is None:
            raise RuntimeError('无法读取无线 IPv4 配置')
        ip = cfg.get('ip', '')
        method = props.get('ipv4.method', '')
        dhcp = '是' if method == 'auto' else '否' if method else ''
        if not ip and not dhcp:
            raise RuntimeError('无法识别无线 IPv4 配置')

        iw = _iw_link(dev) if (details or not ap.get('freq') or not ap.get('bssid')) else {}
        freq = ap.get('freq') or iw.get('freq') or 0
        band = _freq_to_band(freq)
        bssid = ap.get('bssid') or iw.get('bssid') or ''
        data = dict(
            wifi=SSID,
            adapter=dev,
            bssid=bssid,
            band=band,
            signal=ap.get('signal', ''),
            channel=ap.get('channel', ''),
            ip=ip,
            gateway=cfg.get('gateway', ''),
        )
        if details:
            rate = ap.get('rate', '')
            data.update(
                model=cfg.get('model', ''),
                radio='802.11' if band else '',
                rx=iw.get('rx', '') or rate.replace(' Mbit/s', '').strip(),
                tx=iw.get('tx', '') or rate.replace(' Mbit/s', '').strip(),
                dhcp=dhcp,
                profile=con,
                dns=cfg.get('dns', []),
                random_mac=props.get('802-11-wireless.mac-address-randomization', ''),
            )
        return data

    return dict(wifi='其他网络' if other_connected else '未连接或无法读取')


def checkup(title):
    import diagnose as diag

    data = diag.network(details=True)
    if data['wifi'] == UNKNOWN_WIFI:
        return [('无线网络', UNKNOWN_WIFI)]
    if data['wifi'] != SSID:
        return [('无线网络', '未连接 SEU-WLAN')]
    result = [
        (label, data.get(key) or '—')
        for key, label in [
            ('model', '网卡'), ('radio', '无线协议'), ('band', '频段'),
            ('channel', '信道'), ('signal', '信号'), ('bssid', '接入点'),
            ('rx', '接收速率 (Mbps)'), ('tx', '发送速率 (Mbps)'),
            ('ip', 'IPv4'), ('gateway', '默认网关'), ('dhcp', 'DHCP'),
        ]
    ]
    if title == '连接详情':
        return result

    rand_raw = str(data.get('random_mac', '')).strip().lower()
    rand_map = {'default': '系统默认', '0': '关闭', 'never': '关闭', '1': '开启', 'always': '开启', '2': '开启'}
    random_mac = rand_map.get(rand_raw, rand_raw or '未确认')
    result.append(('随机硬件地址', random_mac))
    servers = data.get('dns') or []
    result.append(('DNS 服务器', '、'.join(servers) or '未确认'))
    result.append(('系统代理', '已配置' if any(k in getproxies() for k in ('http', 'https', 'all')) else '未检测到'))

    ip = data['ip']
    if not ip or ip.startswith('169.254.'):
        return result + [('地址异常', '检查 DHCP 与无线连接')]

    def test(url):
        code = diag.fetch(ip, url)[0]
        return {'curl-6': '域名解析失败', 'curl-28': '连接超时', 'curl-60': '证书异常', '200': '可达'}.get(code, code)

    with ThreadPoolExecutor(5) as pool:
        tests = [pool.submit(test, url) for url in (PORTAL, CAMPUS, BACKUP)]
        status = pool.submit(diag.account, ip)
        gw = pool.submit(diag.ping, ip, data['gateway'])
        v6 = run('curl', '-q', '-6', '--noproxy', '*', '-s', '--max-time', '4', '-I', CAMPUS)
    codes = [t.result() for t in tests]
    resolved = '解析失败' if '域名解析失败' in codes else '已解析' if all(c == '可达' for c in codes) else '未确认'
    return result + [
        ('域名解析', resolved), ('网关响应', gw.result()[0]), ('校园网账号', status.result()),
        ('认证页', codes[0]), ('校内站点', codes[1]), ('外网站点', codes[2]),
        ('系统 IPv6 · 校内站点', '可达' if not v6.returncode else '未确认'),
    ]


def ping(ip, gateway):
    if not gateway:
        return '无网关', []
    reply = run('ping', '-4', '-I', ip, '-c', '3', '-W', '1', gateway)
    return parse_ping(reply.stdout)


def parse_ping(output):
    text = decode(output)
    if not re.search(r'\b3 packets transmitted\b', text):
        return '探测失败', []
    values = []
    for line in text.splitlines():
        if 'ttl=' in line.lower():
            match = re.search(r'time[=<]\s*([0-9]+(?:\.[0-9]+)?)\s*ms', line, re.I)
            if not match:
                return '探测失败', []
            val = float(match[1])
            values.append(0.5 if val < 1 else round(val, 2))
    if not values:
        return '无响应', [None] * 3
    median = statistics.median(values)
    return ('<1ms' if median < 1 else f'{median:g}ms'), values + [None] * (3 - len(values))


def fetch(ip, url):
    r = run('curl', '-q', '-4', '--noproxy', '*', '--interface', ip, '-s',
            '--max-time', '4', '--max-filesize', '262144', '-w', '%{http_code}', url)
    if r.returncode:
        return 'curl-' + str(r.returncode), b''
    return r.stdout[-3:].decode('ascii', 'replace'), r.stdout[:-3]


def wlan_events(since):
    # Panel does not scan journalctl on Linux; live events come from EventWatcher in monitor.py.
    return []


def parse_monitor_line(line, state, resolve_campus, *, stamp=None):
    """Parse one line from `nmcli monitor` and update device state dict.

    `state` maps device -> {'con': str, 'campus': bool, 'connected': bool}.
    `resolve_campus(con_name)` returns True if the NetworkManager profile targets SEU-WLAN.
    """
    text = line.strip()
    if not text:
        return None
    now = stamp or datetime.now().astimezone().isoformat(timespec='milliseconds')

    m = _MONITOR_USING.match(text)
    if m:
        dev, con = m[1].strip(), m[2]
        is_campus = bool(resolve_campus(con))
        entry = state.setdefault(dev, {'con': '', 'campus': False, 'connected': False})
        entry['con'] = con
        entry['campus'] = is_campus
        return None

    m = _MONITOR_STATE.match(text)
    if not m:
        return None
    dev, status = m[1].strip(), m[2]
    entry = state.get(dev)
    if not entry:
        return None

    if status == 'connected':
        if entry['campus']:
            entry['connected'] = True
            return {'time': now, 'event': '8001', 'reason': entry['con']}
        entry['connected'] = False
        return None

    if status in ('disconnected', 'unavailable'):
        was_campus = entry['campus'] and entry['connected']
        entry['connected'] = False
        if was_campus:
            return {'time': now, 'event': '8003', 'reason': status}
        entry['campus'] = False
        entry['con'] = ''
        return None

    if status == 'connection failed':
        if entry['campus']:
            entry['connected'] = False
            return {'time': now, 'event': '8002', 'reason': status}
    return None


class EventWatcher:
    """Passive, blocking `nmcli monitor` watcher (0% idle CPU, zero disk log scanning)."""

    def __init__(self):
        self._lock = Lock()
        self._events = []
        self._state = {}
        self._proc = None
        self._closed = False
        self._thread = Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _is_campus_profile(self, con_name):
        if not con_name:
            return False
        props = _connection_props(con_name)
        return props.get('802-11-wireless.ssid') == SSID

    def _seed(self):
        devices = _wifi_devices() or []
        for dev, state, con in devices:
            if state == 'connected' and con:
                is_campus = self._is_campus_profile(con)
                self._state[dev] = {'con': con, 'campus': is_campus, 'connected': is_campus}

    def _loop(self):
        try:
            self._seed()
            if self._closed:
                return
            self._proc = subprocess.Popen(
                ['nmcli', 'monitor'],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                env=_clean_env(),
            )
            for line in self._proc.stdout:
                if self._closed:
                    break
                event = parse_monitor_line(line, self._state, self._is_campus_profile)
                if event:
                    with self._lock:
                        self._events.append(event)
        except OSError:
            pass
        finally:
            self._terminate_proc()

    def _terminate_proc(self):
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                except OSError:
                    pass

    def drain(self):
        with self._lock:
            items = self._events
            self._events = []
            return items

    def close(self):
        self._closed = True
        self._terminate_proc()
        self._thread.join(timeout=2)
