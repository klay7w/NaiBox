#!/bin/sh
# Run only inside the isolated QEMU lab with its mock portal and test account.
set -eu
[ "$(cat /sys/class/dmi/id/sys_vendor)" = QEMU ]
[ -d /sys/devices/virtual/mac80211_hwsim/hwsim1 ]
grep -qx '192.0.2.2 w.seu.edu.cn www.msftconnecttest.com' /etc/hosts
[ "$(head -1 /etc/naibox.credentials)" = 200000000 ]
[ "$(cat /tmp/mode)" = online ]
[ ! -e /etc/naibox.paused ]

service=/etc/init.d/naibox
count() { wc -l < /tmp/submitted; }
initial=$(count)
echo race1 > /tmp/mode
"$service" restart
sleep 23
[ "$(cat /tmp/mode)" = online ]
[ "$(count)" -eq "$initial" ]
[ ! -e /etc/naibox.paused ]

echo success > /tmp/mode
ubus call wpa_supplicant.phy1-sta0 control '{"command":"DISCONNECT"}' | grep -q OK
iw dev phy1-sta0 link | grep -q 'Not connected'
"$service" restart
for i in $(seq 1 50); do
    sleep 2
    if [ "$(cat /tmp/mode)" = online ] && [ ! -e /etc/naibox.paused ]; then break; fi
done
iw dev phy1-sta0 link | grep -q 'SSID: SEU-WLAN'
[ "$(cat /tmp/mode)" = online ]
[ ! -e /etc/naibox.paused ]
[ "$(count)" -eq $((initial + 1)) ]
grep -Fq 'user_account=%2C0%2C200000000' /tmp/submitted

echo fail > /tmp/mode
"$service" restart
sleep 21
[ "$(count)" -eq $((initial + 1)) ]
grep -q 'Login cooldown' /var/run/naibox.log
# Advance the simulated cooldown without changing the VM clock.
echo 1 >/etc/naibox.last
echo reachable >/tmp/mode
"$service" restart
sleep 18
[ "$(count)" -eq $((initial + 1)) ]
grep -q 'Internet reachable' /var/run/naibox.log
echo fail >/tmp/mode
"$service" restart
sleep 23
[ -f /etc/naibox.paused ]
echo 1 >/etc/naibox.last
"$service" restart
sleep 20
[ "$(count)" -eq $((initial + 2)) ]
[ -f /etc/naibox.paused ]
echo online > /tmp/mode
sleep 18
[ ! -e /etc/naibox.paused ]
if logread -e naibox | grep -Eq 'Demo|user_password|200000000'; then exit 1; fi
if grep -Eq 'Demo|user_password|200000000' /var/run/naibox.log; then exit 1; fi
grep -q '"probes": \[ [0-9]' /var/run/naibox.log
echo 'PASS: reassociation, login, cooldown, failure lock, restart, recovery'
