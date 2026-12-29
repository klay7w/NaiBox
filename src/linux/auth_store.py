"""Credential storage backed strictly by the system Secret Service keyring."""
import json

import keyring
from keyring.errors import PasswordDeleteError

ACCOUNT_KEY = 'account'
UNAVAILABLE_MSG = '系统密钥环不可用，请确认 GNOME Keyring 或 KWallet 已启动并解锁'


def _ensure_backend():
    backend = keyring.get_keyring()
    module = type(backend).__module__.lower()
    name = type(backend).__name__.lower()
    if any(token in module for token in ('backends.fail', 'backends.null')) or (
            getattr(backend, 'priority', 1) <= 0 and name in ('keyring', 'failkeyring', 'nullkeyring')):
        raise RuntimeError(UNAVAILABLE_MSG)
    return backend


def save(target, user, password):
    _ensure_backend()
    payload = json.dumps({'user': user, 'password': password}, ensure_ascii=False)
    keyring.set_password(target, ACCOUNT_KEY, payload)


def read(target):
    _ensure_backend()
    raw = keyring.get_password(target, ACCOUNT_KEY)
    if not raw:
        raise RuntimeError('未找到已保存的校园网凭据')
    try:
        data = json.loads(raw)
        user = data['user']
        password = data['password']
    except (ValueError, KeyError, TypeError) as exc:
        raise RuntimeError('已保存的校园网凭据格式异常，请重新设置') from exc
    if not isinstance(user, str) or not isinstance(password, str):
        raise RuntimeError('已保存的校园网凭据格式异常，请重新设置')
    return user, password


def delete(target):
    _ensure_backend()
    try:
        keyring.delete_password(target, ACCOUNT_KEY)
    except PasswordDeleteError:
        pass
