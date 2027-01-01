"""One guarded submission through the university's own login page."""
import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from backend import credentials
from common import diagnose as net
from runtime import DATA, browser_options

TARGET = 'SEU-WLAN/AutoLogin/w.seu.edu.cn'
ENABLED = DATA / 'auto.enabled'
PAUSED = DATA / 'auto.paused'
USER = 'input[type=text][name=DDDDD]:visible'
PASSWORD = 'input[type=password][name=upass]:visible'
BUTTON = 'input[type=button][name="0MKKey"]:visible'
WIRED_BUTTON = 'input[type=button][name="0MKKey"]:visible, input[type=submit][name="0MKKey"]:visible'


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
    credentials.save(TARGET, user, password)
    PAUSED.unlink(missing_ok=True)
    ENABLED.with_suffix('.disabled').unlink(missing_ok=True)
    ENABLED.write_text('')


def forget():
    if ENABLED.exists():
        set_enabled(False)
    credentials.forget(TARGET)
    ENABLED.with_suffix('.disabled').unlink(missing_ok=True)
    PAUSED.unlink(missing_ok=True)


def supports_auto_login(portal_url):
    u = urlsplit(str(portal_url or ''))
    return (u.scheme == 'https' and u.hostname == 'w.seu.edu.cn'
            and u.port in (None, 443) and not u.username and not u.password)


def allowed(url, *, wired=False, portal=None):
    if portal is not None and not supports_auto_login(portal):
        return False
    u = urlsplit(url)
    path = u.path.lower()
    return (u.scheme == 'https' and u.hostname == 'w.seu.edu.cn' and
            u.port in (None, 443, 804) and not u.username and not u.password and
            'logout' not in path)


def _login_request(target, wired=False, portal=None):
    if portal is not None and not supports_auto_login(portal):
        return None
    if target.path.rstrip('/').lower() == '/eportal/portal/login':
        return target.port == 804
    return None


def login(ip, stopping=lambda: False, *, adapter=None):
    sent = False
    ready = False
    wired = net.is_wired(net.network())
    portal_url = net.portal(wired=wired, ip=ip)
    if not supports_auto_login(portal_url) or not allowed(portal_url, wired=wired, portal=portal_url):
        return 'HTTP 认证页不支持自动认证，请手动登录'
    button = WIRED_BUTTON if wired else BUTTON

    def cancelled():
        if stopping() or not ENABLED.exists() or resume_at():
            return True
        current = net.network()
        return (not net.is_campus_link(current)
                or net.is_wired(current) != wired
                or net.portal(wired=wired, ip=current.get('ip', '')) != portal_url
                or current.get('ip') != ip
                or (adapter is not None and current.get('adapter') != adapter))

    def guard(route):
        nonlocal sent
        url = route.request.url
        if not allowed(url, wired=wired, portal=portal_url):
            return route.abort()
        target = urlsplit(url)
        login_port_ok = _login_request(target, wired, portal=portal_url)
        if login_port_ok is not None:
            if not login_port_ok or not ready or sent or cancelled():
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
        browser = pw.chromium.launch(**browser_options(pw), args=['--no-proxy-server'], timeout=15000)
        context = browser.new_context(service_workers='block', accept_downloads=False)
        context.route('**/*', guard)
        context.route_web_socket('**/*', lambda ws: ws.close())
        page = context.new_page()
        page.set_default_timeout(12000)
        page.goto(portal_url, wait_until='domcontentloaded')
        page.locator(button).first.wait_for()
        page.wait_for_function("typeof window.ee === 'function'")
        if not allowed(page.url, wired=wired, portal=portal_url) or cancelled() or net.account(ip) != '离线':
            return '状态变化，取消登录'
        user, password = credentials.read(TARGET)
        ready = True
        page.locator(USER).fill(user)
        page.locator(PASSWORD).fill(password)
        page.locator(button).first.click()
        for _ in range(5):
            page.wait_for_timeout(1200)
            if net.account(ip) == '在线':
                return '校方已确认在线'
        return '未确认登录成功' if sent else '登录请求未发出'
