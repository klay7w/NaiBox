import pywintypes
import win32cred
# pywin32's CredRead converts LastWritten FILETIME via a C-level import of win32timezone.
import win32timezone  # noqa: F401


def save(target, user, password):
    win32cred.CredWrite(dict(Type=win32cred.CRED_TYPE_GENERIC, TargetName=target,
                            UserName=user, CredentialBlob=password,
                            Persist=win32cred.CRED_PERSIST_LOCAL_MACHINE), 0)


def forget(target):
    try:
        win32cred.CredDelete(target, win32cred.CRED_TYPE_GENERIC, 0)
    except pywintypes.error as e:
        if e.winerror != 1168:
            raise


def read(target):
    cred = win32cred.CredRead(target, win32cred.CRED_TYPE_GENERIC, 0)
    return cred['UserName'], cred['CredentialBlob'].decode('utf-16-le')
