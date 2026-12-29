#!/bin/sh
# Build on a Linux filesystem so Qt's symlinks and executable bits survive WSL.
set -eu
[ "$(uname -sm)" = 'Linux x86_64' ] || { echo 'Use x86_64 Linux.' >&2; exit 1; }
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
python -m PyInstaller --workpath "$work/build" --distpath "$work" desktop/scripts/NaiBox-linux.spec
strip --strip-unneeded "$work/NaiBox/_internal/playwright/driver/node" "$work/NaiBox/_internal/greenlet/"*.so
cp docs/linux.md desktop/scripts/setup.sh "$work/NaiBox/"
chmod +x "$work/NaiBox/setup.sh"
python - "$work/NaiBox" <<'PY'
from pathlib import Path
import sys
from desktop.scripts.build import copy_licenses
copy_licenses(Path(sys.argv[1]))
PY

# Qt 6.9 needs wl_proxy_marshal_flags, introduced after Ubuntu 20.04's Wayland 1.18.
# Extract only the two Jammy runtime libraries, never install them on the host.
compat=work/linux-compat
mkdir -p "$compat"
extract_library() {
    deb="$compat/${1##*/}"
    if [ ! -f "$deb" ]; then
        curl -fLSs --retry 2 "https://archive.ubuntu.com/ubuntu/pool/main/$1" -o "$work/download.deb"
        echo "$2  $work/download.deb" | sha256sum -c -
        mv "$work/download.deb" "$deb"
    fi
    echo "$2  $deb" | sha256sum -c -
    dpkg-deb -x "$deb" "$work/compat"
    cp -L "$work/compat/usr/lib/x86_64-linux-gnu/$3" "$work/NaiBox/_internal/"
    cp "$work/compat/usr/share/doc/$4/copyright" "$work/NaiBox/licenses/$4.txt"
}
extract_library w/wayland/libwayland-client0_1.20.0-1ubuntu0.1_amd64.deb \
    2c06ef99bc387136e6357014fcb9fa6f47e0cb4e54d9b5ee10c750743a216e5a libwayland-client.so.0 libwayland-client0
extract_library libf/libffi/libffi8_3.4.2-4_amd64.deb \
    b4f88c91fa6f4c942097be6abfc365fb133c5e147640168cbb7704fd855eac10 libffi.so.8 libffi8

# Reject builds that accidentally picked up a newer host's Python or native libraries.
find "$work/NaiBox" -type f \( -name '*.so*' -o -name node -o -name NaiBox \) \
    -exec readelf --version-info {} + > "$work/versions"
glibc=$(grep -o 'Name: GLIBC_[0-9.]*' "$work/versions" | cut -d_ -f2 | sort -V | tail -1)
echo "Highest required glibc version: $glibc"
if [ -z "$glibc" ] || ! dpkg --compare-versions "$glibc" le 2.31; then
    echo 'Build on Ubuntu 20.04.' >&2
    exit 1
fi
mkdir -p dist
version=$(XDG_DATA_HOME="$work/data" PYTHONPATH=desktop/src python -c 'from runtime import VERSION; print(VERSION)')
archive=NaiBox-linux-x64-v$version.tar.xz
XZ_OPT='--threads=1 --x86 --lzma2=preset=9e' tar -C "$work" --sort=name -cJf "$work/$archive" NaiBox
mkdir "$work/解压 测试"
tar -C "$work/解压 测试" -xf "$work/$archive"
test -z "$(find "$work/解压 测试" -xtype l -print -quit)"
export XDG_DATA_HOME="$work/data" XDG_CONFIG_HOME="$work/config"
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -n "${DISPLAY:-}" ]; then
    for platform in xcb wayland; do
        QT_QPA_PLATFORM=$platform "$work/解压 测试/NaiBox/NaiBox" --smoke-test
    done
else
    "$work/解压 测试/NaiBox/NaiBox" --smoke-test
fi
mv "$work/$archive" dist/
(cd dist && sha256sum "$archive" > "$archive.sha256")
