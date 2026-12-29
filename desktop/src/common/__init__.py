from typing import NamedTuple

SSID = 'SEU-WLAN'
UNKNOWN_WIFI = '无线状态未知'


class Wifi(NamedTuple):
    adapter: str
    ssid: str
    auto: bool | None
    profile: str = ''
    error: str = ''
