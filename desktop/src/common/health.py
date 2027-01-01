"""Local metrics, incident replay and recurrence analysis, independent of login decisions."""
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime
import json
import re
from statistics import median, fmean

from common import is_wired
import runtime

DAY = 86400
MONITOR_EVENTS = ('启动监测', '停止监测')


def display_units(text):
    return re.sub(r'(?<=\d)\s*(ms|%|[GM]Hz|[KMGT]B|元)$',r' \1',text)


def packets(row):
    if 'probes' in row:
        return row['probes']
    ping = row.get('ping', '')
    if ping == '无响应':
        return [None]
    if ping.endswith('ms'):
        return [0.5 if ping.startswith('<') else float(ping[:-2])]
    return []


def metrics(values):
    replies = [v for v in values if v is not None]
    return (median(replies) if replies else None,
            fmean(abs(a - b) for a, b in zip(replies, replies[1:])) if len(replies) > 1 else None,
            values.count(None) * 100 / len(values) if values else None)


def quality(row):
    delay, jitter, loss = row['metrics']
    if row['count'] < 3:
        return '样本不足'
    if delay is None or loss >= 30 or delay >= 300:
        return '网关响应不稳'
    if loss or delay >= 120 or (jitter or 0) >= 60:
        return '网关有波动'
    return '网关稳定'


def daily_summary(rows, midnight):
    connected = None
    unavailable = high = 0
    prior = None
    gap = runtime.stale_after()
    for r in rows:
        if r.get('event') == '8001':
            connected = r['ts']
        if r.get('event') == '8003' or r.get('state') in ('未连接 SEU-WLAN', '未连接有线网络'):
            connected = None
        if r.get('action') in MONITOR_EVENTS:
            prior = None
        if 'state' not in r:
            continue
        if prior and r['ts'] >= midnight and r['ts'] - prior['ts'] <= gap:
            interval = r['ts'] - max(prior['ts'], midnight)
            if 'external' in prior and not reachable(prior):
                unavailable += interval
            if (prior['metrics'][0] or 0) >= 300:
                high += interval
        prior = r
    return connected, unavailable, high


class History:
    """Only read new bytes between log rotations."""
    def __init__(self, path):
        self.path = path
        self.rows = []
        self.key = None
        self.offset = 0

    def read(self, now):
        path = self.path
        stat = path.stat()
        key = (stat.st_ino, datetime.fromtimestamp(now).date())
        if key != self.key or stat.st_size < self.offset:
            self.rows.clear()
            self.offset = 0
            for n in range(4, 0, -1):
                old = path.with_name(path.name + '.' + str(n))
                if old.exists():
                    self._append(old, 0, now)
            self.key = key
        self.offset = self._append(path, self.offset, now)
        return self.rows

    def _append(self, path, offset, now):
        with path.open('rb') as stream:
            stream.seek(offset)
            for line in stream:
                if not line.endswith(b'\n'):
                    break
                offset += len(line)
                try:
                    row = json.loads(line)
                    row['ts'] = datetime.fromisoformat(row['time']).timestamp()
                    if row['ts'] >= now - 30 * DAY:
                        self.rows.append(row)
                except (KeyError, ValueError, TypeError):
                    continue
        return offset


def combine(rows, wireless, now):
    events = {}
    samples = []
    for r in rows + wireless:
        if 'event' in r:
            t = datetime.fromisoformat(r['time']).timestamp()
            events[t, r['event'], r.get('adapter', '')] = dict(r, ts=t)
        else:
            samples.append(r)
    # Prefer the journal's reason when nmcli reported the same transition slightly later.
    live = defaultdict(deque)
    journal = defaultdict(deque)
    for key in sorted(events):
        row = events[key]
        source = row.get('source')
        if source in ('nmcli', 'NetworkManager') and row.get('adapter'):
            group = row['adapter'], row['event']
            (live if source == 'nmcli' else journal)[group].append(key)
    for group, keys in live.items():
        matches = journal[group]
        for key in keys:
            while matches and matches[0][0] < key[0] - 2:
                matches.popleft()
            if matches and matches[0][0] <= key[0] + 2:
                matches.popleft()
                del events[key]
    result = sorted((r for r in samples + list(events.values()) if now-30*DAY <= r['ts'] <= now),
                    key=lambda r: r['ts'])
    window = deque()
    last = None
    gap = runtime.stale_after()
    span = max(60, gap)
    for r in result:
        if r.get('event') == '8003' or r.get('action') in MONITOR_EVENTS:
            window.clear()
        if 'state' not in r:
            continue
        if last and (last.get('adapter') != r.get('adapter') or last.get('ip') != r.get('ip')
                     or last.get('gateway') != r.get('gateway')
                     or r['ts'] - last['ts'] > gap):
            window.clear()
        last = r
        while window and window[0][0] <= r['ts'] - span:
            window.popleft()
        window.extend((r['ts'], v) for v in packets(r))
        r['metrics'] = metrics([v for _, v in window])
        r['count'] = len(window)
    return result


def reachable(r):
    return r.get('external') == '正常' or r.get('backup') == '200'


def problem(r):
    if r['state'] == '无线状态未知':
        return r['state']
    if r['state'] in ('未连接 SEU-WLAN', '未连接有线网络'):
        return '未连接校园网'
    if r['state'] == '校园网账号离线':
        return '账号离线'
    if r.get('ip') == '' or (r.get('ip') or '').startswith('169.254.'):
        return '地址异常'
    if r['state'] in ('网关及校内探测异常，检查无线链路', '网关及校内探测异常，检查有线链路'):
        return '网关与校内失联'
    if r.get('external') == r.get('backup') == 'curl-6':
        return '域名解析异常'
    if not reachable(r):
        return '联网探测异常'
    if r.get('account') != '在线':
        return '认证查询超时' if r.get('account') == '未知/curl-28' else '认证待核实'
    if r.get('external') != '正常':
        return '主站异常'
    if quality(r) in ('网关响应不稳', '网关有波动'):
        return '网关波动'
    return ''


HINTS = {
    '网关与校内失联': '无线仍连接，但网关和校内探测均未成功。',
    '地址异常': '未获取可用的 IPv4 地址，请检查 DHCP。',
    '域名解析异常': '两个外网地址均未能解析，可运行网络体检。',
    '无线断开': '无线恢复后，还需确认外网是否可达。',
    '连接失败': '检查 Wi-Fi 信号和无线连接设置。',
    '未连接校园网': '等待连接 SEU-WLAN，期间不做主动探测。',
    '无线状态未知': '未能读取无线连接，请检查 Wi-Fi 开关和系统网络权限。',
    '账号离线': '确认离线后才会按设置尝试自动认证。',
    '认证查询超时': '外网可用，暂时查不到账号状态，无需重复登录。',
    '认证待核实': '外网可用，等待校方确认账号状态。',
    '主站异常': '主检测站点异常，备用站点确认外网可用。',
    '联网探测异常': '尚未确认联网，先检查无线连接和校内服务。',
    '网关波动': '外网可用，网关响应不稳可能影响实时应用。',
}


def describe(r):
    if 'event' in r:
        title, color = {'8003': ('无线断开', 'red'), '8002': ('连接失败', 'red'),
                        '8001': ('Wi-Fi 连接成功', 'blue')}[r['event']]
        return title, r.get('source', 'Windows ' + r['event']) + '  ' + (r.get('reason') or ''), color
    if 'state' not in r:
        return r['action'], '无线连接' if '自动重连' in r['action'] else '自动认证', 'blue'
    if 'account' not in r:
        return r['state'], '等待下一轮采样', 'orange'
    issue = problem(r)
    title = issue or '外网可达，账号在线'
    if title == '主站异常' and r['external'] == 'curl-28':
        title = '主站超时'
    if r.get('action'):
        title = r['action'] + ' · ' + title
    if is_wired(r):
        detail = f"有线 {r.get('adapter') or '—'}  ·  网关 {display_units(r.get('ping') or '—')}"
    else:
        detail = f"信号 {display_units(r.get('signal') or '—')}  ·  网关 {display_units(r.get('ping') or '—')}"
    if reachable(r):
        if r.get('backup') == '200':
            detail += '  ·  备用站可达'
        elif '外网可达' not in title:
            detail += '  ·  外网可达'
    elif r.get('campus') == '200':
        detail += '  ·  校内可达'
    else:
        detail += '  ·  内外网未确认'
    return title, detail, ('red' if not reachable(r) else 'orange' if issue else 'green')


@dataclass
class Incident:
    kind: str
    start: float
    points: list = field(default_factory=list)
    end: float | None = None

    @property
    def restored(self):
        last = self.points[-1]
        if self.kind in OUTAGES and reachable(last) and last['ts'] >= self.start:
            return last['ts']

    @property
    def automatic(self):
        return self.restored is not None and any(r.get('action') in ('开始自动重连','开始自动认证') for r in self.points)


OUTAGES = {'无线断开','连接失败','未连接校园网','账号离线','联网探测异常','地址异常','域名解析异常','网关与校内失联'}


def incidents(rows):
    result = []
    active = before = None
    gap = runtime.stale_after()
    for r in rows:
        t = r['ts']
        event = r.get('event')
        if r.get('action') in MONITOR_EVENTS:
            before = None
            active = None
            continue
        if active and t - active.points[-1]['ts'] > gap:
            active = None
        if event in ('8003', '8002'):
            if active and active.kind in OUTAGES:
                active.points.append(r)
                continue
            active = Incident(describe(r)[0], t)
            result.append(active)
            if before and t - before['ts'] <= gap:
                active.points.append(before)
            active.points.append(r)
            before = None
        elif event == '8001':
            if active and active.kind in OUTAGES:
                active.points.append(r)
                if active.kind in ('无线断开','连接失败') and not active.end:
                    active.end = t
        elif 'state' in r:
            kind = problem(r)
            if active:
                if active.kind in OUTAGES:
                    active.points.append(r)
                    if not reachable(r):
                        before = r
                        continue
                    if active.kind not in ('无线断开','连接失败'):
                        active.end = t
                    active = None
                elif active.kind != kind:
                    active.points.append(r)
                    active.end = t
                    active = None
            if kind and not active:
                active = Incident(kind, t)
                result.append(active)
                if before and t - before['ts'] <= gap:
                    active.points.append(before)
            if active:
                active.points.append(r)
            before = r
        elif active and r.get('action'):
            active.points.append(r)
    return result[::-1]


def transitions(incident):
    # Keep actions and WLAN events separate. Collapse only consecutive samples of the same state.
    groups = []
    previous = None
    for r in incident.points:
        key = None
        if 'state' in r and not r.get('action'):
            key = (problem(r), r.get('campus') == '200', r.get('ping') in ('无响应','无网关'))
        if key is not None and previous == key:
            groups[-1][1] += 1
        else:
            groups.append([r,1])
        previous = key
    return groups


def access_points(rows):
    groups = defaultdict(list)
    switches = []
    previous = None
    gap = runtime.stale_after()
    for r in rows:
        if r.get('action') in MONITOR_EVENTS or r.get('event') == '8003':
            previous = None
        if 'state' not in r:
            continue
        key = r.get('bssid')
        if key:
            groups[key].append(r)
            if (previous and previous.get('adapter') == r.get('adapter')
                    and r['ts'] - previous['ts'] <= gap and previous['bssid'] != key):
                switches.append((r['ts'], previous['bssid'], key))
        previous = r if key else None
    return groups, switches[::-1]


def chart_data(rows, events, first, days, mode):
    values = [0] * days
    hours = defaultdict(list)
    if mode in (0, 2, 3):
        totals = defaultdict(list)
        if mode == 0:
            points = ((r['ts'],1) for r in rows if r.get('event') == '8003')
        else:
            points = ((e.restored, e.restored-e.start) for e in events if e.restored and (mode == 3 or e.automatic))
        for t,value in points:
            totals[(datetime.fromtimestamp(t).date()-first).days].append(value)
        return [round(fmean(totals[i]),1) if mode == 3 and totals[i] else len(totals[i]) for i in range(days)]
    prev = None
    gap = runtime.stale_after()
    for r in rows:
        if r.get('action') in MONITOR_EVENTS:
            prev = None
        if 'state' not in r:
            continue
        dt = datetime.fromtimestamp(r['ts'])
        i = (dt.date()-first).days
        if mode == 5 and r['metrics'][0] is not None and 0 <= i < days:
            hours[i,dt.hour].append(r['metrics'][0])
        if prev and 0 < r['ts']-prev['ts'] <= gap and mode != 5:
            if (mode == 1 and 'external' in prev and not reachable(prev)) or (mode == 4 and (prev['metrics'][0] or 0) >= 300):
                last = datetime.fromtimestamp(prev['ts'])
                j = (last.date()-first).days
                if 0 <= j < days:
                    values[j] += min(r['ts'],last.replace(hour=0,minute=0,second=0,microsecond=0).timestamp()+DAY)-prev['ts']
                if i != j and 0 <= i < days:
                    values[i] += r['ts']-dt.replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
        prev = r
    if mode == 5:
        return [[median(hours[i,h]) if (i,h) in hours else None for h in range(24)] for i in range(days)]
    return values


def report(e):
    lines = ['SEU-WLAN 网络报修 · ' + e.kind, datetime.fromtimestamp(e.start).strftime('%Y-%m-%d %H:%M:%S')]
    previous = None
    for r in e.points:
        if r['ts'] < e.start:
            continue
        if 'event' in r:
            title = describe(r)[0]
        elif 'state' in r:
            title = problem(r) or '外网可达'
        else:
            title = next((a for a in ('开始自动认证','开始自动重连','校方已确认在线','自动重连未完成','认证未完成')
                          if r.get('action','').startswith(a)), None)
        if title and title != previous:
            lines.append(datetime.fromtimestamp(r['ts']).strftime('%H:%M:%S  ') + title)
            previous = title
    if e.restored:
        lines.append(f'首次确认外网恢复，耗时 {e.restored-e.start:.0f} 秒')
    return '\n'.join(lines)


def patterns(drops):
    times = [r['ts'] for r in drops if not any(s in (r.get('reason') or '').lower()
             for s in ('用户', 'user', 'manual'))]
    result = []
    minutes = Counter(datetime.fromtimestamp(t).minute for t in times)
    for minute, count in minutes.most_common():
        matches = [t for t in times if datetime.fromtimestamp(t).minute == minute]
        days = len({datetime.fromtimestamp(t).date() for t in matches})
        if days >= 3 and count >= len(times) * .08:
            result.append((f'第 {minute:02} 分钟', f'{days} 天 · {count} 次', matches))
    gaps = [(round((b - a) / 60), b) for a, b in zip(times, times[1:])
            if 300 <= b-a <= DAY and abs((b-a) - round((b-a)/60)*60) <= 10]
    for gap, count in Counter(g for g, _ in gaps).most_common():
        if count >= 3:
            span = f'{gap//60} 小时' if gap % 60 == 0 else f'{gap} 分钟'
            result.append((f'间隔约 {span}', f'{count} 组 · ±10 秒', [t for g,t in gaps if g == gap]))
    return result
