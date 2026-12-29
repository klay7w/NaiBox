"""NetworkManager controls scoped to an existing SEU-WLAN profile."""
import os
import re
import subprocess

from common import SSID, Wifi


def nm(*args):
    try:
        result = subprocess.run(['nmcli', '-t', '-w', '10', *args], env=dict(os.environ, LC_ALL='C'),
                                capture_output=True, encoding='utf-8', errors='replace', timeout=12, check=False)
    except FileNotFoundError:
        raise RuntimeError('未安装 nmcli，请检查 NetworkManager') from None
    except subprocess.TimeoutExpired:
        raise RuntimeError('无线操作超时，请稍后重试') from None
    if result.returncode:
        raise RuntimeError('请检查 NetworkManager 服务、无线连接和操作权限')
    return result.stdout.splitlines()


def interfaces():
    devices = []
    for line in nm('-f', 'DEVICE,TYPE,STATE,CON-UUID', 'device'):
        fields = line.rsplit(':', 3)
        if len(fields) != 4:
            raise RuntimeError('无法识别 NetworkManager 无线状态')
        name, kind, state, uuid = fields
        if kind != 'wifi' or state not in ('connected', 'disconnected'):
            continue
        data = {'adapter': name, 'wifi': '', 'profile': uuid}
        if state == 'connected':
            rows = nm('-f', 'IN-USE,FREQ,CHAN,SIGNAL,BSSID,SSID', 'device', 'wifi', 'list',
                      'ifname', name, '--rescan', 'no')
            active = next((row for row in rows if row.startswith('*:')), '')
            fields = re.split(r'(?<!\\):', active, maxsplit=5)
            if len(fields) != 6 or not fields[-1] or not uuid:
                raise RuntimeError('无法核实当前 Wi-Fi，请检查无线连接')
            _, freq, channel, signal, bssid, ssid = fields
            freq = freq.partition(' ')[0]
            mhz = int(freq) if freq.isdigit() else 0
            data.update(wifi=ssid, bssid=bssid.replace(r'\:', ':'), signal=signal+'%', channel=channel,
                        band='6 GHz' if mhz >= 5925 else '5 GHz' if mhz >= 4900 else '2.4 GHz' if mhz else '')
        if data['wifi'] == SSID:
            return [data]
        devices.append(data)
    if not devices:
        raise RuntimeError('未找到可用的无线网卡，请开启 Wi-Fi 并检查 NetworkManager')
    return sorted(devices, key=lambda d: bool(d['wifi']))


def campus_profiles(uuids=None):
    if uuids is None:
        uuids = [line.split(':')[0] for line in nm('-f', 'UUID,TYPE', 'connection', 'show')
                 if line.endswith(':802-11-wireless')]
    profiles = []
    if uuids:
        args = [arg for uuid in uuids for arg in ('uuid', uuid)]
        rows = nm('-f', 'connection.uuid,connection.interface-name,connection.autoconnect,802-11-wireless.ssid',
                  'connection', 'show', *args)
        for block in '\n'.join(rows).split('\n\n'):
            fields = dict(line.split(':', 1) for line in block.splitlines() if ':' in line)
            if fields.get('802-11-wireless.ssid') == SSID and fields.get('connection.uuid') in uuids:
                profiles.append(fields)
    return profiles


def status(preferred=None):
    devices = interfaces()
    if devices[0]['wifi'] == SSID:
        uuids = [devices[0]['profile']]
    elif preferred:
        devices = [d for d in devices if d['adapter'] == preferred.adapter]
        if not devices:
            raise RuntimeError('无线网卡已变化，请重试')
        uuids = [preferred.profile]
    else:
        uuids = None
    profiles = campus_profiles(uuids)
    for device in devices:
        name = device['adapter']
        matches = [p for p in profiles if p.get('connection.interface-name') in ('', name)]
        if len(matches) == 1 and matches[0].get('connection.autoconnect') in ('yes', 'no'):
            p = matches[0]
            return Wifi(name, device['wifi'], p['connection.autoconnect'] == 'yes', p['connection.uuid'])
    return Wifi(devices[0]['adapter'], devices[0]['wifi'], None,
                error='无法确定唯一的 SEU-WLAN 配置，请先在系统中连接一次')


def change(action, expected):
    state = status(expected)
    if state != expected or not state.profile or state.auto is None:
        raise RuntimeError('无线状态已变化，请重试')
    if action in ('auto', 'manual'):
        nm('connection', 'modify', 'uuid', state.profile, 'connection.autoconnect', 'yes' if action == 'auto' else 'no')
        target = state._replace(auto=action == 'auto')
    elif action == 'disconnect' and state.ssid == SSID:
        nm('device', 'disconnect', state.adapter)
        target = state._replace(ssid='')
    elif action == 'connect' and state.ssid != SSID:
        nm('connection', 'up', 'uuid', state.profile, 'ifname', state.adapter)
        target = state._replace(ssid=SSID)
    else:
        raise RuntimeError('当前连接状态不支持此操作')
    if status(state) != target:
        raise RuntimeError('未确认连接变化，请检查无线连接')
    return target
