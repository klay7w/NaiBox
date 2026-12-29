"""Package both APKs from an OpenWrt SDK build and the optional desktop helper."""
import hashlib
import re
import subprocess
import sys
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from zopfli.zlib import compress

root = Path(__file__).resolve().parents[1]
out = root / 'dist/openwrt'
makefile = (root / 'openwrt/Makefile').read_text()
version = re.search(r'^PKG_VERSION:=(\S+)', makefile, re.MULTILINE)[1]
revision = re.search(r'^PKG_RELEASE:=(\d+)', makefile, re.MULTILINE)[1]
release = version.replace('_beta', '-beta.')


def pack(sdk):
    apk = sdk / 'staging_dir/host/bin/apk'
    files = {'naibox-test.pem': (sdk / 'public-key.pem').read_bytes()}
    with TemporaryDirectory() as tmp:
        (Path(tmp) / 'naibox-test.pem').write_bytes(files['naibox-test.pem'])
        for package in ('naibox', 'luci-app-naibox'):
            name = f'{package}-{version}-r{revision}.apk'
            source, = (sdk / 'bin/packages').glob(f'*/base/{name}')
            path = Path(tmp) / name
            path.write_bytes(source.read_bytes())
            subprocess.run([apk, 'adbsign', '--allow-untrusted',
                            '--sign-key', sdk / 'private-key.pem', path], check=True)
            # Keep the signed ADB stream byte-identical. Only recompress the DEFLATE wrapper.
            data = path.read_bytes()
            if data.startswith(b'ADBd'):
                raw = zlib.decompress(data[4:], -15)
                small = data[:4] + compress(raw, numiterations=60)[2:-4]
                if len(small) < len(data) and zlib.decompress(small[4:], -15) == raw:
                    path.write_bytes(small)
            subprocess.run([apk, '--keys-dir', tmp, 'verify', path], check=True)
            files[name] = path.read_bytes()
    files['SHA256SUMS'] = ''.join(f'{hashlib.sha256(data).hexdigest()}  {name}\n'
                                  for name, data in files.items()).encode()
    out.mkdir(exist_ok=True, parents=True)
    docs = (root / 'docs/openwrt.md').read_text(encoding='utf-8')
    install, optional = docs.split('## 账户查询（可选）\n', 1)
    account, checks = optional.split('## 兼容性预检（可选）\n', 1)
    checks = checks.split('## 恢复策略\n', 1)[0]
    if any(name not in install for name in files if name.endswith('.apk')):
        raise ValueError('Update the APK version in docs/openwrt.md before packaging')
    for name, data in files.items():
        (out / name).write_bytes(data)
    main = out / f'NaiBox-OpenWrt-v{release}.zip'
    helper = out / f'NaiBox-OpenWrt-Account-v{release}.zip'
    check = out / 'NaiBox-OpenWrt-Check.zip'
    with ZipFile(main, 'w', ZIP_DEFLATED, compresslevel=9) as z:
        for name, data in files.items():
            z.writestr(name, data, ZIP_STORED if name.endswith('.apk') else ZIP_DEFLATED)
        z.write(root / 'LICENSE', 'LICENSE')
        z.writestr('安装说明.md', install)
    with ZipFile(helper, 'w', ZIP_DEFLATED, compresslevel=9) as z:
        for name in ('LICENSE', 'openwrt/account.py', 'desktop/src/runtime.py',
                     'desktop/src/common/__init__.py', 'desktop/src/common/campus.py'):
            z.write(root / name, name)
        deps = (root / 'requirements.txt').read_text().splitlines(keepends=True)
        z.writestr('requirements.txt', ''.join(d for d in deps if d.startswith(('playwright==', 'PySide6-Essentials=='))))
        z.writestr('使用说明.md', account)
    with ZipFile(check, 'w', ZIP_DEFLATED, compresslevel=9) as z:
        z.write(root / 'LICENSE', 'LICENSE')
        z.write(root / 'openwrt/tests/compat.sh', 'compat.sh')
        z.writestr('使用说明.md', checks.replace('[compat.sh](../openwrt/tests/compat.sh)', 'compat.sh'))
    for path in (main, helper, check):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        path.with_suffix('.zip.sha256').write_bytes(f'{digest}  {path.name}\n'.encode())


if __name__ == '__main__':
    pack(Path(sys.argv[1]).resolve())
