#!/bin/sh
# Only a fresh OpenWrt x86/64 QEMU snapshot with restricted user networking.
set -eu
[ "$(cat /sys/class/dmi/id/sys_vendor)" = QEMU ]
[ ! -e /etc/naibox.credentials ]
[ ! -s /etc/config/wireless ]
routes=$(ip -4 route show)
if echo "$routes" | grep -q '^default '; then exit 1; fi
[ -z "$(ls /sys/class/ieee80211 2>/dev/null)" ]
cd /mnt
cp public-key.pem /etc/apk/keys/naibox.pem
apk --no-network --no-progress --repositories-file /mnt/repos add /mnt/naibox.apk kmod-mac80211-hwsim wpad-basic-mbedtls
if [ -f /mnt/luci-app-naibox.apk ]; then
    apk --no-network --no-progress --repositories-file /dev/null add /mnt/luci-app-naibox.apk
    rm -f /tmp/luci-indexcache*
    /etc/init.d/rpcd reload
fi
[ "$(uci get naibox.main.enabled)" = 0 ]
[ -d /sys/devices/virtual/mac80211_hwsim/hwsim1 ]
wifi config
uci batch <<'EOF'
set wireless.radio0.band=2g
set wireless.radio0.channel=1
set wireless.radio0.htmode=HT20
set wireless.radio1.band=2g
set wireless.radio1.channel=1
set wireless.radio1.htmode=HT20
set wireless.default_radio0.disabled=0
set wireless.default_radio0.ssid=SEU-WLAN
set wireless.default_radio0.encryption=none
set wireless.default_radio0.network=lab
set wireless.default_radio1.disabled=0
set wireless.default_radio1.mode=sta
set wireless.default_radio1.ssid=SEU-WLAN
set wireless.default_radio1.encryption=none
set wireless.default_radio1.network=wwan
set network.lab=interface
set network.lab.proto=static
set network.lab.ipaddr=192.0.2.1/24
set network.wwan=interface
set network.wwan.proto=static
set network.wwan.ipaddr=192.0.2.2/24
set network.wwan.gateway=192.0.2.2
set uhttpd.main.listen_http=192.168.1.1:80
set uhttpd.main.listen_https=192.168.1.1:443
commit uhttpd
commit network
commit wireless
EOF

kill -HUP $(pidof ubusd)
/etc/init.d/wpad restart
sleep 2
/etc/init.d/network restart || true
sleep 12
printf '%s\n' interface=phy0-ap0 driver=nl80211 ssid=SEU-WLAN hw_mode=g channel=1 >/tmp/lab.conf
hostapd -B /tmp/lab.conf
ubus call wpa_supplicant.phy1-sta0 control '{"command":"REASSOCIATE"}'
sleep 2
iw dev phy1-sta0 link | head -3
# The mock runs on the station address so curl can use its real interface binding.
/etc/init.d/uhttpd restart
mkdir -p /tmp/site/drcom /tmp/site/eportal/portal
for f in drcom/chkstatus eportal/portal/login connecttest.txt; do
    cp portal.cgi /tmp/site/$f
    chmod +x /tmp/site/$f
done
echo '192.0.2.2 w.seu.edu.cn www.msftconnecttest.com' >> /etc/hosts
echo '192.0.2.2 www.baidu.com www.seu.edu.cn' >> /etc/hosts
cat ca.pem >> /etc/ssl/certs/ca-certificates.crt
echo online >/tmp/mode
: >/tmp/submitted
uhttpd -h /tmp/site -x / -p 192.0.2.2:80 -s 192.0.2.2:443 -s 192.0.2.2:804 -C /mnt/ssl.pem -K /mnt/ssl.key
umask 077; printf '%s\n' 200000000 'Demo+&= #$%?"\test' >/etc/naibox.credentials
uci set naibox.main.enabled=1
uci commit naibox
/etc/init.d/naibox restart
for i in $(seq 1 30); do
    sleep 2
    if grep -q '"message": "Online"' /var/run/naibox.log 2>/dev/null; then
        if [ "${1:-}" != demo ]; then
            sh /mnt/smoke.sh
            if [ -f /mnt/luci-app-naibox.apk ]; then
                # Exercise the wizard with monitoring off and no stored credentials.
                ubus call naibox change '{"key":"enabled","value":"0"}' | grep -q '"ok": true'
                ubus call naibox change '{"key":"forget","value":""}' | grep -q '"ok": true'
                [ ! -e /etc/naibox.credentials ]
                echo fail >/tmp/mode
                ubus call naibox status '{"guide":true}' | grep -q '"guideAccount": "offline"'
                ubus call naibox status | grep -q '"guideAccount": null'
                echo online >/tmp/mode
            fi
        fi
        exit 0
    fi
done
echo 'No online sample from virtual STA' >&2
exit 1
