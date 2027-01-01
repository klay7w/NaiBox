"""Build and verify the Windows x64 ZIP from an isolated Python environment."""
import hashlib
from importlib.metadata import distribution
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile


def copy_licenses(app):
    notices = app / 'licenses'
    shutil.copytree('docs/licenses', notices)
    shutil.copyfile('LICENSE', app / 'LICENSE')
    if sys.platform == 'win32':
        shutil.copyfile(Path(sys.base_prefix) / 'LICENSE.txt', notices / 'Python.txt')
    else:
        version = sysconfig.get_python_version()
        license_file = Path(sysconfig.get_path('stdlib')) / 'LICENSE.txt'
        if not license_file.exists():
            license_file = Path(f'/usr/share/doc/libpython{version}/copyright')
        shutil.copyfile(license_file, notices / 'Python.txt')
    packages = ['playwright', 'pyee', 'greenlet', 'typing-extensions', 'pyinstaller']
    if sys.platform == 'win32':
        packages.append('pywin32')
    for name in packages:
        package = distribution(name)
        for file in package.files:
            if file.parts[1:2] == ('licenses',):
                dest = notices / name / Path(*file.parts[2:])
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(package.locate_file(file), dest)


def main():
    if sysconfig.get_platform() != 'win-amd64':
        sys.exit('Use x64 Python on Windows.')
    os.chdir(Path(__file__).resolve().parents[2])
    # Avoid collecting DLLs from unrelated programs on the developer's PATH.
    system = Path(os.environ['SystemRoot'])
    paths = [Path(sys.executable).parent, sys.base_prefix, system / 'System32', system]
    env = dict(os.environ, PATH=os.pathsep.join(map(str, paths)), PYTHONNOUSERSITE='1')
    env.pop('PYTHONPATH', None)
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--distpath', '../../dist',
                    '--workpath', '../../build', 'NaiBox.spec'], cwd='desktop/scripts', env=env, check=True)

    app = Path('dist/NaiBox')
    copy_licenses(app)

    archive = Path('dist/NaiBox-windows-x64.zip')
    checksum = archive.with_suffix('.zip.sha256')
    checksum.unlink(missing_ok=True)
    with ZipFile(archive, 'w', ZIP_DEFLATED, compresslevel=9) as bundle:
        for file in sorted(app.rglob('*')):
            if file.is_file():
                bundle.write(file, file.relative_to(app.parent))
    with TemporaryDirectory(prefix='NaiBox 测试 ') as folder, ZipFile(archive) as bundle:
        if archive.stat().st_size > 64 * 1024**2:
            print('::warning::ZIP exceeds 64 MiB. Check the largest compressed files:')
            for item in sorted(bundle.infolist(), key=lambda i: -i.compress_size)[:10]:
                print(f'{item.compress_size / 1024**2:5.1f} MiB  {item.filename}')
        bundle.extractall(folder)
        exe = Path(folder) / app.name / 'NaiBox.exe'
        smoke_log = Path(folder) / 'smoke.log'
        env.update(LOCALAPPDATA=folder, PATH=os.pathsep.join(map(str, paths[-2:])), NAIBOX_SMOKE_LOG=str(smoke_log))
        result = subprocess.run([exe, '--smoke-test'], cwd=folder, env=env, timeout=90)
        if result.returncode:
            if smoke_log.exists():
                print(smoke_log.read_text(encoding='utf-8', errors='replace'), file=sys.stderr)
            raise subprocess.CalledProcessError(result.returncode, [exe, '--smoke-test'])
    with archive.open('rb') as file:
        digest = hashlib.file_digest(file, 'sha256').hexdigest()
    checksum.write_text(f'{digest}  {archive.name}\n', encoding='ascii')
    print(f'{archive.name}  {archive.stat().st_size / 1024**2:.1f} MiB  {digest}')


if __name__ == '__main__':
    main()
