"""Windows controls limited to the saved SEU-WLAN profile."""
import re
import sys
import time
from typing import NamedTuple

if sys.platform == 'win32':
    from diagnose import NAME, PROFILE, SSID, adapters, decode, field, missing_ssid, run

RADIO_OFF = re.compile(r'(?mi)^\s*(?:(?:Radio status|无线电状态|無線電狀態)\s*[:：]\s*)?'
                       r'(?:(?:Hardware|Software) +Off|(?:硬件|软件|硬體|軟體) *(?:关闭|關閉))\s*$')


class Wifi(NamedTuple):
    adapter: str
    ssid: str
    auto: bool | None
    profile: str = ''
    error: str = ''


def wlan(*args):
    result = run('netsh', 'wlan', *args)
    if result.returncode == 28:
        raise RuntimeError('无线操作超时，请稍后重试')
    text = decode(result.stdout)
    if result.returncode or (args[0] == 'show' and not field(text, NAME)):
        message = (text + decode(getattr(result, 'stderr', None) or b'')).lower()
        if result.returncode == 5 or any(s in message for s in (
                'access is denied', '拒绝访问', '存取被拒', '位置权限', '位置信息权限', '位置權限',
                'location permission', 'location access', 'ms-settings:privacy-location')):
            raise RuntimeError('无线访问被拒绝，请检查 Windows 位置服务和 WLAN 配置权限')
        if 'wlansvc' in message or result.returncode == 1062:
            raise RuntimeError('请在 Windows 服务中启动 WLAN AutoConfig (WlanSvc)')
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
        network = field(part, 'SSID name|SSID *名称|SSID *名稱')
        if network in (f'"{SSID}"', f'“{SSID}”', f'「{SSID}」', SSID):
            matches.append((profile, part))
        elif not network or profile == SSID:
            incomplete = True
    if not matches:
        if target or current == SSID or incomplete or (text.strip() and not field(text, NAME)):
            raise RuntimeError(unknown)
        return None
    if len(matches) > 1:
        raise RuntimeError('找到多个 SEU-WLAN 配置，请先在 Windows 中连接以确认使用哪一个')
    profile, part = matches[0]
    if any(c in profile for c in '*?\ufffd'):
        raise RuntimeError(unknown)
    mode = field(part, 'Connection mode|连接模式|連線模式').lower()
    if mode.startswith(('connect auto', '自动', '自動')):
        return Wifi(name, current, True, profile)
    if mode.startswith(('connect manual', '手动', '手動')):
        return Wifi(name, current, False, profile)
    raise RuntimeError('无法识别连接模式，请在 Windows 的 SEU-WLAN 属性中检查自动连接')


def status(preferred=None):
    raw = wlan('show', 'interfaces')
    interfaces = list(adapters(raw))
    if not interfaces:
        if field(raw, 'GUID|SSID'):
            raise RuntimeError('无法识别无线接口，请在 Windows 中检查 Wi-Fi 连接')
        raise RuntimeError('未找到无线网卡，请检查 Wi-Fi 开关和网卡驱动')
    # An active campus connection takes precedence. During recovery stay on its original adapter.
    active = next((a for a in interfaces if a[1] == SSID), None)
    target = ''
    if active:
        interfaces = [active]
        target = field(active[2], PROFILE)
    elif preferred:
        interfaces = [a for a in interfaces if a[0] == preferred.adapter]
        if not interfaces:
            raise RuntimeError('无线网卡已变化，请重试')
        target = preferred.profile
    enabled = [a for a in interfaces if a[1] or not RADIO_OFF.search(a[2])]
    if not enabled:
        return Wifi(*interfaces[0][:2], None, error='请开启 Wi-Fi 并关闭飞行模式')
    readable = [a for a in enabled if not missing_ssid(a[1], a[2])]
    if not readable:
        raise RuntimeError('无法核实当前 Wi-Fi，请检查 Windows 位置权限')
    error = ''
    busy = None
    for name, current, _ in readable:
        try:
            state = read_profile(name, current, target)
            if state:
                if not current or active or preferred:
                    return state
                # Prefer an idle adapter over switching away from another network.
                busy = busy or state
        except RuntimeError as exc:
            error = str(exc)
    return busy or Wifi(*readable[0][:2], None, error=error or '未保存 SEU-WLAN 配置，请先在 Windows 中连接一次')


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


if sys.platform != 'win32':
    from linux.wireless import change, status
