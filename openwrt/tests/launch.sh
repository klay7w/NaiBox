#!/bin/bash
# Local WSL lab. Use the cached image and offline package repository, never a real NIC.
set -euo pipefail
cd "$(dirname "$0")/../.."
lab=$HOME/.local/share/naibox-openwrt
mode=${1:-demo}
[[ $mode == demo || $mode == test ]] || exit 2
if [[ ! -f $lab/openwrt.img || ! -x $lab/tools/usr/bin/qemu-system-x86_64 || ! -f .venv/Scripts/python.exe ]]; then
    echo '缺少本机 WSL 实验镜像、QEMU 或 Windows Python 环境。请查看 docs/openwrt.md。' >&2
    exit 1
fi
exec 9>"$lab/launch.lock"
flock -n 9 || { echo '模拟器正在运行，请先关闭已有窗口。'; exit 1; }
umask 077
work=$(mktemp -d)
cleanup() {
    if [[ -n ${vm:-} ]]; then
        kill "$vm" 2>/dev/null || true
        wait "$vm" 2>/dev/null || true
    fi
    rm -rf -- "$work"
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP
printf '准备隔离环境，请勿在模拟器内输入真实账号或密码。\n'
mkdir "$work/files"
cp -r "$lab"/payload/{base,kmods,packages,repos} openwrt/tests/{lab.sh,smoke.sh,portal.cgi,compat.sh} "$work/files/"
(
    cd dist/openwrt
    sha256sum -c SHA256SUMS
    for name in naibox luci-app-naibox; do
        file=$(awk -v name="$name" '$2 ~ ("^"name"-[0-9].*\\.apk$") {print $2}' SHA256SUMS)
        cp "$file" "$work/files/$name.apk"
    done
    cp naibox-test.pem "$work/files/public-key.pem"
    cd "$work/files"
    openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=NaiBox-Lab -keyout ../ca.key -out ca.pem 2>../openssl.log
    openssl req -newkey rsa:2048 -nodes -subj /CN=w.seu.edu.cn -keyout ssl.key -out ../test.csr 2>>../openssl.log
    echo 'subjectAltName=DNS:w.seu.edu.cn' > ../ext
    openssl x509 -req -in ../test.csr -CA ca.pem -CAkey ../ca.key -CAcreateserial -days 1 -out ssl.pem -extfile ../ext
    /usr/sbin/mkfs.ext4 -q -F -d . ../test.img 20M
)
echo '正在启动 OpenWrt 25.12.7 和两张模拟无线网卡，约需一分钟。'
mkfifo "$work/console"
exec 3<>"$work/console"
(
    cd "$lab"
    export LD_LIBRARY_PATH="$lab/tools/usr/lib/x86_64-linux-gnu"
    export QEMU_MODULE_DIR="$LD_LIBRARY_PATH/qemu"
    exec tools/usr/bin/qemu-system-x86_64 -accel tcg -cpu max -m 384 -smp 2 -display none -monitor none -serial stdio -no-reboot \
        -L tools/usr/share/qemu -bios tools/usr/share/seabios/bios-256k.bin -vga none \
        -drive file=openwrt.img,format=raw,if=virtio,snapshot=on -drive file="$work/test.img",format=raw,if=virtio,readonly=on \
        -netdev user,id=lan,restrict=on,net=192.168.1.0/24,hostfwd=tcp:127.0.0.1:18443-192.168.1.1:443 \
        -device virtio-net-pci,netdev=lan,romfile=
) <&3 >"$work/boot.log" 2>&1 &
vm=$!
wait_for() {
    local end=$((SECONDS+$2))
    until grep -Fq "$1" "$work/boot.log"; do
        if ! kill -0 "$vm" 2>/dev/null || grep -Fq 'NAIBOX_FAILED' "$work/boot.log" || ((SECONDS>=end)); then
            tail -18 "$work/boot.log" >&2
            exit 1
        fi
        sleep 1
    done
}
wait_for 'Please press Enter' 90
sleep 6
echo >&3
wait_for 'root@OpenWrt:' 45
# Split the result markers so serial echo cannot signal completion.
echo "if mount -o ro /dev/vdb /mnt && sh /mnt/lab.sh $mode; then sh /mnt/compat.sh; echo NAIBOX_'READY'; else echo NAIBOX_'FAILED'; fi" >&3
if [[ $mode == test ]]; then echo '正在回归测试重连、认证及错误保护，请等待约四分钟。'; fi
wait_for NAIBOX_READY 480
grep -E '^PASS:|^OpenWrt [0-9]|^STA control objects' "$work/boot.log"
export PYTHONIOENCODING=utf-8
if [[ $mode == demo ]]; then
    .venv/Scripts/python.exe openwrt/tests/dashboard.py --demo
else
    .venv/Scripts/python.exe openwrt/tests/dashboard.py --first-run --controls
fi
