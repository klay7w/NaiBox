import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import runtime
from backend import probes, system, wireless
from common import SSID, UNKNOWN_WIFI, Wifi, auth, diagnose, health

DEVICE = ['wlan0:wifi:connected:campus']
AP = [r'*:5180 MHz:36:91:11\:22\:33\:44\:55\:66:SEU-WLAN']
PROFILE = ['connection.uuid:campus', 'connection.interface-name:', 'connection.autoconnect:yes',
           '802-11-wireless.ssid:SEU-WLAN']


@unittest.skipIf(runtime.WINDOWS, 'Linux API')
class LinuxTests(unittest.TestCase):
    def test_nmcli_escaping_and_cached_scan(self):
        self.assertEqual(wireless.split_terse(r'a\:b:c\\:d'), ['a:b', 'c\\', 'd'])
        with patch.object(wireless, 'nm', side_effect=[DEVICE, AP]) as nm:
            self.assertEqual(wireless.interfaces()[0]['wifi'], SSID)
            self.assertEqual(nm.call_args.args[-2:], ('--rescan', 'no'))

    def test_radio_and_nmcli_errors(self):
        with patch.object(wireless, 'nm', side_effect=[['wlan0:wifi:unavailable:'], ['disabled']]):
            with self.assertRaisesRegex(RuntimeError, '飞行模式'):
                wireless.status()
        for code, message, expected in [(1, 'Not authorized', '权限'), (8, '', '服务'), (3, '', '超时')]:
            with patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], code, '', message)):
                with self.assertRaisesRegex(RuntimeError, expected):
                    wireless.nm('device')

    def test_connect_rechecks_without_reissuing_command(self):
        idle = Wifi('wlan0', '', True, 'campus')
        online = idle._replace(ssid=SSID)
        with patch.object(wireless, 'status', side_effect=[idle, idle, online]), \
                patch.object(wireless, 'nm') as nm, patch.object(time, 'sleep'):
            self.assertEqual(wireless.change('connect', idle), online)
            nm.assert_called_once_with('connection', 'up', 'uuid', 'campus', 'ifname', 'wlan0')

    def test_monitor_events_require_campus_uuid(self):
        from linux import events
        state = {}
        def feed(status):
            return events.parse_monitor_line('wlan0: ' + status, state)
        with patch.object(events, 'nm', return_value=DEVICE), \
                patch.object(events, 'campus_profiles', side_effect=[[], [{'connection.uuid':'campus'}],
                                                                    [{'connection.uuid':'campus'}]]):
            feed("using connection 'SEU-WLAN'")
            self.assertIsNone(feed('connected'))
            feed("using connection '宿舍'")
            self.assertEqual(feed('connected'), '8001')
            self.assertIsNone(feed('connected'))
            self.assertEqual(feed('disconnected'), '8003')
            self.assertIsNone(feed('disconnected'))
            feed("using connection '宿舍'")
            self.assertEqual(feed('connection failed'), '8002')

    def test_monitor_falls_back_after_exit(self):
        from linux import events
        import io
        with patch.object(events, 'campus_devices', return_value={'wlan0':True}), \
                patch.object(events, 'wlan_events', return_value=[]) as journal, \
                patch.object(subprocess, 'Popen') as popen:
            popen.return_value.stdout = io.StringIO('wlan0: disconnected\n')
            with events.watch() as drain:
                for _ in range(100):
                    rows = drain(1)
                    if rows:
                        break
                    time.sleep(.01)
                self.assertEqual([row['event'] for row in rows], ['8003'])
                for _ in range(100):
                    if not drain(2) and journal.called:
                        break
                    time.sleep(.01)
                journal.assert_called_with(2)
            self.assertTrue(popen.return_value.stdout.closed)

    def test_monitor_and_journal_deduplicate_per_device(self):
        live = dict(source='nmcli', event='8003', adapter='wlan0', time='2026-01-01T00:00:01.050+00:00')
        journal = dict(live, source='NetworkManager', time='2026-01-01T00:00:01.010+00:00')
        rows = health.combine([live, dict(live, adapter='wlan1')], [journal], 1767225610)
        self.assertEqual([(r['source'],r['adapter']) for r in rows], [('NetworkManager','wlan0'),('nmcli','wlan1')])

    def test_edge_before_snap_wrapper(self):
        with tempfile.TemporaryDirectory() as folder:
            wrapper = Path(folder) / 'chromium-browser'
            wrapper.write_text('#!/bin/sh\nexec /snap/bin/chromium "$@"\n')
            self.assertTrue(runtime.is_snap(str(wrapper)))
        pw = SimpleNamespace(chromium=SimpleNamespace(executable_path='/missing'))
        edge = '/usr/bin/microsoft-edge-stable'
        with patch.object(os.path, 'isfile', return_value=True), \
                patch.object(os, 'access', side_effect=lambda p,_: p in (edge, '/usr/bin/google-chrome')), \
                patch.object(runtime, 'is_snap', side_effect=lambda p: p != edge):
            self.assertEqual(runtime.browser_options(pw), {'executable_path':edge})

    def test_connection_and_ipv4(self):
        cfg = ['GENERAL.CON-UUID:campus', 'IP4.ADDRESS[1]:10.1.2.3/24', 'IP4.GATEWAY:10.1.2.1', 'IP4.DNS[1]:10.1.2.2']
        with patch.object(wireless, 'nm', side_effect=[DEVICE, AP, PROFILE, DEVICE, AP]), \
                patch.object(probes, 'nm', side_effect=[cfg, ['ipv4.method:auto', '802-11-wireless.cloned-mac-address:random']]), \
                patch.object(probes, 'run', return_value=subprocess.CompletedProcess([],127,b'')):
            self.assertEqual(wireless.status(), Wifi('wlan0', SSID, True, 'campus'))
            data = probes.network(True)
            self.assertEqual(data['dhcp'], '是')
            self.assertEqual(dict(probes.settings(data))['随机硬件地址'], '每次连接随机')
            self.assertEqual((data['bssid'], data['band'], data['signal']), ('11:22:33:44:55:66', '5 GHz', '91%'))
            self.assertEqual((data['ip'], data['gateway'], data['dns']), ('10.1.2.3', '10.1.2.1', '10.1.2.2'))

    def test_link_rates_and_protocol_require_the_current_access_point(self):
        peer = '11:22:33:44:55:66'
        for flags, radio in [('EHT-MCS', '802.11be'), ('HE-MCS', '802.11ax'), ('VHT-MCS', '802.11ac'),
                             ('MCS', '802.11n'), ('', '')]:
            raw = f'Connected to {peer} (on wlan0)\n\trx bitrate: 1201.0 MBit/s {flags} 8\n\ttx bitrate: 86.7 MBit/s\n'
            with patch.object(probes, 'run', return_value=subprocess.CompletedProcess([],0,raw.encode())):
                self.assertEqual(probes.link_info('wlan0', peer), (radio, '1201.0', '86.7'))
                self.assertEqual(probes.link_info('wlan0', 'other'), ('', '', ''))

    def test_mac_policy(self):
        for mode, label in [('random','每次连接随机'), ('stable','稳定随机'), ('stable-ssid','按 SSID 稳定随机'),
                            ('permanent','使用硬件地址'), ('preserve','保留当前地址'), ('unknown','未确认'),
                            (r'11\:22\:33\:44\:55\:66','指定地址')]:
            self.assertEqual(probes.mac_mode({'802-11-wireless.cloned-mac-address':mode}), label)
        self.assertEqual(probes.mac_mode({'802-11-wireless.mac-address-randomization':'default'}), '跟随系统设置')

    def test_journal_scopes_by_profile_interface_and_boot(self):
        def row(t, message, device='wlan0', boot='A', **extra):
            return json.dumps({'__REALTIME_TIMESTAMP': str(t*1000000), '_BOOT_ID':boot,
                               'MESSAGE':f'<info> [0] device ({device}): {message}', **extra})
        start = "Activation: starting connection '宿舍' (campus)"
        up = "state change: secondaries -> activated (reason 'none', sys-iface-state: 'managed')"
        down = "state change: activated -> deactivating (reason 'user-requested', sys-iface-state: 'managed')"
        fail = "state change: config -> failed (reason 'ssid-not-found', sys-iface-state: 'managed')"
        raw = '\n'.join(['bad', '{}',row(1, start), row(2, up),row(3,down,'wlan1'),row(4,down),
                         row(5,"state change: deactivating -> disconnected (reason 'none')"),
                         row(6,"Activation: starting connection 'SEU-WLAN' (other)"),row(7,up),row(8,down),
                         row(9,start),row(10,up,boot='B'),row(11,fail,boot='B',NM_CONNECTION='campus')]).encode()
        with patch.object(probes, 'journal', return_value=raw), \
                patch.object(probes,'campus_profiles',return_value=[{'connection.uuid':'campus'}]):
            events = probes.wlan_events(1)
            self.assertEqual([e['event'] for e in events], ['8001','8003','8002'])
            self.assertEqual(probes.wlan_events(4), events[-1:])
            self.assertIn('NetworkManager',health.describe(events[1])[1])
            self.assertEqual(events[1]['reason'],'user-requested')
            self.assertEqual(len(health.combine(events,events,12)),3)

    def test_journal_unavailable_or_empty(self):
        with patch.object(probes,'run',return_value=subprocess.CompletedProcess([],1,b'',b'')) as run:
            self.assertEqual(probes.wlan_events(time.time()-10), [])
            self.assertEqual(run.call_count,1)
        with patch.object(probes,'run',return_value=subprocess.CompletedProcess([],1,b'',b'permission denied')), \
                self.assertRaises(OSError):
            probes.wlan_events(0)

    def test_browser_selection(self):
        pw = SimpleNamespace(chromium=SimpleNamespace(executable_path=runtime.PANEL[0]))
        self.assertEqual(runtime.browser_options(pw), {'channel':'chromium'})
        pw.chromium.executable_path = '/missing/naibox/browser'
        with patch.object(os.path,'isfile',return_value=True), patch.object(os,'access',side_effect=lambda p,_:p=='/usr/bin/chromium'):
            self.assertEqual(runtime.browser_options(pw), {'executable_path':'/usr/bin/chromium'})

    def test_panel_reuses_minimized_window(self):
        from PySide6.QtWidgets import QApplication, QWidget
        app = QApplication.instance() or QApplication([])
        with patch.dict(os.environ, WAYLAND_DISPLAY='naibox-test-' + str(os.getpid())):
            server = system.panel_server(app)
            self.addCleanup(server.close)
            window = QWidget()
            self.addCleanup(window.close)
            system.watch_panel(server, window)
            window.showMinimized()
            app.processEvents()
            self.assertTrue(window.isMinimized())
            self.assertIsNone(system.panel_server(app))
            app.processEvents()
            self.assertFalse(window.isMinimized())

    def test_unknown_or_changed_network_never_triggers_login(self):
        for result in [RuntimeError(), ['eth0:ethernet:connected:other'], ['wlan0:wifi:connecting:campus'], ['?']]:
            with patch.object(wireless, 'nm', side_effect=[result]), patch.object(diagnose, 'fetch') as fetch:
                self.assertEqual(diagnose.sample()['wifi'], UNKNOWN_WIFI)
                fetch.assert_not_called()
        for cfg in [['GENERAL.CON-UUID:other'], ['GENERAL.CON-UUID:campus']]:
            with patch.object(wireless, 'nm', side_effect=[DEVICE, AP]), \
                    patch.object(probes, 'nm', return_value=cfg):
                self.assertEqual(diagnose.sample()['wifi'], UNKNOWN_WIFI)

    def test_ambiguous_or_renamed_profile_is_not_modified(self):
        idle = ['wlan0:wifi:disconnected:']
        profiles = ['campus:802-11-wireless', 'other:802-11-wireless']
        second = ['connection.uuid:other'] + PROFILE[1:]
        with patch.object(wireless, 'nm', side_effect=[idle, profiles, PROFILE + [''] + second]):
            self.assertIsNone(wireless.status().auto)
        with patch.object(wireless, 'nm', side_effect=[idle, PROFILE[:-1] + ['802-11-wireless.ssid:Other']]) as nm:
            with self.assertRaises(RuntimeError):
                wireless.change('connect', Wifi('wlan0', '', True, 'campus'))
            self.assertEqual(nm.call_count, 2)

    def test_change_is_scoped_and_verified(self):
        online = Wifi('wlan0', SSID, True, 'campus')
        idle = online._replace(ssid='')
        manual = online._replace(auto=False)
        for action, before, after, args in [
            ('manual', online, manual, ('connection', 'modify', 'uuid', 'campus', 'connection.autoconnect', 'no')),
            ('auto', manual, online, ('connection', 'modify', 'uuid', 'campus', 'connection.autoconnect', 'yes')),
            ('disconnect', online, idle, ('device', 'disconnect', 'wlan0')),
            ('connect', idle, online, ('connection', 'up', 'uuid', 'campus', 'ifname', 'wlan0')),
        ]:
            with patch.object(wireless, 'status', side_effect=[before, after]), patch.object(wireless, 'nm') as nm:
                self.assertEqual(wireless.change(action, before), after)
                nm.assert_called_once_with(*args)
        with patch.object(wireless, 'status', return_value=idle), patch.object(wireless, 'nm') as nm:
            with self.assertRaises(RuntimeError):
                wireless.change('disconnect', online)
            nm.assert_not_called()
            with self.assertRaises(RuntimeError):
                wireless.change('connect', idle)

    def test_ping_and_counters(self):
        self.assertEqual(probes.ping('', ''), ('无网关', []))
        with patch.object(probes, 'run') as run:
            run.return_value.stdout = b'time=0.7 ms\ntime=2.3 ms\n3 packets transmitted, 2 received'
            self.assertEqual(probes.ping('a','b'), ('1.5ms', [0.7, 2.3, None]))
            run.return_value.stdout = b'3 packets transmitted, 0 received'
            self.assertEqual(probes.ping('a','b'), ('无响应', [None]*3))
            run.return_value.stdout = b'time< 1ms\n3 packets transmitted, 1 received'
            self.assertEqual(probes.ping('a','b')[1], [1.0, None, None])
            run.return_value.stdout = b''
            self.assertEqual(probes.ping('a','b'), ('探测失败', []))
        self.assertEqual(len(probes.octets('lo')), 2)
        self.assertIsNone(probes.octets('no-such-device'))
        self.assertIsNone(probes.octets('/sys/class/net/lo'))

    def test_autostart_uses_monitor_command(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(system, 'AUTOSTART', Path(folder)/'naibox.desktop'), \
                patch.object(system, 'MONITOR', ['/tmp/校园 网%/NaiBox', '--monitor']):
            system.autostart(True)
            self.assertTrue(system.startup_enabled())
            self.assertIn('Exec="/tmp/校园 网%%/NaiBox" "--monitor"', system.AUTOSTART.read_text())
            system.autostart(False)
            self.assertFalse(system.AUTOSTART.exists())

    def test_missing_keyring_does_not_enable_auth(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(auth, 'ENABLED', Path(folder)/'auto.enabled'), \
                patch.object(subprocess, 'run', side_effect=FileNotFoundError) as run:
            with self.assertRaisesRegex(RuntimeError, '密钥环'):
                auth.save('test', 'test-secret')
            self.assertNotIn('test-secret', str(run.call_args.args))
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_monitor_lifecycle_without_wifi(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / 'NaiBox'
            env = dict(os.environ, XDG_DATA_HOME=folder, PATH=folder, DISPLAY='', WAYLAND_DISPLAY='')
            proc = subprocess.Popen(runtime.MONITOR, env=env)
            try:
                for _ in range(100):
                    if (data/'status.json').exists() or proc.poll() is not None:
                        break
                    time.sleep(.1)
                self.assertEqual(json.loads((data/'status.json').read_text())['state'], UNKNOWN_WIFI)
                subprocess.run(runtime.MONITOR, env=env, check=True, timeout=10)
                self.assertIsNone(proc.poll())
                subprocess.run(runtime.MONITOR + ['--stop'], env=env, check=True, timeout=10)
                self.assertEqual(proc.wait(10), 0)
                log = (data/'diagnosis.jsonl').read_text()
                self.assertEqual(log.count('启动监测'), 1)
                self.assertEqual(log.count('停止监测'), 1)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
