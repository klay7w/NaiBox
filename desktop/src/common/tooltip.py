from datetime import datetime

from common import is_wired
from common.health import display_units
import runtime

TITLE = 'NaiBox-东南大学校园网工具箱'


def describe(data, now, *, details=False):
    wired = runtime.connection_mode() == 'wired' if not data else is_wired(data)
    prefix = '有线校园网' if wired else 'SEU-WLAN'
    if not data:
        return f'{prefix} · 正在检测'
    stamp = datetime.fromisoformat(data['time'])
    state = '采样超时，请检查监测' if (now - stamp).total_seconds() > runtime.stale_after() else data['state']
    if not details:
        return f'{prefix} · ' + state.split('，')[0]
    lines = [f"{prefix} · {state}  {stamp:%H:%M:%S}"]
    if wired:
        if data.get('adapter') or data.get('ping'):
            lines.append(f"网卡 {data.get('adapter') or '—'}    网关 {display_units(data.get('ping') or '—')}")
    elif 'signal' in data:
        lines.append(f"信号 {display_units(data['signal'] or '—')}    网关 {display_units(data.get('ping') or '—')}")
    if 'account' in data:
        external = '备用站可达' if data.get('backup') == '200' else data.get('external', '—')
        lines.append(f"认证 {data['account']}    外网 {external}")
    return '\n'.join(lines)[:127]
