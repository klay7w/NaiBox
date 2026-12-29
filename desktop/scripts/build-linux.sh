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
mkdir -p dist
version=$(XDG_DATA_HOME="$work/data" PYTHONPATH=desktop/src python -c 'from runtime import VERSION; print(VERSION)')
archive=NaiBox-linux-x64-v$version.tar.xz
XZ_OPT='--threads=1 --x86 --lzma2=preset=9e' tar -C "$work" --sort=name -cJf "$work/$archive" NaiBox
mkdir "$work/解压 测试"
tar -C "$work/解压 测试" -xf "$work/$archive"
test -z "$(find "$work/解压 测试" -xtype l -print -quit)"
XDG_DATA_HOME="$work/data" XDG_CONFIG_HOME="$work/config" "$work/解压 测试/NaiBox/NaiBox" --smoke-test
mv "$work/$archive" dist/
(cd dist && sha256sum "$archive" > "$archive.sha256")
