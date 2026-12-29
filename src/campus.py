"""On-demand SEU self-service with its own local browser profile."""
import re
import sys
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import sync_playwright, Error, TimeoutError
from PySide6.QtCore import QThread, Signal

from runtime import CHANNEL, PROFILE

SERVICE = 'https://selfservice.seu.edu.cn/Self/'
DASHBOARD = SERVICE + 'dashboard'
BILLS = SERVICE + 'bill/monthPay'
LISTS = {'在线': DASHBOARD+'/getOnlineList', '绑定': SERVICE+'service/getMacList'}


def open_profile(pw, *, headless=False):
    if sys.platform == 'win32':
        return pw.chromium.launch_persistent_context(PROFILE,channel=CHANNEL,headless=headless,timeout=12000,
                                                    args=['--no-proxy-server'],accept_downloads=False)
    from linux import browser as linux_browser
    return linux_browser.launch_persistent_context(pw,PROFILE,channel=CHANNEL,headless=headless,timeout=12000,
                                                   args=['--no-proxy-server'],accept_downloads=False)


def read_page(page):
    url = urlsplit(page.url)
    if url.scheme != 'https' or url.netloc != 'selfservice.seu.edu.cn' or not url.path.startswith('/Self/'):
        raise ValueError('未进入学校自助服务')
    return page.evaluate("""() => {
        const clean = el => el?.textContent.trim().replace(/\\s+/g,' ') || '';
        const fields = {};
        for (const dl of document.querySelectorAll('dl'))
            fields[clean(dl.querySelector('dd'))] = clean(dl.querySelector('dt'));
        for (const label of document.querySelectorAll('label'))
            fields[clean(label).replace(/[：:]$/, '')] = clean(label.parentElement.nextElementSibling?.querySelector('span'));
        const links = Array.from(document.links, a => [clean(a),a.href]);
        const tables = Array.from(document.querySelectorAll('table'), table => ({
            headers: Array.from(table.querySelectorAll('thead th'),clean),
            rows: Array.from(table.querySelectorAll('tbody tr'), tr => Array.from(tr.cells,clean))
        }));
        return {fields, links, tables};
    }""")


def add_device(result,source,mac,kind='',stamp='',host=''):
    key = re.sub(r'[-:.\s]','',str(mac)).upper()
    if not re.fullmatch('[0-9A-F]{12}',key) or key in ('000000000000','FFFFFFFFFFFF'):
        return False
    item = result['devices'].setdefault(key,{'kind':'设备','time':'','host':''})
    item[source] = True
    if host:
        item['host'] = str(host).strip()[:64]
    if kind and (source=='在线' or item['kind']=='设备'):
        item['kind'] = str(kind).strip().lstrip('#')[:48] or '设备'
    if source=='在线' or not item.get('在线'):
        item['time'] = str(stamp or '')[:19]
    return True


def read_devices(page,result,source,cancelled):
    # Only read device fields from same-origin responses.
    offset = 0
    previous = None
    sort = 'order=asc' if source=='在线' else 'searchText=&sortName=2&sortOrder=DESC'
    for number in range(1,11):  # Leave incomplete totals unconfirmed after ten pages.
        if cancelled():
            return
        try:
            payload = page.evaluate("""async url => {
                const r = await fetch(url, {mode:'same-origin', redirect:'error', cache:'no-store',
                    headers:{'X-Requested-With':'XMLHttpRequest'},signal:AbortSignal.timeout(4500)});
                if (!r.ok) return null;
                const data = await r.json();
                const rows = Array.isArray(data) ? data : data?.rows;
                if (!Array.isArray(rows)) return null;
                return {total:data.total ?? rows.length, rows:rows.map(d => Array.isArray(d) ?
                    [d[1],d[2],d[3],d[6]] : [d?.mac ?? d?.macAddress,d?.terminalType ?? d?.deviceType,
                    d?.loginTime ?? d?.lastLoginTime,d?.hostName])};
            }""",LISTS[source]+f'?pageNumber={number}&pageSize=50&{sort}')
            if not payload:
                return
            total = int(payload['total'])
        except (Error, ValueError, TypeError):
            return
        rows = payload['rows']
        if rows == previous:
            return
        previous = rows
        valid = [add_device(result,source,*row) for row in rows]
        offset += len(rows)
        if not all(valid) or offset > total:
            return
        if offset == total:
            result['confirmed'].add(source)
            return
        if not rows:
            return


def parse_tables(tables, result, source=None):
    for table in tables:
        heads = table['headers']
        for row in table['rows']:
            if len(row) != len(heads):
                continue
            if len(row) == 8 and heads[0].startswith(('账单开始','Bill Start')):
                result['bills'].append((row[0][:7],row[2],row[6],row[3],row[4]))
                continue
            def column(pattern):
                return next((v for h,v in zip(heads,row) if re.search(pattern,h,re.I)), '')
            mac = column('MAC|物理地址')
            status = source
            if status is None:
                if column('最近登录|最后登录|Last Login|解绑'):
                    status = '绑定'
                elif column('上线时间|在线时长|Login Time|使用时长'):
                    status = '在线'
            if not status or status in result.get('confirmed',()):
                continue
            add_device(result,status,mac,column('终端|设备类型|Terminal'),column('上线时间|登录时间|Login Time'),
                       column('主机名|设备名称|Host Name'))


def collect(page, cancelled):
    home = read_page(page)
    fields = home['fields']
    result = dict(balance=fields.get('账户余额') or fields.get('Balance'),
                  used=fields.get('已用流量') or fields.get('Used Flow'),
                  method=fields.get('计费方式') or fields.get('Charge type'), bills=[],devices={},confirmed=set())
    if not result['balance'] or not result['used']:
        return None  # Dashboard values may arrive after the first render.
    for source in LISTS:
        read_devices(page,result,source,cancelled)
    parse_tables(home['tables'],result)
    urls = {BILLS:None}
    for text,href in home['links']:
        href = urljoin(SERVICE,href)
        source = '在线' if re.search('在线设备|在线终端|在线用户|Online Devices',text) else '绑定' if re.search('我的设备|绑定设备|My Devices',text) else None
        if source and source not in result['confirmed'] and href.startswith(SERVICE) and href != BILLS:
            if not re.search('logout|unbind|delete|remove|offline|disconnect|kick',href,re.I):
                urls[href] = source
    for url,source in urls.items():
        if cancelled():
            break
        try:
            page.goto(url,wait_until='domcontentloaded',timeout=9000)
            page.wait_for_selector('tbody tr td:nth-child(2)',timeout=4500)
            parse_tables(read_page(page)['tables'],result,source)
        except (Error, ValueError):
            continue
    return result


class Query(QThread):
    done = Signal(object,str)
    progress = Signal(str)

    def query_page(self,page):
        # The entry page redirects via JavaScript. Its DOMContentLoaded can wait on SSO.
        try:
            page.goto(SERVICE,wait_until='commit',timeout=12000)
        except TimeoutError:
            self.progress.emit('连接较慢，正在等待…')
        except Error:
            self.progress.emit('连接失败，请刷新浏览器')

        previous = None
        pending = 0
        while not self.isInterruptionRequested() and not page.is_closed():
            url = page.url.split('?')[0].split('#')[0].rstrip('/')
            if url != previous:
                pending = 0
                if url.startswith('chrome-error:'):
                    self.progress.emit('连接失败，请刷新浏览器')
                elif url.startswith('https://auth.seu.edu.cn/'):
                    self.progress.emit('等待统一认证…')
                elif url == DASHBOARD:
                    self.progress.emit('正在读取账户…')
                previous = url
            if url == DASHBOARD:
                try:
                    result = collect(page,self.isInterruptionRequested)
                except Error:
                    result = None  # The page may still be navigating.
                if result:
                    return result
            pending += 1
            if pending == 40 and url in (DASHBOARD,SERVICE.rstrip('/'),'about:blank'):
                self.progress.emit('加载较慢，可在浏览器中刷新')
            page.wait_for_timeout(500)

    def run(self):
        page = None
        try:
            with sync_playwright() as pw, open_profile(pw) as context:
                page = context.pages[0] if context.pages else context.new_page()
                result = self.query_page(page)
            if not self.isInterruptionRequested():
                self.done.emit(result,'' if result else '已取消查询')
        except ValueError as error:
            self.done.emit(None,str(error))
        except Error:
            if page is None:
                self.done.emit(None,'浏览器启动失败，请检查 Microsoft Edge' if CHANNEL else '浏览器启动失败，请安装 Chromium')
            else:
                self.done.emit(None,'已取消查询' if page.is_closed() else '查询中断，请重试')
