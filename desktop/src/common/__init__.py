from typing import NamedTuple

SSID = 'SEU-WLAN'
WIRED = '有线网络'
UNKNOWN_WIFI = '无线状态未知'


def is_wired(data):
    return bool(data) and (data.get('mode') == 'wired' or data.get('wifi') == WIRED)


def is_campus_link(data):
    return bool(data) and (data.get('wifi') == SSID or data.get('wifi') == WIRED)


class Wifi(NamedTuple):
    adapter: str
    ssid: str
    auto: bool | None
    profile: str = ''
    error: str = ''
