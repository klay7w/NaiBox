from contextlib import ExitStack
import json
from datetime import datetime
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

from backend import probes, system, tray
from common import campus, diagnose, health, monitor
from ui import dashboard, quickstart
from runtime import WINDOWS

windows = unittest.skipUnless(WINDOWS, 'Windows API')
NOW = int(time.time())


def sample(offset, **changes):
    row = dict(ts=NOW+offset, state='正常', wifi=diagnose.SSID, ip='10.0.0.1',
               external='正常', ping='3ms', account='在线', probes=[1, 3, 5])
    return dict(row, **changes)


def event(offset, code):
    return dict(event=code, time=datetime.fromtimestamp(NOW+offset).astimezone().isoformat())


class HealthTests(unittest.TestCase):
    def test_unknown_wifi_is_not_a_recovered_outage(self):
        unknown = {'ts': NOW-5, 'wifi': diagnose.UNKNOWN_WIFI, 'state': diagnose.UNKNOWN_WIFI}
        rows = health.combine([unknown,sample(-1)],[],NOW)
        incident, = health.incidents(rows)
        self.assertEqual(incident.kind,'无线状态未知')
        self.assertIn(incident.kind,health.HINTS)
        self.assertIsNone(incident.restored)

    def test_adapter_change_starts_new_measurement_window(self):
        rows = health.combine([sample(-5,adapter='WLAN 3',bssid='a'),sample(-1,adapter='Wi-Fi',bssid='b')],[],NOW)
        self.assertEqual(rows[-1]['count'],3)
        self.assertFalse(health.access_points(rows)[1])

    def test_summary_and_chart_skip_monitor_breaks(self):
        t = datetime(2026,12,15,12).timestamp()
        rows = health.combine([sample(0,ts=t,external='curl-28',probes=[320]*3),
                               dict(action='停止监测',ts=t+4),sample(0,ts=t+8)], [], t+8)
        self.assertEqual(health.daily_summary(rows,t)[1:], (0,0))
        for mode in (1,4):
            self.assertEqual(health.chart_data(rows,[],datetime.fromtimestamp(t).date(),1,mode), [0])

    @windows
    def test_checkup_without_address(self):
        data = dict.fromkeys(['model','radio','band','channel','signal','bssid','rx','tx','gateway','dhcp'],'')
        data.update(wifi=diagnose.SSID,ip='169.254.0.1',adapter='WLAN')
        with patch.object(diagnose,'network',return_value=data),patch.object(probes,'run') as run, \
                patch.object(diagnose,'fetch') as fetch:
            run.return_value.stdout=b'MAC Randomization : Disabled\nDNS server : 10.1.1.1'
            result = dict(diagnose.checkup('网络体检'))
            self.assertEqual(result['随机硬件地址'],'Disabled')
            self.assertEqual(result['DNS 服务器'],'10.1.1.1')
            self.assertIn('地址异常',result)
            fetch.assert_not_called()

    def test_outage_replay_and_report(self):
        offline = dict(external='curl-28',account='未知/curl-28',bssid='aa:bb:cc:dd:ee:ff')
        rows = health.combine([sample(-40,**offline),sample(-35,**offline),sample(-30,**offline),
            dict(ts=NOW-25,action='开始自动重连'),sample(-10,state='校园网账号离线',account='离线',external='302'),
            dict(ts=NOW-5,action='开始自动认证'),sample(0,action='认证后复查')],
            [dict(event(-24,'8003'),reason='secret'),event(-20,'8001')],NOW)
        incident, = health.incidents(rows)
        self.assertEqual(incident.restored,NOW)
        self.assertTrue(incident.automatic)
        self.assertEqual(len(incident.points),9)
        self.assertEqual([n for _,n in health.transitions(incident)],[3,1,1,1,1,1,1])
        report = health.report(incident)
        self.assertIn('开始自动重连',report)
        self.assertIn('40 秒',report)
        for private in ['secret',offline['bssid'],'10.0.0.1']:
            self.assertNotIn(private,report)
        first = datetime.fromtimestamp(NOW).date()
        self.assertEqual(health.chart_data(rows,[incident],first,1,2),[1])
        self.assertEqual(health.chart_data(rows,[incident],first,1,3),[40])

    def test_roaming_and_midnight(self):
        t = datetime(2026,12,16).timestamp()
        rows = health.combine([sample(0,ts=t-5,bssid='A',external='curl-28'),sample(0,ts=t+5,bssid='B'),
                               sample(0,ts=t+65,bssid='C')],[],t+65)
        groups,switches = health.access_points(rows)
        self.assertEqual(len(groups),3)
        self.assertEqual(switches,[(t+5,'A','B')])
        date = datetime.fromtimestamp(t-5).date()
        self.assertEqual(health.chart_data(rows,[],date,2,1),[5,5])
        self.assertEqual(health.daily_summary(rows,t)[1],5)
        heat = health.chart_data(rows,[],date,2,5)
        self.assertIsNone(heat[0][22])
        self.assertEqual(heat[1][0],3)

    def test_stalled_link_before_dns(self):
        samples = [sample(-30+i*10,account='未知/'+code,external=code,backup=code,ping='无响应',campus=code)
                   for i,code in enumerate(['curl-6','curl-28','curl-6'])]
        for r in samples:
            r['state'] = diagnose.classify(r)
        e, = health.incidents(health.combine(samples+[sample(0)],[],NOW))
        self.assertEqual(e.kind,'网关与校内失联')
        self.assertEqual([n for _,n in health.transitions(e)],[3,1])
        self.assertEqual(health.problem(sample(0,external='curl-6',backup='curl-6')),'域名解析异常')

    def test_device_and_bill_rows(self):
        result = dict(bills=[],devices={})
        campus.parse_tables([
            dict(headers=['MAC 地址','终端信息','最近登录时间'],rows=[['aa-bb-cc-dd-ee-ff','PC','昨天']]),
            dict(headers=['上线时间','MAC信息','终端类型'],rows=[['今天','AA:BB:CC:DD:EE:FF','PC']]),
            dict(headers=['账单开始时间','账单结束时间','套餐','月租','计费','时长','流量','出账'],
                 rows=[['2026-10-01','','A','0','0','60','2048','']]),
            dict(headers=['MAC','IP'],rows=[['not a mac','123456789012']])],result)
        device = result['devices']['AABBCCDDEEFF']
        self.assertEqual(len(result['devices']),1)
        self.assertEqual(device['kind'],'PC')
        self.assertTrue(device['在线'] and device['绑定'])
        self.assertEqual(device['time'],'今天')
        self.assertEqual(result['bills'],[('2026-10','A','2048','0','0')])

    @windows
    def test_ping(self):
        mixed = ('时间<1ms TTL=64\n请求超时\n时间=9ms TTL=64\n'
                 '已发送 = 3，已接收 = 2，丢失 = 1 (33% 丢失)').encode('gbk')
        self.assertEqual(probes.parse_ping(mixed), ('4.75ms', [0.5, 9, None]))
        self.assertEqual(probes.parse_ping(b'Sent = 3, Received = 0, Lost = 3 (100% loss)'),
                         ('无响应', [None]*3))
        self.assertEqual(probes.parse_ping(b'command failed'), ('探测失败', []))
        self.assertEqual(diagnose.ping('', ''), ('无网关', []))

    def test_old_logs_and_window(self):
        self.assertEqual(health.packets({'ping':'<1ms'}), [0.5])
        self.assertEqual(health.packets({'ping':'无响应'}), [None])
        self.assertEqual(health.metrics([]), (None, None, None))
        self.assertEqual(health.metrics([1, 5, None, 11]), (5, 5, 25))
        rows = health.combine([sample(-60),sample(-30),sample(0)], [], NOW)
        self.assertEqual([r['count'] for r in rows], [3,6,6])
        self.assertEqual(health.quality(rows[0]), '网关稳定')
        rows = health.combine([sample(-40),sample(-20),sample(0, ip='10.0.0.2')], [event(-33,'8003')], NOW)
        self.assertEqual([r['count'] for r in rows if 'state' in r], [3,3,3])

    def test_loss_not_auth_failure(self):
        row = health.combine([sample(0, probes=[None]*3)], [], NOW)[0]
        self.assertEqual(health.quality(row), '网关响应不稳')
        self.assertEqual(health.problem(row), '网关波动')
        self.assertFalse(monitor.eligible(row, row))
        backup = sample(0, external='curl-28', backup='200')
        self.assertEqual(health.problem(backup),'主站异常')
        self.assertIn('备用站可达', tray.describe(dict(backup, time=datetime.now().isoformat()), datetime.now(), details=True))
        self.assertEqual(health.problem(sample(0,account='未知/curl-28')),'认证查询超时')

    def test_wireless_replay(self):
        down, up = event(-35,'8003'), event(-29,'8001')
        rows = health.combine([sample(-41),down,sample(-30,state='未连接 SEU-WLAN',external=''),
                               sample(-12,external='curl-28'),sample(0)], [up,down], NOW)
        incidents = health.incidents(rows)
        self.assertEqual(len(incidents),1)
        e = incidents[0]
        self.assertEqual(e.end-e.start,6)
        self.assertEqual(len(e.points),6)
        self.assertTrue(health.reachable(e.points[-1]))
        self.assertEqual(health.daily_summary(rows,NOW-60)[0], NOW-29)

    def test_group_and_daily(self):
        bad = dict(external='curl-28', probes=[300,400,500])
        rows = health.combine([sample(-150, **bad),sample(-140, **bad),sample(0)], [], NOW)
        self.assertEqual(health.daily_summary(rows,NOW-200), (None,10,10))
        self.assertEqual(len(health.incidents(rows)),1)
        self.assertIsNone(health.incidents(rows)[0].end)

    def test_periods(self):
        t = datetime(2026,12,10,9,52).timestamp()
        records = [dict(ts=t+i*86400) for i in range(4)]
        self.assertEqual(health.patterns(records[:2]), [])
        self.assertEqual(len(health.patterns(records)),2)
        records[1]['reason'] = '网络被用户断开。'
        self.assertEqual(len(health.patterns(records)),1)
        self.assertEqual(health.patterns(records)[0][0], '第 52 分钟')
        irregular = [dict(ts=t+i*3600+(-1)**i) for i in range(4)]
        self.assertEqual(health.patterns(irregular)[0][0],'间隔约 1 小时')

    def test_log_tail_and_rotation(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'diagnosis.jsonl'
            history = health.History(path)
            entry = json.dumps(event(-2,'8003')).encode()
            path.write_bytes(b'broken\n'+entry)
            self.assertEqual(history.read(NOW), [])
            with path.open('ab') as file:
                file.write(b'\n')
            self.assertEqual(len(history.read(NOW)),1)
            self.assertEqual(len(history.read(NOW)),1)
            path.rename(path.with_name(path.name+'.1'))
            path.write_bytes(entry+b'\n')
            self.assertEqual(len(history.read(NOW)),2)


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyleSheet(dashboard.STYLE)

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(dashboard.Reader,'start'))
        self.stack.enter_context(patch.object(dashboard.WirelessTask,'start'))
        self.running = self.stack.enter_context(patch.object(monitor,'running',return_value=True))
        self.temp = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.object(dashboard,'QSettings',return_value=QSettings(
            str(self.temp/'settings.ini'),QSettings.IniFormat)))
        self.w = dashboard.Dashboard()
        self.addCleanup(self.w.close)
        self.w.setAttribute(Qt.WA_DontShowOnScreen)
        self.w.show()
        self.w.timer.stop()

    def test_navigation_and_history(self):
        w = self.w
        w.update_data([],[],'')
        self.assertFalse(w.jump.isEnabled())
        rows = health.combine([sample(-5),sample(0,external='curl-28',backup='200')],
                              [event(-20,'8003'),event(-19,'8001')],NOW)
        w.update_data(rows,health.incidents(rows),'')
        self.assertIn('外网可用',w.connection.text())
        self.assertIn('备用站',w.connection.toolTip())
        self.assertEqual([v.text() for v in w.numbers],['3','2.4','0'])
        self.assertTrue(all(len(t.points)==2 for t in w.sparks))
        self.assertFalse(w.trend.isVisible())
        w.values[2].click()
        self.assertEqual(w.trend.index,2)
        self.assertTrue(w.trend.isVisible())
        w.values[2].click()
        self.assertFalse(w.trend.isVisible())
        w.activities[0][0].click()
        self.assertEqual(w.event_title.text(),'主站异常')
        w.kind.setCurrentText('认证待核实')
        self.assertEqual(w.list.count(),0)
        self.assertTrue(w.no_events.isVisible())
        self.assertFalse(w.replay_panel.isVisible())
        self.assertFalse(w.total.text())
        w.nav[2].click()
        w.stats.setCurrentIndex(0)
        self.assertEqual(w.totals[0].text(), '1')
        w.jump.click()
        self.assertTrue(w.replay_panel.isVisible())
        self.assertEqual(w.event_title.text(),'无线断开')
        self.assertEqual(w.pages.currentIndex(),2)
        self.assertEqual(w.stats.currentIndex(),2)
        self.assertEqual(sum(w.daily_bars.counts),1)
        w.days.setCurrentIndex(0)
        self.assertEqual(len(w.daily_bars.counts),7)
        self.assertEqual(sum(w.daily_bars.counts),1)
        w.nav[3].click()
        self.assertEqual(w.password.echoMode(),QLineEdit.Password)
        w.resize(400,540)
        for i in range(4):
            w.nav[i].click()
            self.app.processEvents()
            self.assertEqual(w.pages.currentWidget().horizontalScrollBar().maximum(),0)
        w.navigate(0)
        self.app.processEvents()
        for b,spark in zip(w.values,w.sparks):
            self.assertTrue(b.rect().contains(spark.geometry()))

    def test_wireless_controls(self):
        w = self.w
        w.wlan_result(('WLAN',diagnose.SSID,True),'')
        self.assertEqual(w.connect_btn.text(),'断开')
        self.assertTrue(w.auto_wifi.isChecked())
        with patch.object(w,'request_wifi') as request, patch.object(
                dashboard.QMessageBox,'question',return_value=dashboard.QMessageBox.No):
            w.connect_btn.click()
            request.assert_not_called()
            w.auto_wifi.click()
            request.assert_called_once_with('manual')
        w.wlan_result(('WLAN','',False),'')
        self.assertEqual(w.connect_btn.text(),'连接')
        self.assertTrue(w.portal.isEnabled())
        with patch.object(dashboard.webbrowser,'open') as open_url:
            w.portal.click()
            open_url.assert_called_once_with(diagnose.PORTAL)
        w.connect_btn.click()
        self.assertEqual(w.wlan.action,'connect')
        with patch.object(dashboard.QMessageBox,'warning') as warning:
            w.wlan_result(None,'无线状态已变化，请重试')
            warning.assert_not_called()
        self.assertTrue(w.notice.isVisible())
        self.assertEqual(w.notice.text(),'无线状态已变化，请重试')
        w.wlan.action = ''
        w.wlan_result(('WLAN','',True),'')
        self.assertTrue(w.connect_btn.isEnabled())
        self.assertTrue(w.notice.isVisible())
        w.wlan_result(('WLAN','',True),'')
        self.assertFalse(w.notice.isVisible())

    def test_wifi_refresh_keeps_click_and_rechecks_target(self):
        w = self.w
        state = ('WLAN',diagnose.SSID,False)
        w.wlan_result(state,'')
        w.request_wifi()
        self.assertTrue(w.auto_wifi.isEnabled())
        self.assertTrue(w.connect_btn.isEnabled())
        w.auto_wifi.click()
        self.assertFalse(w.auto_wifi.isEnabled())
        self.assertEqual(w.wlan.action,'')
        w.wlan_result(state,'')
        self.assertEqual(w.wlan.action,'auto')
        self.assertEqual(w.wlan.expected,state)
        self.assertFalse(w.auto_wifi.isEnabled())
        w.wlan_result(('WLAN',diagnose.SSID,True),'')
        w.request_wifi()
        w.auto_wifi.click()
        w.wlan_result(('WLAN','Other',True),'')
        self.assertEqual(w.wlan.action,'')
        self.assertTrue(w.auto_wifi.isChecked())
        self.assertIn('已变化',w.notice.text())

    @windows
    def test_wifi_unavailable_reasons(self):
        w = self.w
        connected = 'Name : WLAN\n SSID : SEU-WLAN\n Profile : SEU-WLAN'
        profile = 'Name : SEU-WLAN\n SSID name : "SEU-WLAN"'
        for raw,reply,message in [('Name : WLAN', 'Name : Other\n SSID name : "Other"', '未保存'),
                                  (connected, RuntimeError('请检查配置权限'), '权限'),
                                  (connected, profile, '连接模式')]:
            with self.subTest(message=message), patch.object(dashboard.wireless,'wlan',side_effect=[raw,reply]):
                w.request_wifi()
                w.wlan.run()
                w.wlan.finished.emit()
                self.assertFalse(w.auto_wifi.isEnabled())
                self.assertIn(message,w.notice.text())
                self.assertTrue(w.notice.isVisible())
                self.assertTrue(w.portal.isEnabled())

    def test_failed_wifi_check_does_not_reuse_old_sample(self):
        w = self.w
        self.assertEqual(w.connection.text(),'正在检测')
        rows = health.combine([sample(-2,adapter='Wi-Fi',signal='85%')],[],NOW)
        for reason in ['未找到无线网卡','无线访问被拒绝','无线查询超时']:
            with self.subTest(reason=reason), patch.object(dashboard.wireless,'status',side_effect=RuntimeError(reason)):
                w.request_wifi()
                w.wlan.run()
                w.wlan.finished.emit()
                w.update_data(rows,[],'')
                self.assertEqual(w.connection.text(),'无线状态未知')
                self.assertEqual(w.notice.text(),reason)
                self.assertEqual(w.signal.text(),'—')
                self.assertFalse(w.auto_wifi.isEnabled())
                self.assertEqual(w.connect_btn.text(),'Wi-Fi 设置 ↗')
                with patch.object(system, "open_wifi") as settings:
                    w.connect_btn.click()
                    settings.assert_called_once_with()
        w.wlan_result(('Wi-Fi',diagnose.SSID,True),'')
        self.assertEqual(w.connection.text(),'已连接')
        self.assertFalse(w.notice.isVisible())
        self.assertTrue(w.auto_wifi.isEnabled())
        w.wlan_result(('Wi-Fi','',True),'')
        self.assertEqual(w.connection.text(),'未连接')

    def test_manual_portal_and_logout_have_independent_controls(self):
        w = self.w
        for state in (None, ('Wi-Fi','Other',True), ('Wi-Fi',diagnose.SSID,True)):
            with self.subTest(state=state), patch.object(dashboard.webbrowser,'open') as browser, \
                    patch.object(dashboard.Popup,'open_at_button',autospec=True) as opened:
                w.wlan_result(state,'' if state else '无线访问被拒绝')
                w.portal.click()
                browser.assert_called_once_with(diagnose.PORTAL)
                w.more_menu()
                menu = opened.call_args.args[0]
                logout = next(a for a in menu.actions() if '注销校园网' in a.text())
                self.assertEqual(logout.isEnabled(),bool(state and state[1]==diagnose.SSID))

    @windows
    def test_first_connection_and_builtin_wifi_controls(self):
        w = self.w
        raw = '名称：Wi-Fi\n 说明：Realtek 8852CE WiFi 6E PCI-E NIC\n'
        profile = '名称：校园网\n SSID 名称：“SEU-WLAN”\n 连接模式：自动连接'
        with patch.object(dashboard.wireless,'wlan',side_effect=[raw,'',raw+'SSID：SEU-WLAN\n 配置文件：校园网',profile]):
            w.request_wifi()
            w.wlan.run()
            w.wlan.finished.emit()
            self.assertFalse(w.auto_wifi.isEnabled())
            self.assertTrue(w.connect_btn.isEnabled())
            with patch('os.startfile') as settings:
                w.connect_btn.click()
                settings.assert_called_once_with('ms-settings:network-wifi')
            w.request_wifi()
            w.wlan.run()
            w.wlan.finished.emit()
            self.assertTrue(w.auto_wifi.isEnabled())
            self.assertTrue(w.portal.isEnabled())
            self.assertEqual(w.connect_btn.text(),'断开')
            rows = health.combine([sample(-1,adapter='WLAN 3',signal='85%')],[],NOW)
            w.update_data(rows,[],'')
            self.assertEqual(w.signal.text(),'—')

    def test_long_adapter_name_fits_details(self):
        name = 'Qualcomm FastConnect 7800 Wi-Fi 7 High Band Simultaneous (HBS) Network Adapter'
        with patch.object(dashboard.QDialog,'open'):
            self.w.check.title = '连接详情'
            self.w.tool_result([('网卡',name)])
        dialog = self.w.findChild(dashboard.QDialog)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.show()
        self.addCleanup(dialog.close)
        self.app.processEvents()
        adapter = next(v for v in dialog.findChildren(dashboard.QLabel) if v.text()==name)
        self.assertTrue(adapter.wordWrap())
        self.assertGreaterEqual(adapter.height(),adapter.heightForWidth(adapter.width()))
        self.assertEqual(dialog.findChild(dashboard.QScrollArea).horizontalScrollBar().maximum(),0)

    def test_home_feedback(self):
        w = self.w
        w.wlan_result(('WLAN',diagnose.SSID,True),'')
        rows = health.combine([sample(-4,signal='85%',band='5GHz')],[event(-5,'8001')],NOW)
        w.update_data(rows,[],'')
        self.assertTrue(w.portal.property('online'))
        self.assertTrue(w.portal.isEnabled())
        self.assertTrue(w.activities[0][0].testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertEqual(w.signal.text(),'85 %')
        self.assertIn('5 GHz',w.channel.text())
        self.assertIn('网关 3 ms',health.describe(rows[-1])[1])
        self.assertEqual(health.display_units('<1ms'),'<1 ms')
        rows = health.combine([sample(-1,state='校园网账号离线',account='离线',external='302')],[],NOW)
        w.update_data(rows,health.incidents(rows),'')
        self.assertFalse(w.portal.property('online'))
        self.assertFalse(w.activities[0][0].testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertTrue(w.activities[0][0].isEnabled())

    def test_empty_statistics(self):
        w = self.w
        w.navigate(2)
        self.assertFalse(w.matches_panel.isVisible())
        self.assertFalse(w.pattern_panel.isVisible())
        rows = health.combine([],[event(-10,'8003')],NOW)
        w.update_data(rows,health.incidents(rows),'')
        self.assertTrue(w.matches_panel.isVisible())
        self.assertFalse(w.pattern_panel.isVisible())
        rows = health.combine([],[event(-10-i*86400,'8003') for i in range(3)],NOW)
        w.update_data(rows,health.incidents(rows),'')
        self.assertTrue(w.pattern_panel.isVisible())
        self.assertEqual(w.matches.count(),3)
        self.assertFalse(any(w.groups[0][0] in v.text() for v in w.matches_panel.findChildren(dashboard.QLabel)))
        w.stats.setCurrentIndex(1)
        self.assertFalse(w.ap_edit.isVisible())
        self.assertFalse(w.switches.isVisible())
        self.assertEqual(w.switch_count.text(),'暂无记录')
        rows = health.combine([sample(-15,bssid='a'),sample(-5,bssid='b')],[],NOW)
        w.update_data(rows,[],'')
        self.assertTrue(w.ap_edit.isVisible())
        self.assertTrue(w.switches.isVisible())
        self.assertEqual(w.switch_count.text(),'1 次')

    def test_compact_history_and_account(self):
        w = self.w
        self.assertEqual([b.text() for b in w.nav],['网络','账户','统计','设置'])
        rows = health.combine([sample(-44,probes=[None]*3),sample(-30),sample(0,ip='10.0.0.2')],[],NOW)
        w.update_data(rows,health.incidents(rows),'')
        w.open_history()
        self.assertEqual(w.event_title.text(),'网关波动')
        self.assertEqual(w.event_sub.text().count(dashboard.clock(NOW)),1)
        self.assertNotIn('状态变化',w.details.hint.text()+w.event_sub.text())
        self.assertNotIn(dashboard.clock(NOW),w.details.hint.text())
        normal,backup = health.combine([sample(-20),sample(-10,external='curl-28',backup='200')],[],NOW)
        self.assertEqual(' '.join(health.describe(normal)[:2]).count('外网可达'),1)
        self.assertIn('备用站可达',health.describe(backup)[1])
        w.navigate(1)
        w.account_result(dict(balance='8 元',used='12 GB',method='A',devices={},
                              bills=[('2026-10','A','2048','0','0'),('2026-12','A','1024','0','0')]),'')
        self.assertEqual(w.flow.counts,[2,None,1])
        self.assertEqual(w.bills.count(),2)
        self.assertFalse(w.device_edit.isEnabled())
        self.assertEqual(w.device_summary.text(),'在线 未确认 · 绑定 未确认')
        self.assertEqual([label.text() for label in w.bill_totals],['¥0.00','3.00 GB'])
        self.assertEqual([label.text() for label in w.device_counts],['未确认','未确认'])
        w.account_tabs.setCurrentIndex(2)
        self.app.processEvents()
        item = w.bills.item(0)
        pane = w.bills.itemWidget(item)
        self.assertTrue(w.bills.isVisible())
        self.assertNotIn('月租',item.data(Qt.AccessibleTextRole))
        self.assertEqual(item.toolTip(),'A')
        self.assertIn('12 月',item.data(Qt.AccessibleTextRole))
        self.assertGreaterEqual(pane.height(),pane.sizeHint().height())

    def test_access_point_names_resize(self):
        w = self.w
        w.navigate(2)
        w.stats.setCurrentIndex(1)
        names = ['九龙湖校区图书馆三楼东区办公楼','九龙湖校区图书馆三楼西区办公楼']
        rows = health.combine([sample(-30,bssid='a'),sample(-10,bssid='b')],[],NOW)
        with patch.object(w.prefs,'value',side_effect=names):
            w.update_data(rows,[],'')
        for width in (400,600,400):
            w.resize(width,716)
            self.app.processEvents()
            for listing in (w.ap_list,w.switches):
                item = listing.item(0)
                self.assertLessEqual(listing.visualItemRect(item).width(),listing.viewport().width())
                self.assertEqual(bool(item.toolTip()),'…' in item.text())
                self.assertIn(names[-1],item.data(Qt.AccessibleTextRole))
            self.assertIn('丢包 0.00 %',w.ap_list.item(0).text())
            self.assertIn('→',w.switches.item(0).text())
            if width==400:
                self.assertIn('东区',w.switches.item(0).text())
                self.assertIn('西区',w.switches.item(0).text())
                self.assertEqual(w.switches.item(0).toolTip(),' → '.join(names))

    def test_device_status_and_billing(self):
        w = self.w
        w.navigate(1)
        result = dict(balance='18.50 元',used='15 GB',method='A',confirmed=set(campus.LISTS),devices={},
                      bills=[('2026-12','A','1,024','0.10','0.20'),('2026-11','B','512','10','0')])
        campus.add_device(result,'在线','112233445566','PC','2026-12-26 10:30:11')
        campus.add_device(result,'绑定','112233445566','PC')
        campus.add_device(result,'绑定','112233445577','#移动终端')
        with patch.object(dashboard,'symbol',wraps=dashboard.symbol) as glyph:
            w.account_result(result,'')
        self.assertEqual([call.args[0] for call in glyph.call_args_list],['设备','手机'])
        self.assertEqual([v.text() for v in w.device_counts],['1 台','2 台'])
        self.assertEqual(w.devices.count(),2)
        self.assertIn('已绑定',w.devices.item(0).data(Qt.AccessibleTextRole))
        self.assertIn('离线',w.devices.item(1).data(Qt.AccessibleTextRole))
        self.assertEqual([v.text() for v in w.bill_totals],['¥10.30','1.50 GB'])
        self.assertEqual(w.device_summary.text(),'在线 1 台 · 绑定 2 台')
        self.assertEqual(w.bill_summary.text(),'2 笔 · 合计 ¥10.30')
        result['confirmed']={'绑定'}
        w.account_result(result,'')
        self.assertNotIn('离线',w.devices.item(1).data(Qt.AccessibleTextRole))
        self.assertEqual(w.device_counts[0].text(),'至少 1 台')
        self.assertIn('至少 1 台',w.device_summary.text())
        with patch.object(w.query,'start'):
            w.query_account()
            self.assertFalse(w.device_summary.text() or w.bill_summary.text())

    def test_account_width_and_device_tooltips(self):
        w = self.w
        w.navigate(1)
        plan = '普通学生套餐（包含每月 100 GB 免费流量）'
        result = dict(balance='8 元',used='12 GB',method=plan,confirmed=set(campus.LISTS),devices={},
                      bills=[('2026-11','A','512','10','0')])
        campus.add_device(result,'在线','112233445566','移动终端')
        name = 'Studio-Laptop-Windows-2026-001'
        campus.add_device(result,'绑定','112233445577','PC',host=name)
        w.account_result(result,'')
        self.app.processEvents()
        self.assertFalse(w.query_status.isVisible())
        self.assertTrue(w.account_stamp.text())
        self.assertEqual(w.account_stamp.text(),w.device_stamp.text())
        self.assertGreaterEqual(w.plan.width(),w.plan.fontMetrics().horizontalAdvance(plan))
        self.assertIn('月租',w.bills.item(0).data(Qt.AccessibleTextRole))
        w.account_tabs.setCurrentIndex(1)
        self.assertEqual(w.devices.item(0).data(Qt.AccessibleTextRole).count('移动终端'),1)
        item = w.devices.item(1)
        title = w.devices.itemWidget(item).findChild(dashboard.DeviceName)
        for width in (600,400,448):
            w.resize(width,716)
            self.app.processEvents()
            self.app.processEvents()
            self.assertLessEqual(w.devices.itemWidget(item).width(),w.devices.viewport().width())
            expected = title.fontMetrics().elidedText(name,Qt.ElideRight,title.width())
            self.assertEqual(title.text(),expected)
            self.assertEqual(item.toolTip(),name if expected!=name else '')
        self.assertEqual(title.text(),name)

    def test_query_progress(self):
        w = self.w
        w.navigate(1)
        self.assertTrue(w.query_status.isHidden())
        self.assertTrue(w.devices.isHidden() and w.device_edit.isHidden())
        self.assertTrue(all(b.text()=='登录并查询' for b in w.refresh_buttons))
        with patch.object(w.query,'start'):
            w.query_account()
            self.assertTrue(w.query_status.isVisible())
            self.assertFalse(w.read_account.isEnabled())
            w.query.progress.emit('等待统一认证…')
            self.assertEqual(w.query_status.text(),'等待统一认证…')
            self.assertEqual(w.devices.item(0).text(),w.bills.item(0).text())
            w.query.done.emit(None,'已取消查询')
            w.query.finished.emit()
            self.assertEqual(w.devices.item(0).text(),'已取消查询')
            self.assertTrue(all(b.isEnabled() for b in w.refresh_buttons))
            w.query_account()
            w.query.done.emit(dict(balance='8 元',used='12 GB',method='A',devices={},
                                   bills=[('2026-10','A','512','0','0')]),'')
            w.query.finished.emit()
            self.assertTrue(w.device_edit.isHidden())
            self.assertIn('未完整',w.devices.item(0).text())
            self.assertGreater(w.bills.maximumHeight(),w.devices.maximumHeight())
            self.assertTrue(w.query_status.isHidden())

    def test_network_values_fit_one_line(self):
        name = 'Tenda Wireless USB Adapter'
        servers = '192.0.2.100、192.0.2.101'
        self.w.check.title = '网络体检'
        with patch.object(dashboard.QDialog,'open'):
            self.w.tool_result([('网卡',name),('DNS 服务器',servers)])
        dialog = self.w.findChild(dashboard.QDialog)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.show()
        self.addCleanup(dialog.close)
        self.app.processEvents()
        adapter = next(v for v in dialog.findChildren(dashboard.QLabel) if v.text()==name)
        self.assertGreaterEqual(adapter.width(),adapter.fontMetrics().horizontalAdvance(name))
        self.assertFalse(adapter.wordWrap())
        dns = next(v for v in dialog.findChildren(dashboard.QLabel) if v.text()==servers)
        self.assertGreaterEqual(dns.width(),dns.fontMetrics().horizontalAdvance(servers))
        self.assertEqual(dialog.findChild(dashboard.QScrollArea).horizontalScrollBar().maximum(),0)

    def test_period_and_tooltips(self):
        w = self.w
        for index,seconds in [(0,900),(2,21600),(1,3600)]:
            w.range.setCurrentIndex(index)
            for i in range(3):
                self.assertEqual(w.values[i].toolTip(),'')
                self.assertEqual(w.sparks[i].span,seconds)
        self.assertEqual(w.more.toolTip(),'更多')
        self.assertFalse(w.auto_wifi.toolTip())
        self.assertFalse(hasattr(w,'quality'))

    def test_popup_and_segments(self):
        w = self.w
        w.range.showPopup()
        popup = w.range.findChild(dashboard.Popup)
        self.assertTrue(popup.windowFlags() & Qt.FramelessWindowHint)
        self.assertTrue(popup.windowFlags() & Qt.NoDropShadowWindowHint)
        image = popup.grab().toImage()
        for x in (0,image.width()-1):
            for y in (0,image.height()-1):
                self.assertEqual(image.pixelColor(x,y).alpha(),0)
        self.assertEqual(popup.activeAction().text(),w.range.currentText())
        QTest.keyClick(popup,Qt.Key_Down)
        QTest.keyClick(popup,Qt.Key_Return)
        self.assertEqual(w.range.currentIndex(),2)
        w.navigate(1)
        w.account_tabs.setCurrentIndex(1)
        w.account_tabs.setCurrentIndex(2)
        QTest.qWait(300)
        self.assertTrue(w.bills.parentWidget().isVisible())
        self.assertTrue(w.bills.isHidden())
        self.assertFalse(w.devices.isVisible())
        self.assertEqual(w.account_tabs.slide.currentValue(),2.)

    def test_pause_submenu(self):
        w = self.w
        with patch.object(dashboard.auth,'ENABLED') as enabled, patch.object(
                dashboard.auth,'resume_at',return_value=0), patch.object(w,'pause_auth') as pause:
            enabled.exists.return_value = True
            w.more_menu()
            menu = w.more.findChild(dashboard.Popup)
            action = next(a for a in menu.actions() if a.menu())
            self.assertEqual(action.text(),'暂停自动认证')
            menu.setActiveAction(action)
            QTest.keyClick(menu,Qt.Key_Right)
            submenu = action.menu()
            self.assertTrue(submenu.isVisible())
            self.assertEqual([a.text() for a in submenu.actions()],['15 分钟','30 分钟','1 小时'])
            QTest.keyClick(submenu,Qt.Key_Down)
            QTest.keyClick(submenu,Qt.Key_Return)
            pause.assert_called_once_with(30)
            self.assertFalse(menu.isVisible())

    def test_speed_reset(self):
        w = self.w
        w.wifi = ('WLAN',diagnose.SSID,True)
        with patch.object(diagnose,'octets',side_effect=[(100,200),(1000100,500200),(10,30)]), \
                patch.object(time,'time',side_effect=[NOW-2,NOW-1,NOW]):
            w.speed_tick()
            w.speed_tick()
            self.assertEqual(w.rates[-1]['metrics'][3:],[1,.5])
            w.speed_tick()
            self.assertEqual(w.rates[-1]['metrics'][3:],[None,None])

    @windows
    def test_monitor_start_and_windows_startup_use_same_script(self):
        with patch.object(monitor, 'running', return_value=False), patch.object(system.subprocess, 'Popen') as launch:
            dashboard.start()
            command = launch.call_args.args[0]
        self.assertEqual(Path(command[-1]), Path(__file__).resolve().parents[2] / 'src' / 'monitor.py')
        with patch.object(system.winreg, 'CreateKey') as key, patch.object(system.winreg, 'SetValueEx') as save:
            self.w.autostart(True)
            save.assert_called_once_with(key.return_value.__enter__.return_value, system.KEY, 0,
                                         system.winreg.REG_SZ, system.subprocess.list2cmdline(command))

    def test_settings_links_and_version(self):
        w = self.w
        w.navigate(3)
        w.resize(400, 540)
        self.app.processEvents()
        self.assertIn('v'+dashboard.VERSION, [v.text() for v in w.findChildren(dashboard.QLabel) if v.isVisible()])
        buttons = {b.text().split()[0]: b for b in w.findChildren(QPushButton) if b.isVisible() and b.text()}
        self.assertNotIn('使用帮助',buttons)
        self.assertEqual(w.pages.currentWidget().horizontalScrollBar().maximum(), 0)
        with patch.object(dashboard.webbrowser, 'open') as visit:
            buttons['GitHub'].click()
            buttons['快速上手'].click()
            visit.assert_called_once_with('https://github.com/klay7w/NaiBox')
        self.app.processEvents()
        self.assertEqual(w.pages.currentIndex(),0)
        self.assertTrue(w.guide.isVisible())
        self.assertEqual(w.pages.currentWidget().verticalScrollBar().value(),0)
        self.assertEqual(w.pages.currentWidget().horizontalScrollBar().maximum(), 0)

    def new_guide(self):
        for module,name in [(monitor,'LOG'),(monitor,'STATUS'),(campus,'PROFILE'),(dashboard.auth,'ENABLED')]:
            self.stack.enter_context(patch.object(module,name,self.temp/name))
        self.running.return_value = False
        self.w.refresh()
        self.w.guide.initialize()
        return self.w.guide

    def test_guide_browser_instructions(self):
        self.w.resize(400, 540)
        guide = self.new_guide()
        self.app.processEvents()
        text = ' '.join(v.text() for v in guide.findChildren(dashboard.QLabel) if v.isVisible())
        if WINDOWS:
            self.assertNotIn('Chromium', text)
            self.assertNotIn('./setup.sh', text)
            self.assertIn('使用校园网账号登录学校认证页面', text)
            return
        self.assertIn('系统默认浏览器', text)
        self.assertIn('自动认证和账户查询需要 Chrome 或 Chromium', text)
        self.assertIn('python -m playwright install --no-shell chromium', text)
        self.assertNotIn('./setup.sh', text)
        self.assertEqual(self.w.pages.currentWidget().horizontalScrollBar().maximum(), 0)
        with patch.object(quickstart,'FROZEN',True):
            packaged = quickstart.QuickStart(self.w)
            note = next(v for v in packaged.findChildren(dashboard.QLabel) if 'Chromium' in v.text())
            self.assertIn('在解压目录运行\n./setup.sh', note.text())
            self.assertNotIn('python -m', note.text())
            self.assertTrue(note.textInteractionFlags() & Qt.TextSelectableByMouse)

    def test_guide_progress_and_reopen(self):
        w = self.w
        g = self.new_guide()
        self.assertTrue(g.isVisible())
        w.wlan_result(('WLAN','',None),'')
        self.assertEqual(g.progress.text(),'已完成 0/4')
        with patch.object(system, "open_wifi") as settings:
            g.connect_btn.click()
            settings.assert_called_once_with()
        with patch.object(diagnose,'network',return_value=dict(wifi=diagnose.SSID,adapter='WLAN',ip='10.0.0.1')), \
                patch.object(diagnose,'account',return_value='在线') as check:
            w.wlan_result(('WLAN',diagnose.SSID,False),'')
            self.assertEqual(g.progress.text(),'已完成 1/4')
            self.assertTrue(g.probe.wait(2000))
            self.app.processEvents()
            check.assert_called_once_with('10.0.0.1')
        self.assertEqual(g.progress.text(),'已完成 2/4')
        with patch.object(dashboard,'start') as start:
            g.watch.click()
            start.assert_called_once()
        self.running.return_value = True
        w.refresh()
        self.assertEqual(g.progress.text(),'已完成 3/4')
        g.reconnect.click()
        self.assertEqual(w.wlan.action,'auto')
        self.assertFalse(g.reconnect.isEnabled())
        w.wlan_result(('WLAN',diagnose.SSID,True),'')
        self.assertTrue(g.reconnect.isHidden())
        self.assertEqual(g.progress.text(),'已完成 3/4')
        g.login.click()
        self.assertTrue(w.form.isVisible())
        w.user.setText('sample')
        w.password.setText('example')
        with patch.object(dashboard.auth,'save',side_effect=lambda *_:dashboard.auth.ENABLED.touch()):
            w.save()
        self.assertEqual(w.pages.currentIndex(),0)
        self.assertEqual(g.progress.text(),'已完成 4/4')
        self.assertTrue(g.success.isVisible())
        self.assertTrue(g.finish.isActive())
        self.assertEqual(g.finish.interval(),3000)
        g.finish.timeout.emit()
        self.assertTrue(g.isHidden())
        g.initialize()
        self.assertTrue(g.isHidden())
        with patch.object(quickstart.AccountProbe,'start'):
            w.update_data(health.combine([sample(-5)],[],NOW),[],'')
            g.reopen()
            self.assertEqual(g.progress.text(),'已完成 3/4')
            w.update_data(health.combine([sample(0,ts=time.time())],[],time.time()),[],'')
        self.assertEqual(g.progress.text(),'已完成 4/4')
        self.assertFalse(g.finish.isActive())
        w.wlan_result(('WLAN','',True),'')
        self.assertEqual(g.progress.text(),'已完成 2/4')

    def test_guide_resume_dismiss_and_upgrade(self):
        w = self.w
        g = self.new_guide()
        monitor.LOG.touch()
        g.hide()
        g.initialize()
        self.assertTrue(g.isVisible())
        next(b for b in g.findChildren(QPushButton) if b.text()=='×').click()
        g.initialize()
        self.assertTrue(g.isHidden())
        w.prefs.clear()
        g.initialize()
        self.assertTrue(g.isHidden())
        g.reopen()
        self.assertTrue(g.isVisible())

    def test_guide_probe_ignores_changed_wifi(self):
        w = self.w
        g = self.new_guide()
        with patch.object(quickstart.AccountProbe,'start'), patch.object(diagnose,'account') as check:
            w.wlan_result(('WLAN',diagnose.SSID,True),'')
            for adapter,ip in [('USB','10.0.0.1'),('WLAN','')]:
                with patch.object(diagnose,'network',return_value=dict(wifi=diagnose.SSID,adapter=adapter,ip=ip)):
                    g.probe.run()
            check.assert_not_called()
            w.wlan_result(None,'无线状态未知')
            g.probe.result = '在线'
            g.checked()
            self.assertEqual(g.progress.text(),'已完成 0/4')
            with patch.object(dashboard.webbrowser,'open') as visit:
                g.portal.click()
                visit.assert_called_once_with(diagnose.PORTAL)

    @windows
    def test_window_identity(self):
        self.assertEqual(self.w.windowTitle(),'NaiBox-东南大学校园网工具箱')
        self.assertTrue(self.w.windowIcon().availableSizes())
        system.taskbar_icon(self.w)
        props = system.propsys
        keys = system.pscon
        store = props.SHGetPropertyStoreForWindow(int(self.w.winId()),props.IID_IPropertyStore)
        self.assertEqual(store.GetValue(keys.PKEY_AppUserModel_ID).GetValue(),system.APP_ID)
        self.assertEqual(store.GetValue(keys.PKEY_AppUserModel_RelaunchDisplayNameResource).GetValue(),self.w.windowTitle())
        self.assertEqual(store.GetValue(keys.PKEY_AppUserModel_RelaunchIconResource).GetValue(),str(tray.ICON)+',0')
        self.assertIn('control.pyw',store.GetValue(keys.PKEY_AppUserModel_RelaunchCommand).GetValue())

    def test_disconnected_or_stale(self):
        w = self.w
        rows = health.combine([sample(-55)],[],NOW)
        w.update_data(rows,[],'')
        self.assertEqual(w.stamp.text(),'采样超时')
        self.assertEqual(w.numbers[0].text(),'—')
        w.wlan_result(('WLAN','',True),'')
        w.update_data(health.combine([sample(0)],[],NOW),[],'')
        self.assertEqual(w.connection.text(),'未连接')
        self.assertEqual(w.numbers[0].text(),'—')

    def test_credentials_and_pause(self):
        w = self.w
        w.navigate(3)
        w.edit_login.click()
        w.user.setText('sample')
        w.password.setText('example')
        with patch.object(dashboard.auth,'save') as save, patch.object(dashboard.QMessageBox,'information') as popup:
            w.save()
            save.assert_called_once_with('sample','example')
            popup.assert_not_called()
        self.assertTrue(w.form.isHidden())
        self.assertEqual(w.edit_login.text(),'管理')
        self.assertEqual(w.password.text(),'')
        w.edit_login.click()
        w.user.setText('sample')
        w.password.setText('example')
        with patch.object(dashboard.auth,'save',side_effect=OSError), patch.object(dashboard.QMessageBox,'warning') as warning:
            w.save()
            warning.assert_called_once()
        self.assertTrue(w.form.isVisible())
        self.assertEqual(w.password.text(),'')
        with patch.object(dashboard.auth,'forget') as forget, patch.object(
                dashboard.QMessageBox,'question',return_value=dashboard.QMessageBox.No):
            w.forget()
            forget.assert_not_called()
        w.running = False
        w.show_status()
        self.assertEqual(w.stamp.text(),'监测已停止')

    def test_switch_auth_without_erasing_credentials(self):
        w = self.w
        with tempfile.TemporaryDirectory() as directory, patch.object(
                dashboard.auth,'ENABLED',Path(directory)/'auto.enabled'), patch.object(dashboard.auth,'forget') as forget:
            w.refresh()
            w.auto_auth.click()
            self.assertEqual(w.pages.currentIndex(),3)
            self.assertFalse(w.auto_auth.isChecked())
            dashboard.auth.ENABLED.touch()
            w.refresh()
            w.auto_auth.click()
            self.assertFalse(dashboard.auth.ENABLED.exists())
            w.auto_auth.click()
            self.assertTrue(dashboard.auth.ENABLED.exists())
            forget.assert_not_called()

    def test_disabled_link_button_uses_muted_style(self):
        self.assertIn('QPushButton#link:disabled', dashboard.STYLE)
