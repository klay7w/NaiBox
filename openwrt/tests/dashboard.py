"""Run only against tests/lab.sh on a fresh, restricted QEMU snapshot after smoke.sh."""
import json
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from account import campus, snapshot


def mock_account(route):
    url = route.request.url
    if url == campus.DASHBOARD:
        route.fulfill(content_type='text/html; charset=utf-8', body=(
            '<dl><dd>账户余额</dd><dt>36.80元</dt></dl><dl><dd>已用流量</dd><dt>18.6GB</dt></dl>'
            '<dl><dd>计费方式</dd><dt>校园网学生套餐</dt></dl>'))
    elif url == campus.BILLS:
        rows = ''.join(f'<tr><td>2026-{i:02}</td><td></td><td>学生套餐</td><td>10</td><td>0</td>'
                       f'<td></td><td>{mb}</td><td></td></tr>' for i, mb in
                       enumerate([9000,13000,8400,17000,20100,15000,11000,7900,18000,7200], 1))
        route.fulfill(content_type='text/html; charset=utf-8', body=(
            '<table><thead><tr><th>账单开始</th>'+'<th></th>'*7+'</tr></thead><tbody>'+rows+'</tbody></table>'))
    elif url.split('?')[0] in campus.LISTS.values():
        route.fulfill(json=[{'mac': '112233445566', 'deviceType': '手机', 'hostName': 'private-host'}])
    else:
        route.abort()


demo = '--demo' in sys.argv
with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=not demo, args=['--no-proxy-server'])
    mock = browser.new_page()
    mock.route('**/*', mock_account)
    mock.goto(campus.DASHBOARD)
    sample = snapshot(campus.collect(mock, lambda: False))
    payload = json.dumps(sample, ensure_ascii=False).encode()
    assert all(word not in payload for word in (b'112233445566', b'private-host'))
    assert sample['bills'][0]['fee'] == 10 and sample['confirmed']
    page = browser.new_page(ignore_https_errors=True, no_viewport=demo,
                            viewport=None if demo else {'width': 1150, 'height': 1300})
    mock.close()
    base = 'https://127.0.0.1:18443/cgi-bin/luci/'
    # Keep even links opened in new tabs inside the isolated test setup.
    page.context.route('**/*', lambda r: r.continue_() if r.request.url.startswith('https://127.0.0.1:18443/') else r.abort())
    page.goto(base)
    page.get_by_role('button', name='Log in').click()
    page.wait_for_timeout(2300)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda req: errors.append('account uploaded') if '36.80' in (req.post_data or '') else None)
    page.goto(base+'admin/services/naibox')
    page.set_default_timeout(10000)
    box = page.locator('.box').filter(has=page.locator('[data-go="nav:0"]'))
    dlg = page.locator('dialog').filter(has=page.locator('[data-go="close"]'))

    def control(key):
        return (dlg if dlg.is_visible() else page).locator('[data-go="'+key+'"]').first

    def click(key):
        control(key).click()

    def pick(key, value):
        page.locator('[data-pick="'+key+'"]').select_option(str(value))

    def load_account():
        click('nav:1')
        with page.expect_file_chooser() as chooser:
            click('import')
        chooser.value.set_files({'name': 'mock.json', 'mimeType': 'application/json', 'buffer': payload})
        expect(box).to_contain_text('36.80 元')

    def shot(name):
        if '--screenshots' in sys.argv:
            page.mouse.move(5,5)
            box.screenshot(path='dist/openwrt/'+name+'.png')

    def switch(key):
        button = control(key)
        before = button.get_attribute('aria-checked')
        click(key)
        expect(button).to_have_attribute('aria-checked', 'false' if before == 'true' else 'true', timeout=14000)

    if '--first-run' in sys.argv:
        expect(box).to_contain_text('2 / 4', timeout=30000)
        expect(box.get_by_role('switch', name='后台监测')).to_have_attribute('aria-checked', 'false')
        expect(box.get_by_role('switch', name='自动认证')).to_have_attribute('aria-checked', 'false')
        click('enabled')
        expect(box).to_contain_text('3 / 4', timeout=30000)
        click('auth')
        page.locator('#user').fill('200000000')
        page.locator('#password').fill('NaiBox-lab-only')
        click('save')
        expect(dlg).not_to_be_visible(timeout=15000)
        expect(box.get_by_role('switch', name='自动认证')).to_have_attribute('aria-checked', 'true')
        expect(box.get_by_text('快速上手', exact=True)).not_to_be_visible(timeout=30000)
        print('PASS read-only portal status and first-run guide', flush=True)
    expect(box).to_contain_text('外网可用', timeout=30000)
    if demo:
        load_account()
        click('nav:0')
        box.evaluate("""box => {
            const note = document.createElement('p');
            note.textContent = '隔离模拟环境 · 数据均为测试用途，请勿输入真实账号或密码';
            note.style.cssText = 'background:#fff3d9;color:#794100;padding:8px;text-align:center';
            box.prepend(note);
            document.title = 'NaiBox · 隔离模拟环境';
            box.scrollIntoView({block:'center'});
        }""")
        print('模拟路由器已就绪，关闭浏览器窗口即可结束。', flush=True)
        page.wait_for_event('close', timeout=0)
        sys.exit(0)
    expect(control('dismiss')).not_to_be_visible()
    click('nav:3')
    click('guide')
    click('dismiss')
    page.wait_for_timeout(3500)
    shot('network')
    for i in range(5):
        click('metric:'+str(i))
    pick('range', 0)
    click('metric:4')
    for key in ('details','speed','check'):
        click('more')
        click(key)
        expect(dlg).to_be_visible()
        if key == 'details':
            expect(dlg).to_contain_text('发送速率')
        click('close')
    load_account()
    shot('account')
    click('sub:1')
    expect(box).to_contain_text('5566')
    click('sub:2')
    expect(box).to_contain_text('100.00 元')
    click('clear')
    expect(box).not_to_contain_text('36.80')
    click('nav:2')
    pick('days', 1)
    for i in range(6):
        pick('chart', i)
    expect(page.locator('.heat span')).to_have_count(14*24)
    shot('statistics')
    click('sub:1')
    expect(box).to_contain_text('地点备注')
    click('sub:2')
    pick('when', 0)
    click('repair')
    with page.expect_download() as download:
        click('report')
    click('close')
    report = download.value.path().read_text(encoding='utf-8')
    assert '网关' in report and all(w not in report for w in ('192.0.2','200000000','Demo','02:00:'))
    click('nav:3')
    expect(box).to_contain_text('v1.0.0-beta.1')
    pick('unit', 1)
    shot('settings')
    click('log')
    expect(dlg).to_contain_text('网关')
    click('close')
    page.set_viewport_size({'width': 375,'height': 900})
    for i in range(4):
        click('nav:'+str(i))
        assert box.evaluate('(e)=>e.scrollWidth<=e.clientWidth+1'), i
    page.set_viewport_size({'width': 1150,'height': 1300})
    print('PASS dashboard, account, charts, report, mobile layout', flush=True)
    if '--controls' in sys.argv:
        page.on('dialog', lambda d: d.accept())
        switch('startup')
        switch('startup')
        click('manage')
        page.locator('#user').fill('invalid')
        page.locator('#password').fill('test-only')
        click('save')
        expect(dlg).to_contain_text('请填写')
        click('forget')
        expect(box).to_contain_text('未设置')
        click('manage')
        page.locator('#user').fill('200000000')
        page.locator('#password').fill('NaiBox-lab-only')
        page.wait_for_timeout(3600)
        click('save')
        expect(box).to_contain_text('已启用', timeout=10000)
        click('nav:0')
        for k in ('auth','reconnect','enabled'):
            switch(k)
            switch(k)
        click('more')
        click('pause:15')
        expect(dlg).not_to_be_visible()
        expect(page.locator('main .row small').filter(has_text='恢复')).to_be_visible()
        click('more')
        click('pause:0')
        expect(dlg).not_to_be_visible()
        expect(page.locator('main .row small').filter(has_text='恢复')).not_to_be_visible()
        click('connect')
        expect(control('connect')).to_have_text('连接', timeout=15000)
        page.wait_for_timeout(24000)
        expect(control('connect')).to_have_text('连接')
        click('connect')
        expect(box).to_contain_text('外网可用', timeout=40000)
        print('PASS credentials, startup, monitoring, auth, pause, manual disconnect and reconnect')
    assert not errors, errors
    browser.close()
