"""Use the desktop Secret Service. The secret only travels over stdin/stdout."""
import json
import subprocess


def secret(target, *args, value=''):
    try:
        return subprocess.run(['secret-tool', *args, 'application', 'NaiBox', 'target', target],
                              input=value, capture_output=True, encoding='utf-8', timeout=15, check=True).stdout
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError('请安装 libsecret-tools 并解锁桌面密钥环') from error


def save(target, user, password):
    secret(target, 'store', '--label=NaiBox SEU-WLAN', value=json.dumps([user, password]))


def read(target):
    return tuple(json.loads(secret(target, 'lookup')))


def forget(target):
    secret(target, 'clear')
