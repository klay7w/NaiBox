"""NetworkManager Wi-Fi controls limited to the saved SEU-WLAN profile."""
import time

from linux.diagnose import SSID, decode, run, split_terse
from wireless import Wifi


def _nmcli(*args):
    result = run('nmcli', *args)
    if result.returncode == 28:
        raise RuntimeError('无线操作超时，请稍后重试')
    text = decode(result.stdout)
    stderr = decode(getattr(result, 'stderr', None) or b'')
    if result.returncode:
        message = (text + stderr).lower()
        if any(s in message for s in ('not authorized', 'insufficient privileges', 'permission denied', 'polkit')):
            raise RuntimeError('无线访问被拒绝，请检查 NetworkManager 权限')
        if any(s in message for s in ('networkmanager is not running', 'could not create nmclient')):
            raise RuntimeError('请确认 NetworkManager 服务已运行')
        if result.returncode == 127:
            raise RuntimeError('未找到 nmcli，请安装 network-manager')
        raise RuntimeError('无线操作失败，请检查 Wi-Fi 和 NetworkManager 配置')
    return text


def _radio_enabled():
    raw = _nmcli('radio', 'wifi').strip().lower()
    return raw != 'disabled'


def _wifi_interfaces():
    raw = _nmcli('-t', '-f', 'DEVICE,TYPE,STATE,CONNECTION', 'device')
    interfaces = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        fields = split_terse(line)
        if len(fields) >= 4 and fields[1] == 'wifi':
            interfaces.append((fields[0], fields[2], fields[3]))
    return interfaces


def _saved_wifi_profiles():
    """Return list of dicts with name, ssid, auto, iface for all SEU-WLAN profiles."""
    raw = _nmcli('-t', '-f', 'NAME,TYPE', 'connection', 'show')
    profiles = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        fields = split_terse(line)
        if len(fields) < 2 or fields[1] != '802-11-wireless':
            continue
        name = fields[0]
        detail = _nmcli(
            '-t', '-f',
            '802-11-wireless.ssid,connection.autoconnect,connection.interface-name',
            'connection', 'show', name,
        )
        props = {}
        for dline in detail.splitlines():
            parts = split_terse(dline)
            if len(parts) >= 2:
                props[parts[0]] = ':'.join(parts[1:]).strip()
        if props.get('802-11-wireless.ssid') != SSID:
            continue
        auto_raw = props.get('connection.autoconnect', '').lower()
        if auto_raw in ('yes', 'true', '1'):
            auto = True
        elif auto_raw in ('no', 'false', '0'):
            auto = False
        else:
            raise RuntimeError('无法识别连接模式，请在系统网络设置中检查 SEU-WLAN 自动连接')
        profiles.append({
            'name': name,
            'auto': auto,
            'iface': props.get('connection.interface-name', ''),
        })
    return profiles


def _current_ssid(dev, state, con):
    if state != 'connected' or not con:
        return ''
    detail = _nmcli('-t', '-f', '802-11-wireless.ssid', 'connection', 'show', con)
    for line in detail.splitlines():
        parts = split_terse(line)
        if len(parts) >= 2 and parts[0] == '802-11-wireless.ssid':
            return ':'.join(parts[1:]).strip()
    return ''


def _match_profile(profiles, dev, target):
    applicable = [p for p in profiles if not p['iface'] or p['iface'] == dev]
    if target:
        applicable = [p for p in applicable if p['name'] == target]
    if not applicable:
        if target:
            raise RuntimeError('无法核实 SEU-WLAN 配置，请在系统中重新连接后重试')
        return None
    if len(applicable) > 1:
        raise RuntimeError('找到多个 SEU-WLAN 配置，请先在系统中连接以确认使用哪一个')
    return applicable[0]


def status(preferred=None):
    interfaces = _wifi_interfaces()
    if not interfaces:
        raise RuntimeError('未找到无线网卡，请检查 Wi-Fi 开关和网卡驱动')
    if not _radio_enabled():
        return Wifi(interfaces[0][0], '', None, error='请开启 Wi-Fi 并关闭飞行模式')

    profiles = _saved_wifi_profiles()
    active_con_info = []
    for dev, dev_state, con in interfaces:
        ssid = _current_ssid(dev, dev_state, con)
        active_con_info.append((dev, ssid, con))

    active = next((item for item in active_con_info if item[1] == SSID), None)
    target = ''
    if active:
        candidates = [active]
        target = active[2]
    elif preferred:
        candidates = [item for item in active_con_info if item[0] == preferred.adapter]
        if not candidates:
            raise RuntimeError('无线网卡已变化，请重试')
        target = preferred.profile
    else:
        candidates = active_con_info

    error = ''
    busy = None
    for dev, current_ssid, _ in candidates:
        try:
            matched = _match_profile(profiles, dev, target)
            if matched:
                state = Wifi(dev, current_ssid, matched['auto'], matched['name'])
                if not current_ssid or active or preferred:
                    return state
                # Prefer an idle adapter over switching away from another network.
                busy = busy or state
        except RuntimeError as exc:
            error = str(exc)

    return busy or Wifi(
        candidates[0][0],
        candidates[0][1],
        None,
        error=error or '未保存 SEU-WLAN 配置，请先在系统中连接一次',
    )


def change(action, expected):
    state = status(expected)
    if state != expected:
        raise RuntimeError('无线状态已变化，请重试')

    if action in ('auto', 'manual') and state.auto is not None:
        _nmcli('connection', 'modify', state.profile, 'connection.autoconnect', 'yes' if action == 'auto' else 'no')
        updated = status(state)
        if updated != state._replace(auto=(action == 'auto')):
            raise RuntimeError('无法更改自动连接设置')
        return updated

    if action == 'disconnect' and state.ssid == SSID:
        _nmcli('device', 'disconnect', state.adapter)
    elif action == 'connect' and state.ssid != SSID and state.auto is not None:
        _nmcli('connection', 'up', state.profile, 'ifname', state.adapter)
    else:
        raise RuntimeError('当前连接状态不支持此操作')

    for _ in range(12):
        time.sleep(0.5)
        updated = status(state)
        if updated.adapter != state.adapter or (action == 'connect' and updated.profile != state.profile):
            raise RuntimeError('无线状态已变化，请重试')
        if (updated.ssid == SSID) == (action == 'connect'):
            return updated
    raise RuntimeError('未确认连接变化，请检查无线信号和已保存的网络')
