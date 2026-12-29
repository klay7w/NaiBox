from contextlib import ExitStack
import os
import runpy
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

from playwright.sync_api import Route

from backend import probes, tray, wireless
from common import auth, campus, diagnose as net, monitor
import runtime

windows = unittest.skipUnless(runtime.WINDOWS, 'Windows API')


class LaunchTests(unittest.TestCase):
    @windows
    def test_source_layout_preserves_local_state(self):
        root = Path(__file__).resolve().parents[2]
        self.assertEqual(runtime.DATA, root)
        self.assertEqual(monitor.LOG, root / 'diagnosis.jsonl')
        self.assertEqual(auth.ENABLED, root / 'auto.enabled')
        self.assertEqual(tray.ICON, root / 'assets' / 'NaiBox.ico')
        self.assertTrue(tray.ICON.is_file())
        for command, script in [(runtime.PANEL, 'control.pyw'), (runtime.MONITOR, 'monitor.py')]:
            self.assertEqual(Path(command[-1]), (root / 'desktop' if script == 'control.pyw' else root) / 'src' / script)
            self.assertTrue(Path(command[-1]).is_file())
        with patch.object(sys, 'argv', ['monitor.py']), patch.object(monitor, 'main') as main:
            runpy.run_path(runtime.MONITOR[-1], run_name='__main__')
            main.assert_called_once_with()
        with patch.object(sys, 'argv', ['control.pyw', '--monitor']), patch.object(monitor, 'main') as main:
            runpy.run_path(str(root / 'src' / 'control.pyw'), run_name='__main__')
            main.assert_called_once_with()

    @windows
    def test_packaged_launch_uses_exe_and_local_data(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, LOCALAPPDATA=folder), \
                patch.object(sys, 'frozen', True, create=True), patch.object(sys, 'executable', 'D:/应用 程序/NaiBox.exe'):
            settings = runpy.run_module('runtime')
            self.assertEqual(settings['PANEL'], [sys.executable])
            self.assertEqual(settings['MONITOR'], [sys.executable, '--monitor'])
            self.assertEqual(settings['DATA'], Path(folder) / 'SEU-WLAN')
            self.assertEqual(settings['ICON'], settings['ROOT'] / 'NaiBox.ico')
            self.assertTrue(settings['DATA'].is_dir())
            self.assertEqual(settings['CHANNEL'], 'msedge')
            self.assertEqual(settings['PROFILE'], settings['DATA'] / 'SelfServiceEdge')

    def test_monitor_entry_does_not_open_panel(self):
        with patch.object(sys, 'argv', ['NaiBox.exe', '--monitor']), patch.object(monitor,'main') as main:
            runpy.run_path(runtime.PANEL[-1], run_name='__main__')
            main.assert_called_once_with()


@windows
class WirelessTests(unittest.TestCase):
    def test_builtin_wifi_with_localized_output(self):
        for encoding, model in [('utf-8', 'Intel(R) Wi-Fi 6E AX211 160MHz'),
                                ('utf-16', 'MediaTek Wi-Fi 7 MT7925 Wireless LAN Card')]:
            raw = f'名稱：校園 Wi-Fi\n 描述：{model}\n SSID：SEU-WLAN\n 設定檔：宿舍\n AP BSSID：aa:bb:cc:dd:ee:ff'
            profile = '名稱：宿舍\n SSID 名稱：「SEU-WLAN」\n 連線模式：自動連線'
            addresses = 'IP 位址：10.0.0.1\n 預設閘道：10.0.0.254'
            interface, saved, cfg = [SimpleNamespace(returncode=0, stdout=s.encode(encoding))
                                     for s in (raw, profile, addresses)]
            with self.subTest(encoding=encoding), patch.object(wireless,'run',side_effect=[interface,saved]) as run:
                self.assertEqual(wireless.status(),wireless.Wifi('校園 Wi-Fi',net.SSID,True,'宿舍'))
                self.assertEqual(run.call_args.args[-2:],('name=宿舍','interface=校園 Wi-Fi'))
            with self.subTest(model=model), patch.object(probes,'run',side_effect=[interface,cfg]) as run:
                data = net.network(details=True)
                self.assertEqual((data['model'],data['ip'],data['gateway']),(model,'10.0.0.1','10.0.0.254'))
                self.assertEqual(run.call_args.args[-1],'name=校園 Wi-Fi')

    def test_prefer_idle_adapter_without_switching_hotspot(self):
        raw = ('Name : Wi-Fi\n Description : Intel(R) Wi-Fi 6 AX201\n SSID : Phone\n'
               'Name : WLAN 3\n Description : Tenda Wireless USB Adapter\n State : disconnected')
        profile = 'Name : campus\n SSID name : SEU-WLAN\n Connection mode : Connect manually'
        with patch.object(wireless,'wlan',side_effect=[raw,profile,profile]) as wlan:
            self.assertEqual(wireless.status(),wireless.Wifi('WLAN 3','',False,'campus'))
            self.assertEqual(wlan.call_args.args[-1],'interface=WLAN 3')

    def test_radio_off_does_not_hide_another_adapter(self):
        raw = 'Name : WLAN\n Radio status : Hardware On\n Software Off\nName : Wi-Fi\n State : disconnected'
        profile = 'Name : campus\n SSID name : SEU-WLAN\n Connection mode : Connect manually'
        with patch.object(wireless,'wlan',side_effect=[raw,profile]) as wlan:
            self.assertEqual(wireless.status().adapter,'Wi-Fi')
            self.assertEqual(wlan.call_args.args[-1],'interface=Wi-Fi')
        for off in (raw.split('Name : Wi-Fi')[0], '名称：WLAN\n 无线电状态：硬件关闭'):
            with patch.object(wireless,'wlan',return_value=off) as wlan:
                state = wireless.status()
                self.assertIsNone(state.auto)
                self.assertIn('开启',state.error)
                self.assertEqual(wlan.call_count,1)

    def test_unreadable_connection_never_switches_network(self):
        with patch.object(wireless,'wlan',return_value='Name : Wi-Fi\n State : connected') as wlan:
            with self.assertRaisesRegex(RuntimeError,'权限'):
                wireless.status()
            self.assertEqual(wlan.call_count,1)
        raw = 'Name : WLAN\n State : connected\nName : Wi-Fi\n State : disconnected'
        saved = 'Name : campus\n SSID name : SEU-WLAN\n Connection mode : Connect manually'
        with patch.object(wireless,'wlan',side_effect=[raw,saved]) as wlan:
            self.assertEqual(wireless.status(),wireless.Wifi('Wi-Fi','',False,'campus'))
            self.assertEqual(wlan.call_args.args[-1],'interface=Wi-Fi')
        for message,reason in [(b'Location access is required.', '权限'),
                               (b'The Wireless AutoConfig Service (wlansvc) is not running.', 'WlanSvc')]:
            reply = SimpleNamespace(returncode=1,stdout=b'',stderr=message)
            with patch.object(wireless,'run',return_value=reply), self.assertRaisesRegex(RuntimeError,reason):
                wireless.status()

    def test_interface_query_timeout(self):
        timeout = SimpleNamespace(returncode=28,stdout=b'')
        with patch.object(wireless,'run',return_value=timeout), self.assertRaisesRegex(RuntimeError,'超时'):
            wireless.status()

    def test_unknown_interface_is_not_a_disconnect(self):
        for code,raw in [(28,b''),(5,b'Access is denied.'),(0,b'GUID : test\nSSID : SEU-WLAN'),
                         (0,b'Name : Wi-Fi\n State : connected'),(0,b'There is no wireless interface')]:
            reply = SimpleNamespace(returncode=code,stdout=raw)
            with self.subTest(raw=raw), patch.object(probes,'run',return_value=reply):
                self.assertEqual(net.sample()['state'],'无线状态未知')
                self.assertEqual(net.checkup('网络体检')[0][1],'无线状态未知')
        with patch.object(probes,'run',return_value=SimpleNamespace(returncode=0,stdout=b'Name : Wi-Fi\n State : disconnected')):
            self.assertEqual(net.sample()['state'],'未连接 SEU-WLAN')

    def test_unrecognized_ipv4_output_is_not_a_stalled_link(self):
        interface = SimpleNamespace(returncode=0,stdout=b'Name : Wi-Fi\n SSID : SEU-WLAN')
        cfg = SimpleNamespace(returncode=0,stdout=b'Unexpected output')
        with patch.object(probes,'run',side_effect=[interface,cfg]), self.assertRaises(RuntimeError):
            net.sample()
        cfg.stdout = b'DHCP enabled : Yes'
        with patch.object(probes,'run',side_effect=[interface,cfg]):
            self.assertTrue(monitor.stalled(net.sample()))

    def test_active_profile_name_and_ssid_are_both_checked(self):
        raw = '名称 : WLAN 3\n SSID : SEU-WLAN\n 配置文件 : SEU-WLAN 2'
        profile = '名称 : SEU-WLAN 2\n 连接模式 : 手动连接\n SSID 名称 :“SEU-WLAN”'
        with patch.object(wireless,'wlan',side_effect=[raw,profile,raw,profile,'',raw,profile.replace('手动','自动')]) as wlan:
            state = wireless.status()
            self.assertFalse(state[2])
            self.assertTrue(wireless.change('auto',state)[2])
            self.assertIn(call('set','profileparameter','name=SEU-WLAN 2','interface=WLAN 3','connectionmode=auto'),
                          wlan.call_args_list)
        for changed in [profile.replace('“SEU-WLAN”','“Other”'),profile.replace(' 2',' 3')]:
            with patch.object(wireless,'wlan',side_effect=[raw,changed]) as wlan, self.assertRaises(RuntimeError):
                wireless.change('auto',state)
            self.assertEqual(wlan.call_count,2)

    def test_find_saved_profile_on_second_adapter(self):
        raw = 'Name : Wi-Fi\n SSID : Other\nName : WLAN 3\n State : disconnected'
        other = 'Name : SEU-WLAN\n Connection mode : Connect automatically\n SSID name : "Other"\n'
        campus = 'Name : campus\n Connection mode : Connect manually\n SSID name : "SEU-WLAN"'
        connected = raw + '\n SSID : SEU-WLAN\n Profile : campus'
        with patch.object(wireless,'wlan',side_effect=[raw,other,other+campus]) as wlan:
            state = wireless.status()
            self.assertEqual(state[:3],('WLAN 3','',False))
            self.assertEqual(wlan.call_args.args[-1],'interface=WLAN 3')
        with patch.object(wireless,'wlan',side_effect=[raw,campus,'',connected,campus]) as wlan, \
                patch.object(wireless.time,'sleep'):
            self.assertEqual(wireless.change('connect',state)[1],net.SSID)
            self.assertIn(call('connect','name=campus','ssid=SEU-WLAN','interface=WLAN 3'),wlan.call_args_list)

    def test_ambiguous_or_unverified_profile_is_never_modified(self):
        profile = 'Name : campus\n SSID name : "SEU-WLAN"\n Connection mode : Connect automatically\n'
        for text in [profile+profile.replace('campus','campus 2'),profile.replace('campus','campus*'),
                     profile.replace('"SEU-WLAN"','"Other"').replace('campus','SEU-WLAN')]:
            with self.subTest(profile=text), patch.object(wireless,'wlan',side_effect=['Name : WLAN',text]*2) as wlan:
                state = wireless.status()
                self.assertIsNone(state.auto)
                self.assertTrue(state.error)
                with self.assertRaises(RuntimeError):
                    wireless.change('manual',state)
                self.assertTrue(all(c.args[0]=='show' for c in wlan.call_args_list))

    def test_access_denied_is_not_a_missing_profile(self):
        interface = SimpleNamespace(returncode=0,stdout=b'Name : WLAN\n SSID : SEU-WLAN\n Profile : campus')
        denied = SimpleNamespace(returncode=1,stdout=b'Error 5: Access is denied.')
        with patch.object(wireless,'run',side_effect=[interface,denied]):
            state = wireless.status()
            self.assertIsNone(state.auto)
            self.assertEqual(state.ssid,net.SSID)
            self.assertIn('权限',state.error)
        with patch.object(wireless,'run',return_value=denied), self.assertRaisesRegex(RuntimeError,'权限'):
            wireless.status()

    def test_netsh_missing_and_unreadable_profiles(self):
        interface = SimpleNamespace(returncode=0,stdout=b'Name : WLAN')
        for code,text,reason in [(1,b'Profile "*" does not exist on interface "WLAN".', '未保存'),
                                 (0,b'There is no profile on the system.', '未保存'),
                                 (0,b'Location permission is required.', '权限'),
                                 (0,b'Unexpected response', '核实')]:
            reply = SimpleNamespace(returncode=code,stdout=text)
            with self.subTest(text=text), patch.object(wireless,'run',side_effect=[interface,reply]):
                state = wireless.status()
                self.assertIsNone(state.auto)
                self.assertIn(reason,state.error)

    def test_recovery_stays_on_original_profile_after_disconnect(self):
        raw = 'Name : Wi-Fi\nName : WLAN 3\n'
        connected = raw + 'SSID : SEU-WLAN\n Profile : campus'
        profile = 'Name : campus\n SSID name : "SEU-WLAN"\n Connection mode : Connect automatically'
        recovery = monitor.LinkRecovery()
        responses = [connected,profile,connected,profile,'',raw,profile,raw,profile,'',connected,profile]
        with patch.object(wireless,'wlan',side_effect=responses) as wlan, patch.object(wireless.time,'sleep'):
            for t in (0,30,60):
                recovery.check({'wifi':net.SSID,'adapter':'WLAN 3','ip':''},t)
            self.assertEqual([c for c in wlan.call_args_list if c.args[0]!='show'],[
                call('disconnect','interface=WLAN 3'),call('connect','name=campus','ssid=SEU-WLAN','interface=WLAN 3')])
            self.assertTrue(all(c.args[2:]==('name=campus','interface=WLAN 3') for c in wlan.call_args_list
                                if c.args[:2]==('show','profiles')))
            self.assertIsNone(recovery.pending)

    def test_panel_and_monitor_choose_same_adapter(self):
        raw = 'Name : Wi-Fi\n SSID : Other\nName : WLAN 3\n SSID : SEU-WLAN\n Signal : 80%'
        config = SimpleNamespace(returncode=0, stdout=b'IP Address : 10.0.0.1')
        with patch.object(probes, 'run', side_effect=[SimpleNamespace(returncode=0, stdout=raw.encode()), config]):
            data = net.network()
        profile = 'Name : SEU-WLAN\n SSID name : "SEU-WLAN"\n Connection mode : Connect automatically'
        with patch.object(wireless, 'wlan', side_effect=[raw, profile]):
            self.assertEqual(wireless.status(), wireless.Wifi(data['adapter'], data['wifi'], True, net.SSID))
        self.assertEqual((data['adapter'], data['signal']), ('WLAN 3', '80%'))
        with patch.object(probes, 'run', return_value=SimpleNamespace(returncode=0, stdout=raw.split('Name : WLAN')[0].encode())):
            self.assertEqual(net.network(), {'wifi': '其他网络'})

    def test_failed_config_read_is_not_missing_ip(self):
        interface = SimpleNamespace(returncode=0,stdout=b'Name : WLAN 3\n SSID : SEU-WLAN')
        with patch.object(probes, 'run', side_effect=[interface, SimpleNamespace(returncode=28)]):
            with self.assertRaises(RuntimeError):
                net.sample()

    def test_read_mode(self):
        profile = '名称 : SEU-WLAN\n SSID 名称 :“SEU-WLAN”\n'
        for text,expected in [('连接模式 : 自动连接',True),('Connection mode : Connect manually',False),('',None)]:
            with patch.object(wireless,'wlan',side_effect=['名称 : WLAN 3\n SSID : SEU-WLAN',profile+text]):
                self.assertEqual(wireless.status()[:3],('WLAN 3',net.SSID,expected))

    def test_do_not_disconnect_another_network(self):
        state = wireless.Wifi('Wi-Fi',net.SSID,True,net.SSID)
        with patch.object(wireless,'status',return_value=state._replace(ssid='Other')), patch.object(wireless,'wlan') as wlan:
            with self.assertRaises(RuntimeError):
                wireless.change('disconnect',state)
            wlan.assert_not_called()

    def test_profile_and_adapter_scoping(self):
        for action,before,after,command in [
            ('manual',(net.SSID,True),(net.SSID,False),('set','profileparameter','name=SEU-WLAN','interface=WLAN 3','connectionmode=manual')),
            ('disconnect',(net.SSID,True),('',True),('disconnect','interface=WLAN 3')),
            ('connect',('',True),(net.SSID,True),('connect','name=SEU-WLAN','ssid=SEU-WLAN','interface=WLAN 3'))]:
            states = [wireless.Wifi('WLAN 3',*before,net.SSID),wireless.Wifi('WLAN 3',*after,net.SSID)]
            with patch.object(wireless,'status',side_effect=states), patch.object(wireless,'wlan') as wlan, patch.object(wireless.time,'sleep'):
                self.assertEqual(wireless.change(action,states[0]),states[1])
                wlan.assert_called_once_with(*command)

    def test_utf8_and_oem_netsh_output_are_both_decoded(self):
        interface = (
            '系统上有 1 个接口:\r\n\r\n'
            '    名称 : WLAN 3\r\n'
            '    说明 : Wi-Fi Adapter\r\n'
            '    SSID : SEU-WLAN\r\n'
            '    AP BSSID : 00:11:22:33:44:55\r\n'
            '    波段 : 5 GHz\r\n'
            '    通道 : 44\r\n'
            '    信号 : 91%\r\n'
            '    配置文件 : SEU-WLAN\r\n'
        )
        profile = '    名称 : SEU-WLAN\r\n        连接模式 : 手动连接\r\n    SSID 名称 :“SEU-WLAN”\r\n'
        ipv4 = '    DHCP 已启用: 是\r\n    IP 地址: 10.0.0.2\r\n    默认网关: 10.0.0.1\r\n'
        encodings = ['utf-8', 'utf-8-sig']
        try:
            interface.encode('oem')
            encodings.append('oem')
        except UnicodeEncodeError:
            pass
        for encoding in encodings:
            with self.subTest(encoding=encoding):
                iface_reply = SimpleNamespace(returncode=0, stdout=interface.encode(encoding))
                ipv4_reply = SimpleNamespace(returncode=0, stdout=ipv4.encode(encoding))
                prof_reply = SimpleNamespace(returncode=0, stdout=profile.encode(encoding))
                with patch.object(probes, 'run', side_effect=[iface_reply, ipv4_reply]):
                    data = net.network(details=True)
                self.assertEqual(
                    (data['adapter'], data['wifi'], data['band'], data['channel'], data['ip'], data['gateway']),
                    ('WLAN 3', net.SSID, '5 GHz', '44', '10.0.0.2', '10.0.0.1'),
                )
                with patch.object(wireless, 'run', side_effect=[iface_reply, prof_reply]):
                    self.assertEqual(wireless.status(), wireless.Wifi('WLAN 3', net.SSID, False, net.SSID))
        # Non-UTF-8 bytes fall back to OEM decoding on every Windows locale.
        non_utf8 = b'Name : WLAN 3\r\nSSID : SEU-WLAN\r\nDescription : Card \x80\r\nBand : 5 GHz\r\n'
        self.assertIn('Name : WLAN 3', probes.decode(non_utf8))

    def test_utf8_netsh_error_messages_are_recognized(self):
        interface = SimpleNamespace(returncode=0, stdout='名称 : WLAN 3'.encode('utf-8'))
        for code, text, reason in [
            (1, '接口 "WLAN 3" 上不存在配置文件 "*"。'.encode('utf-8'), '未保存'),
            (1, '位置权限被拒绝。'.encode('utf-8'), '权限'),
        ]:
            reply = SimpleNamespace(returncode=code, stdout=text)
            with self.subTest(reason=reason), patch.object(wireless, 'run', side_effect=[interface, reply]):
                state = wireless.status()
                self.assertIsNone(state.auto)
                self.assertIn(reason, state.error)


class RecoveryTests(unittest.TestCase):
    def test_recover_stalled_link(self):
        recovery = monitor.LinkRecovery()
        failed = dict(wifi=net.SSID, adapter='WLAN 3', ip='10.0.0.1', ping='无响应',
                      account='未知/curl-28', external='curl-28', campus='curl-6', backup='curl-6')
        missing = dict(wifi=net.SSID, adapter='WLAN 3', ip='')
        connected = wireless.Wifi('WLAN 3', net.SSID, True, 'SEU-WLAN 2')
        disconnected = connected._replace(ssid='')
        with patch.object(wireless, 'status', return_value=connected) as status, \
                patch.object(wireless, 'change', side_effect=[disconnected, connected]) as change:
            for t in (0, 20, 40, 59):
                recovery.check(failed, t)
            change.assert_not_called()
            recovery.check(failed, 60)
            self.assertEqual(change.call_args_list, [call('disconnect', connected), call('connect', disconnected)])
            change.reset_mock()
            for t in range(70, 360, 10):
                recovery.check(missing, t)
            change.assert_not_called()
            status.return_value = connected._replace(auto=False)
            recovery.check(missing, 360)
            change.assert_not_called()
            status.return_value = connected
            change.side_effect = [disconnected, connected]
            for t in range(370, 431, 10):
                recovery.check(missing, t)
            self.assertEqual(change.call_count, 2)

    def test_do_not_interrupt_working_or_changed_link(self):
        failed = dict(wifi=net.SSID, adapter='WLAN 3', ip='169.254.1.2', ping='无网关',
                      account='未知/curl-6', external='curl-6', campus='curl-6', backup='curl-6')
        with patch.object(wireless, 'status', return_value=wireless.Wifi('WLAN 3', net.SSID, True, net.SSID)), \
                patch.object(wireless, 'change') as change:
            for good in [dict(external='正常'), dict(backup='200'), dict(campus='200'), dict(ping='1ms'),
                         dict(account='离线'), dict(account='在线'), dict(external='疑似门户/302'),
                         dict(wifi='其他网络'), dict(adapter='WLAN 2')]:
                recovery = monitor.LinkRecovery()
                for t in (0, 20, 40, 60, 80, 150):
                    recovery.check(dict(failed, **good) if t == 60 else failed, t)
            change.assert_not_called()

    def test_retry_only_our_failed_connection(self):
        recovery = monitor.LinkRecovery()
        missing = dict(wifi=net.SSID, adapter='WLAN 3', ip='')
        offline = dict(wifi='未连接或无法读取')
        connected = wireless.Wifi('WLAN 3', net.SSID, True, 'SEU-WLAN 2')
        disconnected = connected._replace(ssid='')
        with patch.object(wireless, 'status', side_effect=[connected, disconnected]), \
                patch.object(wireless, 'change', side_effect=[disconnected, RuntimeError(), connected]) as change:
            for t in (0, 30, 60):
                recovery.check(missing, t)
            recovery.check(offline, 359)
            self.assertEqual(change.call_count, 2)
            recovery.check(offline, 360)
            recovery.check(offline, 700)
            self.assertEqual(change.call_args_list, [call('disconnect', connected),
                             call('connect', disconnected), call('connect', disconnected)])


class TrayTests(unittest.TestCase):
    @windows
    def test_reopen_panel_from_tray(self):
        with patch.object(tray.gui, 'FindWindow', return_value=0), patch.object(tray.subprocess, 'Popen') as launch:
            tray.open_panel()
            launch.assert_called_once_with(runtime.PANEL)

    def test_status_and_stale_data(self):
        now = datetime.now()
        data = dict(state='正常', signal='97%', ping='12ms', account='在线',
                    external='正常', time=now.isoformat())
        self.assertIn('正在检测', tray.describe(None, now))
        self.assertEqual(tray.describe(data, now),'SEU-WLAN · 正常')
        self.assertIn('信号 97 %    网关 12 ms', tray.describe(data, now, details=True))
        self.assertIn('认证 在线', tray.describe(data, now, details=True))
        self.assertIn('采样超时', tray.describe(data, now + timedelta(seconds=46)))
        self.assertIn('未连接', tray.describe(dict(state='未连接', time=now.isoformat()), now))

    @windows
    def test_reuse_minimized_panel(self):
        with patch.object(tray.gui, 'FindWindow', return_value=42), patch.object(
                tray.gui, 'IsIconic', return_value=True), patch.object(
                tray.gui, 'ShowWindow') as show, patch.object(tray, 'foreground') as focus:
            tray.open_panel()
            show.assert_called_once_with(42, tray.c.SW_RESTORE)
            focus.assert_called_once_with(42)


class Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        stack = ExitStack()
        self.addCleanup(stack.close)
        for module, name in [(auth, 'ENABLED'), (auth, 'PAUSED'), (monitor, 'LAST')]:
            stack.enter_context(patch.object(module, name, Path(temp.name) / name))
        stack.enter_context(patch.object(auth, 'TARGET', 'SEU-Test-' + uuid.uuid4().hex))
        auth.ENABLED.touch()
        self.data = dict(ip='10.0.0.1', wifi=net.SSID, account='离线', ping='2ms',
                         external='疑似门户/302', campus='200', backup='curl-28')
        self.data['state'] = net.classify(self.data)

    def test_api(self):
        for body, expected in [(b' seucheck({"result":1}) ', '在线'),
                               (b'seucheck({"result":"0"});', '离线'),
                               (b'<html>login</html>', '未知'), (b'{}', '未知')]:
            with patch.object(net, 'fetch', return_value=('200', body)):
                self.assertTrue(net.account('test').startswith(expected))

    def test_no_false_login(self):
        self.assertFalse(monitor.eligible(dict(self.data,adapter='WLAN'),dict(self.data,adapter='Wi-Fi')))
        for change in [dict(external='正常'), dict(backup='200'), dict(account='在线'),
                       dict(account='未知', ping='无响应', campus='curl-28'),
                       dict(wifi='手机热点'), dict(ip='10.0.0.2')]:
            now = dict(self.data, **change)
            now['state'] = net.classify(now)
            self.assertFalse(monitor.eligible(self.data, now))
        self.assertFalse(monitor.eligible({}, self.data))
        self.assertTrue(monitor.eligible(self.data, self.data))
        auth.ENABLED.unlink()
        self.assertFalse(monitor.eligible(self.data, self.data))

    def test_failure_latches_and_masks(self):
        with patch.object(auth, 'login', side_effect=Exception('private-password')), \
                patch.object(net, 'sample', return_value=self.data), self.assertLogs('seu') as logs:
            monitor.attempt(self.data)
        self.assertNotIn('private-password', str(logs.output))
        self.assertTrue(auth.PAUSED.exists())
        monitor.LAST.unlink()
        self.assertFalse(monitor.eligible(self.data, self.data))

    def test_recovery_cooldown(self):
        with patch.object(auth, 'login', return_value='校方已确认在线'), \
                patch.object(net, 'sample', return_value={'account':'在线'}):
            monitor.attempt(self.data)
        self.assertFalse(auth.PAUSED.exists())
        self.assertFalse(monitor.eligible(self.data, self.data))

    def test_timed_pause(self):
        with patch.object(auth.time,'time',return_value=1900):
            auth.pause(60)
            auth.pause(30)
            self.assertEqual(auth.resume_at(),5500)
            self.assertFalse(monitor.eligible(self.data,self.data))
        with patch.object(auth.time,'time',return_value=5501):
            self.assertTrue(monitor.eligible(self.data,self.data))
        auth.set_enabled(False)
        auth.set_enabled(True)
        self.assertEqual(auth.ENABLED.read_text(),'')

    def test_destination(self):
        for url in ['http://w.seu.edu.cn/', 'https://w.seu.edu.cn.example.org/',
                    'https://w.seu.edu.cn:801/', 'https://w.seu.edu.cn/logout']:
            self.assertFalse(auth.allowed(url))
        self.assertTrue(auth.allowed('https://w.seu.edu.cn:804/eportal/portal/login'))

    def test_credential_roundtrip(self):
        self.addCleanup(auth.forget)
        auth.save('sample', '临时test')
        auth.set_enabled(False)
        self.assertFalse(auth.ENABLED.exists())
        self.assertFalse(monitor.eligible(self.data,self.data))
        auth.set_enabled(True)
        self.assertTrue(auth.ENABLED.exists())
        self.assertEqual(auth.credentials.read(auth.TARGET), ('sample', '临时test'))

    def test_self_service_remembers_device(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(campus,'PROFILE',Path(folder)/'test-profile'), \
                auth.sync_playwright() as pw:
            for visit in range(2):
                with campus.open_profile(pw,headless=True) as context:
                    page = context.pages[0]
                    page.route('**/*',lambda route:route.fulfill(body='<html></html>',content_type='text/html'))
                    page.goto(campus.SERVICE)
                    if not visit:
                        page.evaluate('''() => {
                            localStorage.device = 'test-only';
                            document.cookie = 'remember=test; Max-Age=600; Secure';
                        }''')
                    else:
                        self.assertEqual(page.evaluate('localStorage.device'),'test-only')
                        self.assertIn('remember=test',page.evaluate('document.cookie'))

    def test_login_waits_through_slow_redirect(self):
        query = campus.Query()
        notices = []
        query.progress.connect(notices.append)
        page = unittest.mock.Mock(url=campus.SERVICE)
        page.is_closed.return_value = False
        page.evaluate.side_effect = [{'fields':{},'tables':[],'links':[]},
                                     {'fields':{'账户余额':'10 元','已用流量':'1 GB'},'tables':[],'links':[]}]
        def advance(ms):
            page.url = campus.DASHBOARD
        page.wait_for_timeout.side_effect = advance
        page.goto.side_effect = [campus.TimeoutError('slow redirect'), campus.Error('bill timeout')]
        with patch.object(campus,'read_devices'):
            self.assertEqual(query.query_page(page)['used'],'1 GB')
        self.assertEqual(page.goto.call_args_list[0].kwargs['wait_until'],'commit')
        self.assertEqual(page.evaluate.call_count,2)
        self.assertIn('正在读取账户…',notices)
        page.close.assert_not_called()

    def test_login_recovers_after_refresh(self):
        query = campus.Query()
        page = unittest.mock.Mock(url='chrome-error://chromewebdata/')
        page.goto.side_effect = campus.Error('net::ERR_CONNECTION_CLOSED')
        page.is_closed.return_value = False
        def refresh(ms):
            page.url = campus.DASHBOARD+'?from=login'
        page.wait_for_timeout.side_effect = refresh
        with patch.object(campus,'collect',return_value={'balance':'10 元'}):
            self.assertEqual(query.query_page(page),{'balance':'10 元'})
        page.close.assert_not_called()

    def test_login_manual_close(self):
        query = campus.Query()
        page = unittest.mock.Mock(url='https://auth.seu.edu.cn/dist/')
        page.is_closed.side_effect = [False, True]
        with patch.object(campus,'collect') as collect:
            self.assertIsNone(query.query_page(page))
            collect.assert_not_called()

    def test_self_service_offline(self):
        pages = {
            campus.DASHBOARD: '''<dl><dt>25 <small>元</small></dt><dd>账户余额</dd></dl>
                <dl><dt>16 GB</dt><dd>已用流量</dd></dl>
                <table><tr><td><label>计费方式：</label></td><td><span>A</span></td></tr></table>
                <a href="/Self/devices">我的设备</a><a href="https://example.org/">在线设备</a>''',
            campus.BILLS: '''<table><thead><tr><th>账单开始时间</th>'''+'<th>列</th>'*7+'''</tr></thead>
                <tbody><tr><td>2026-12-01</td><td></td><td>A</td><td>0</td><td>6</td><td>45</td>
                <td>2000</td><td>1</td></tr></tbody></table>''',
            campus.SERVICE+'devices': '''<table><thead><tr><th>MAC</th><th>终端信息</th></tr></thead>
                <tbody><tr><td>00:01:02:03:04:05</td><td>PC</td></tr></tbody></table>''',
        }
        with auth.sync_playwright() as pw:
            browser = pw.chromium.launch(**runtime.browser_options(pw))
            page = browser.new_page()
            online = [dict(mac='00:01:02:03:04:05',terminalType='Windows',hostName='PC',loginTime='2026-12-01 10:11:12')]
            def respond(route):
                url = route.request.url.split('?')[0]
                if url==campus.LISTS['在线']:
                    return route.fulfill(json=online)
                if url==campus.LISTS['绑定']:
                    return route.fulfill(status=503)
                return route.fulfill(body=pages[url],content_type='text/html; charset=utf-8')
            page.route('**/*',respond)
            page.goto(campus.DASHBOARD)
            data = campus.collect(page,lambda: False)
            self.assertEqual((data['balance'],data['used'],data['method']),('25 元','16 GB','A'))
            self.assertEqual(data['bills'],[('2026-12','A','2000','0','6')])
            device = data['devices']['000102030405']
            self.assertEqual(device['kind'],'Windows')
            self.assertTrue(device['绑定'] and device['在线'])
            self.assertEqual(data['confirmed'],{'在线'})
            page.goto(campus.DASHBOARD)
            def bindings(route):
                self.assertIn('sortName=2',route.request.url)
                row = ['1','000102030405','#PC','昨天',''] if 'pageNumber=1&' in route.request.url else ['0','AABBCCDDEEFF','#Android','今天','']
                route.fulfill(json={'rows':[row],'total':2})
            page.route(campus.LISTS['绑定']+'*',bindings)
            data = campus.collect(page,lambda: False)
            self.assertEqual(data['confirmed'],{'在线','绑定'})
            self.assertEqual(len(data['devices']),2)
            self.assertEqual(data['devices']['000102030405']['time'],'2026-12-01 10:11:12')
            self.assertFalse(data['devices']['AABBCCDDEEFF'].get('在线'))
            online.clear()
            page.goto(campus.DASHBOARD)
            data = campus.collect(page,lambda: False)
            self.assertIn('在线',data['confirmed'])
            self.assertFalse(any(item.get('在线') for item in data['devices'].values()))

    def test_browser_offline(self):
        # No external requests. Supply the form and intercept the actual submission.
        submitted = []
        original = Route.fulfill

        def fetch(route, **kwargs):
            if route.request.url == net.PORTAL:
                return SimpleNamespace(status=200)
            submitted.append(kwargs['max_redirects'])
            return SimpleNamespace(status=302)

        def serve(route, **kwargs):
            return original(route, content_type='text/html', body='''
                    <script>function ee(){}</script>
                    <input type=hidden name=DDDDD><input type=text name=DDDDD>
                    <input type=password name=upass><input type=button name=0MKKey
                    onclick="fetch('https://w.seu.edu.cn:804/eportal/portal/login?test=1')">''')

        with patch.object(Route, 'fetch', fetch), patch.object(Route, 'fulfill', serve), \
                patch.object(net, 'network', return_value=dict(self.data,adapter='Wi-Fi')), \
                patch.object(net, 'account', side_effect=['离线', '在线']), \
                patch.object(auth.credentials, 'read', return_value=('test', 'test')) as cred:
            self.assertEqual(auth.login(self.data['ip'],adapter='WLAN 3'), '状态变化，取消登录')
            cred.assert_not_called()
            self.assertEqual(auth.login(self.data['ip'],adapter='Wi-Fi'), '校方已确认在线')
        self.assertEqual(submitted, [0])


if __name__ == '__main__':
    unittest.main()
