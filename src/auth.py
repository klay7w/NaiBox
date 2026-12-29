"""One guarded submission through the university's own login page."""
import sys
import time
from urllib.parse import urlsplit

if sys.platform == 'win32':
    import pywintypes
    import win32cred
else:
    from linux import auth_store, browser as linux_browser
from playwright.sync_api import sync_playwright

import diagnose as net
from runtime import CHANNEL, DATA

TARGET = 'SEU-WLAN/AutoLogin/w.seu.edu.cn'
ENABLED = DATA / 'auto.enabled'
PAUSED = DATA / 'auto.paused'
USER = 'input[type=text][name=DDDDD]:visible'
PASSWORD = 'input[type=password][name=upass]:visible'
BUTTON = 'input[type=button][name="0MKKey"]:visible'


def resume_at():
    try:
        stamp = int(ENABLED.read_text('ascii') or 0)
        return stamp if stamp > time.time() else 0
    except (FileNotFoundError, ValueError):
        return 0


def pause(minutes):
    if ENABLED.exists():
        deadline = max(resume_at(),int(time.time()+60*minutes)) if minutes else 0
        tmp = ENABLED.with_suffix('.tmp')
        tmp.write_text(str(deadline) if deadline else '',encoding='ascii')
        tmp.replace(ENABLED)


def set_enabled(enabled):
    inactive = ENABLED.with_suffix('.disabled')
    source, destination = (inactive, ENABLED) if enabled else (ENABLED, inactive)
    source.replace(destination)
    if enabled:
        ENABLED.write_text('')


def save(user, password):
    if sys.platform == 'win32':
        win32cred.CredWrite(dict(Type=win32cred.CRED_TYPE_GENERIC, TargetName=TARGET,
                                UserName=user, CredentialBlob=password,
                                Persist=win32cred.CRED_PERSIST_LOCAL_MACHINE), 0)
    else:
        auth_store.save(TARGET, user, password)
    PAUSED.unlink(missing_ok=True)
    ENABLED.with_suffix('.disabled').unlink(missing_ok=True)
    ENABLED.write_text('')


def forget():
    ENABLED.unlink(missing_ok=True)
    ENABLED.with_suffix('.disabled').unlink(missing_ok=True)
    if sys.platform == 'win32':
        try:
            win32cred.CredDelete(TARGET, win32cred.CRED_TYPE_GENERIC, 0)
        except pywintypes.error as e:
            if e.winerror != 1168:
                raise
    else:
        auth_store.delete(TARGET)
    PAUSED.unlink(missing_ok=True)


def allowed(url):
    u = urlsplit(url)
    return (u.scheme == 'https' and u.hostname == 'w.seu.edu.cn' and
            u.port in (None, 443, 804) and not u.username and not u.password and
            'logout' not in u.path.lower())


def login(ip, stopping=lambda: False, *, adapter=None):
    sent = False
    ready = False

    def cancelled():
        if stopping() or not ENABLED.exists() or resume_at():
            return True
        current = net.network()
        return current.get('ip') != ip or (adapter is not None and current.get('adapter') != adapter)

    def guard(route):
        nonlocal sent
        url = route.request.url
        if not allowed(url):
            return route.abort()
        target = urlsplit(url)
        if target.path.rstrip('/') == '/eportal/portal/login':
            if target.port != 804 or not ready or sent or cancelled():
                return route.abort()
            sent = True
        # A browser may otherwise follow a redirect without invoking guard again.
        try:
            response = route.fetch(max_redirects=0, timeout=10000)
            if 300 <= response.status < 400:
                return route.abort()
            return route.fulfill(response=response)
        except Exception:
            return route.abort()

    with sync_playwright() as pw:
        if sys.platform == 'win32':
            browser = pw.chromium.launch(channel=CHANNEL, args=['--no-proxy-server'], timeout=15000)
        else:
            browser = linux_browser.launch(pw, channel=CHANNEL, args=['--no-proxy-server'], timeout=15000)
        context = browser.new_context(service_workers='block', accept_downloads=False)
        context.route('**/*', guard)
        context.route_web_socket('**/*', lambda ws: ws.close())
        page = context.new_page()
        page.set_default_timeout(12000)
        page.goto(net.PORTAL, wait_until='domcontentloaded')
        page.locator(BUTTON).wait_for()
        page.wait_for_function("typeof window.ee === 'function'")
        if not allowed(page.url) or cancelled() or net.account(ip) != '离线':
            return '状态变化，取消登录'
        if sys.platform == 'win32':
            cred = win32cred.CredRead(TARGET, win32cred.CRED_TYPE_GENERIC, 0)
            username, password = cred['UserName'], cred['CredentialBlob'].decode('utf-16-le')
        else:
            username, password = auth_store.read(TARGET)
        ready = True
        page.locator(USER).fill(username)
        page.locator(PASSWORD).fill(password)
        page.locator(BUTTON).click()
        for _ in range(5):
            page.wait_for_timeout(1200)
            if net.account(ip) == '在线':
                return '校方已确认在线'
        return '未确认登录成功' if sent else '登录请求未发出'
