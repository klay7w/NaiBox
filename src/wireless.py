"""Windows controls limited to the saved SEU-WLAN profile."""
import time
from typing import NamedTuple

from diagnose import SSID, adapters, decode, field, run


class Wifi(NamedTuple):
    adapter: str
    ssid: str
    auto: bool | None
    profile: str = ''
    error: str = ''


def wlan(*args):
    result = run('netsh', 'wlan', *args)
    text = decode(result.stdout)
    if result.returncode or (args[0] == 'show' and not field(text, 'Name|名称')):
        message = text.lower()
        if result.returncode == 5 or any(s in message for s in (
                'access is denied', '拒绝访问', '位置权限', '位置信息权限', 'location permission')):
            raise RuntimeError('无线访问被拒绝，请检查 Windows 位置服务和 WLAN 配置权限')
        if args[:2] == ('show', 'profiles') and any(s in message for s in (
                '不存在配置文件', '找不到配置文件', '没有配置文件', 'does not exist on interface',
                'not found on interface', 'no profile on the system')):
            return ''
        if result.returncode:
            raise RuntimeError('无线操作失败，请检查 WLAN 和配置权限')
    return text


def read_profile(name, current, target):
    text = wlan('show', 'profiles', 'name=' + (target or '*'), 'interface=' + name)
    unknown = '无法核实 SEU-WLAN 配置，请在 Windows 中重新连接后重试'
    # netsh uses the same Name/名称 block layout for profiles and interfaces.
    matches = []
    incomplete = False
    for profile, _, part in adapters(text):
        if target and profile != target:
            continue
        network = field(part, 'SSID name|SSID 名称')
        if network in (f'"{SSID}"', f'“{SSID}”', SSID):
            matches.append((profile, part))
        elif not network or profile == SSID:
            incomplete = True
    if not matches:
        if target or current == SSID or incomplete or (text.strip() and not field(text, 'Name|名称')):
            raise RuntimeError(unknown)
        return None
    if len(matches) > 1:
        raise RuntimeError('找到多个 SEU-WLAN 配置，请先在 Windows 中连接以确认使用哪一个')
    profile, part = matches[0]
    if any(c in profile for c in '*?\ufffd'):
        raise RuntimeError(unknown)
    mode = field(part, 'Connection mode|连接模式').lower()
    if mode.startswith(('connect auto', '自动')):
        return Wifi(name, current, True, profile)
    if mode.startswith(('connect manual', '手动')):
        return Wifi(name, current, False, profile)
    raise RuntimeError('无法识别连接模式，请在 Windows 的 SEU-WLAN 属性中检查自动连接')


def status(preferred=None):
    interfaces = list(adapters(wlan('show', 'interfaces')))
    if not interfaces:
        raise RuntimeError('未找到无线网卡')
    # An active campus connection takes precedence. During recovery stay on its original adapter.
    active = next((a for a in interfaces if a[1] == SSID), None)
    target = ''
    if active:
        interfaces = [active]
        target = field(active[2], 'Profile|配置文件')
    elif preferred:
        interfaces = [a for a in interfaces if a[0] == preferred.adapter]
        if not interfaces:
            raise RuntimeError('无线网卡已变化，请重试')
        target = preferred.profile
    error = ''
    for name, current, _ in interfaces:
        try:
            state = read_profile(name, current, target)
            if state:
                return state
        except RuntimeError as exc:
            error = str(exc)
    return Wifi(*interfaces[0][:2], None, error=error or '未保存 SEU-WLAN 配置，请先在 Windows 中连接一次')


def change(action, expected):
    state = status(expected)
    if state != expected:
        raise RuntimeError('无线状态已变化，请重试')
    interface = 'interface=' + state.adapter
    profile = 'name=' + state.profile
    if action in ('auto', 'manual') and state.auto is not None:
        wlan('set', 'profileparameter', profile, interface, 'connectionmode=' + action)
        updated = status(state)
        if updated != state._replace(auto=action == 'auto'):
            raise RuntimeError('无法更改 Windows 自动连接设置')
        return updated
    if action == 'disconnect' and state.ssid == SSID:
        wlan('disconnect', interface)
    elif action == 'connect' and state.ssid != SSID and state.auto is not None:
        wlan('connect', profile, 'ssid=' + SSID, interface)
    else:
        raise RuntimeError('当前连接状态不支持此操作')
    for _ in range(12):
        time.sleep(.5)
        updated = status(state)
        if updated.adapter != state.adapter or (action == 'connect' and updated.profile != state.profile):
            raise RuntimeError('无线状态已变化，请重试')
        if (updated.ssid == SSID) == (action == 'connect'):
            return updated
    raise RuntimeError('未确认连接变化，请检查无线信号和已保存的网络')
