from datetime import datetime

from common.health import display_units

TITLE = 'NaiBox-东南大学校园网工具箱'


def describe(data, now, *, details=False):
    if not data:
        return 'SEU-WLAN · 正在检测'
    stamp = datetime.fromisoformat(data['time'])
    state = '采样超时，请检查监测' if (now - stamp).total_seconds() > 45 else data['state']
    if not details:
        return 'SEU-WLAN · ' + state.split('，')[0]
    lines = [f"SEU-WLAN · {state}  {stamp:%H:%M:%S}"]
    if 'signal' in data:
        lines.append(f"信号 {display_units(data['signal'] or '—')}    网关 {display_units(data.get('ping') or '—')}")
    if 'account' in data:
        external = '备用站可达' if data.get('backup') == '200' else data.get('external', '—')
        lines.append(f"认证 {data['account']}    外网 {external}")
    return '\n'.join(lines)[:127]
