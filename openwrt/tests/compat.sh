#!/bin/sh
# Read-only. No network requests, credentials, identifiers or full config dumps.
if [ ! -f /etc/openwrt_release ]; then
    echo 'OpenWrt not detected'
    exit 1
fi
. /etc/openwrt_release
printf 'OpenWrt %s | %s | %s\n' "$DISTRIB_RELEASE" "$DISTRIB_TARGET" "$DISTRIB_ARCH"
for tool in apk opkg ucode ubus curl ping; do
    if command -v "$tool" >/dev/null; then echo "$tool yes"; else echo "$tool missing"; fi
done
if command -v curl >/dev/null; then curl -q -V | head -1 | cut -d' ' -f1-2; fi
if [ -e /www/cgi-bin/luci ]; then echo 'LuCI yes'; else echo 'LuCI missing'; fi
command -v ubus >/dev/null || exit 0
for obj in network.wireless iwinfo naibox; do
    if ubus list "$obj" 2>/dev/null | grep -q .; then echo "$obj yes"; else echo "$obj missing"; fi
done
count=0
for obj in $(ubus list 'wpa_supplicant.*' 2>/dev/null); do
    if ubus -v list "$obj" | grep -q '"control"'; then count=$((count+1)); fi
done
echo "STA control objects $count"
if [ -d /sys/class/ieee80211 ]; then
    for driver in /sys/class/ieee80211/*/device/driver; do
        if [ -L "$driver" ]; then basename "$(readlink "$driver")"; fi
    done
fi
