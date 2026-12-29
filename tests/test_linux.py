"""Unit tests for the isolated Ubuntu / Linux backend."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if sys.platform == 'win32':
    raise unittest.SkipTest('Linux-only tests')

from playwright.sync_api import Error as PlaywrightError

import diagnose as diag_mod
from linux import auth_store, browser, desktop, diagnose, extract_icon_png, ipc, wireless
import runtime
from wireless import Wifi


class IconExtractTests(unittest.TestCase):
    def test_extracts_valid_png_from_repo_ico(self):
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder) / 'NaiBox.png'
            out = extract_icon_png(runtime.ICON, dest)
            self.assertEqual(out, dest)
            raw = dest.read_bytes()
            self.assertTrue(raw.startswith(b'\x89PNG\r\n\x1a\n'))
            # Subsequent call reuses existing up-to-date file.
            mtime = dest.stat().st_mtime_ns
            extract_icon_png(runtime.ICON, dest)
            self.assertEqual(dest.stat().st_mtime_ns, mtime)


class LinuxDiagnoseTests(unittest.TestCase):
    def test_split_terse_handles_escaped_colons_and_backslashes(self):
        line = r'yes:SEU\:WLAN:AA\:BB\:CC\:DD\:EE\:FF:5180 MHz:36:82:866 Mbit/s:a\\b'
        self.assertEqual(
            diagnose.split_terse(line),
            ['yes', 'SEU:WLAN', 'AA:BB:CC:DD:EE:FF', '5180 MHz', '36', '82', '866 Mbit/s', r'a\b'],
        )

    def test_octets_reads_sysfs_and_rejects_traversal(self):
        self.assertIsNone(diagnose.octets(''))
        self.assertIsNone(diagnose.octets('../eth0'))
        self.assertIsNone(diagnose.octets('eth0/sub'))
        self.assertIsNone(diagnose.octets('eth\\0'))
        with tempfile.TemporaryDirectory() as folder:
            stats = Path(folder) / 'wlan0' / 'statistics'
            stats.mkdir(parents=True)
            (stats / 'rx_bytes').write_text('12345\n', 'ascii')
            (stats / 'tx_bytes').write_text('67890\n', 'ascii')
            orig_path = diagnose.Path
            def fake_path(arg):
                return orig_path(folder) if arg == '/sys/class/net' else orig_path(arg)
            with patch.object(diagnose, 'Path', side_effect=fake_path):
                self.assertEqual(diagnose.octets('wlan0'), (12345, 67890))

    def test_parse_ping_iputils_variants(self):
        ok = (
            'PING 10.0.0.1 (10.0.0.1) 56(84) bytes of data.\n'
            '64 bytes from 10.0.0.1: icmp_seq=1 ttl=64 time=0.45 ms\n'
            '64 bytes from 10.0.0.1: icmp_seq=2 ttl=64 time=9.2 ms\n'
            '--- 10.0.0.1 ping statistics ---\n'
            '3 packets transmitted, 2 received, 33% packet loss, time 2003ms\n'
        ).encode()
        self.assertEqual(diagnose.parse_ping(ok), ('4.85ms', [0.5, 9.2, None]))

        sub_ms = (
            '64 bytes from 10.0.0.1: icmp_seq=1 ttl=64 time=0.2 ms\n'
            '3 packets transmitted, 1 received, 66% packet loss\n'
        ).encode()
        self.assertEqual(diagnose.parse_ping(sub_ms), ('<1ms', [0.5, None, None]))

        lost = (
            '--- 10.0.0.1 ping statistics ---\n'
            '3 packets transmitted, 0 received, 100% packet loss, time 2022ms\n'
        ).encode()
        self.assertEqual(diagnose.parse_ping(lost), ('无响应', [None, None, None]))
        self.assertEqual(diagnose.parse_ping(b'ping: connect: Network is unreachable'), ('探测失败', []))
        self.assertEqual(diagnose.ping('10.0.0.2', ''), ('无网关', []))

    def test_network_always_uses_rescan_no(self):
        calls = []

        def fake_run(name, *args, timeout=6):
            calls.append((name, args))
            if args == ('-t', '-f', 'DEVICE,TYPE,STATE,CONNECTION', 'device'):
                return SimpleNamespace(returncode=0, stdout=b'wlp2s0:wifi:connected:SEU-WLAN\n')
            if args[0:3] == ('-t', '-f', '802-11-wireless.ssid,ipv4.method,802-11-wireless.mac-address-randomization'):
                return SimpleNamespace(
                    returncode=0,
                    stdout=b'802-11-wireless.ssid:SEU-WLAN\nipv4.method:auto\n802-11-wireless.mac-address-randomization:default\n',
                )
            if 'wifi' in args and 'list' in args:
                self.assertIn('--rescan', args)
                idx = args.index('--rescan')
                self.assertEqual(args[idx + 1], 'no')
                return SimpleNamespace(
                    returncode=0,
                    stdout=rb'yes:SEU-WLAN:AA\:BB\:CC\:DD\:EE\:FF:5220 MHz:44:86:866 Mbit/s' + b'\n',
                )
            if args[0:3] == ('-t', '-f', 'IP4.ADDRESS,IP4.GATEWAY,IP4.DNS,GENERAL.PRODUCT'):
                return SimpleNamespace(
                    returncode=0,
                    stdout=b'IP4.ADDRESS[1]:10.10.0.5/24\nIP4.GATEWAY:10.10.0.1\nIP4.DNS[1]:223.3.71.75\nGENERAL.PRODUCT:Intel Wi-Fi 6\n',
                )
            if name == 'iw':
                return SimpleNamespace(
                    returncode=0,
                    stdout=b'Connected to aa:bb:cc:dd:ee:ff\n\tfreq: 5220\n\trx bitrate: 866.7 MBit/s\n\ttx bitrate: 780.0 MBit/s\n',
                )
            return SimpleNamespace(returncode=1, stdout=b'')

        with patch.object(diagnose, 'run', side_effect=fake_run):
            info = diagnose.network(details=True)

        self.assertEqual(info['wifi'], diagnose.SSID)
        self.assertEqual(info['adapter'], 'wlp2s0')
        self.assertEqual(info['bssid'], 'AA:BB:CC:DD:EE:FF')
        self.assertEqual(info['band'], '5 GHz')
        self.assertEqual(info['channel'], '44')
        self.assertEqual(info['signal'], '86%')
        self.assertEqual(info['ip'], '10.10.0.5')
        self.assertEqual(info['gateway'], '10.10.0.1')
        self.assertEqual(info['dhcp'], '是')
        self.assertEqual(info['rx'], '866.7')
        self.assertEqual(info['tx'], '780.0')
        self.assertEqual(info['model'], 'Intel Wi-Fi 6')
        self.assertTrue(any('list' in args for _, args in calls))

    def test_network_unknown_and_other(self):
        with patch.object(diagnose, 'run', return_value=SimpleNamespace(returncode=1, stdout=b'')):
            self.assertEqual(diagnose.network(), {'wifi': diagnose.UNKNOWN_WIFI})

        def other_run(name, *args, timeout=6):
            if args == ('-t', '-f', 'DEVICE,TYPE,STATE,CONNECTION', 'device'):
                return SimpleNamespace(returncode=0, stdout=b'wlp2s0:wifi:connected:Hotspot\n')
            return SimpleNamespace(returncode=0, stdout=b'802-11-wireless.ssid:Hotspot\nipv4.method:auto\n')

        with patch.object(diagnose, 'run', side_effect=other_run):
            self.assertEqual(diagnose.network(), {'wifi': '其他网络'})

    def test_checkup_without_address(self):
        data = dict.fromkeys(
            ['model', 'radio', 'band', 'channel', 'signal', 'bssid', 'rx', 'tx', 'gateway', 'dhcp'],
            '',
        )
        data.update(wifi=diagnose.SSID, ip='169.254.1.2', adapter='wlp2s0', dns=['10.1.1.1'], random_mac='never')
        with patch.object(diag_mod, 'network', return_value=data), patch.object(diag_mod, 'fetch') as fetch:
            result = dict(diagnose.checkup('网络体检'))
        self.assertEqual(result['随机硬件地址'], '关闭')
        self.assertEqual(result['DNS 服务器'], '10.1.1.1')
        self.assertIn('地址异常', result)
        fetch.assert_not_called()

    def test_parse_monitor_line_events(self):
        state = {}
        resolver = lambda con: con == 'SEU-WLAN'
        self.assertIsNone(diagnose.parse_monitor_line("wlp2s0: using connection 'SEU-WLAN'", state, resolver, stamp='t0'))
        ev = diagnose.parse_monitor_line('wlp2s0: connected', state, resolver, stamp='t1')
        self.assertEqual(ev, {'time': 't1', 'event': '8001', 'reason': 'SEU-WLAN'})
        ev = diagnose.parse_monitor_line('wlp2s0: disconnected', state, resolver, stamp='t2')
        self.assertEqual(ev, {'time': 't2', 'event': '8003', 'reason': 'disconnected'})
        # Disconnecting again without active campus connection emits nothing.
        self.assertIsNone(diagnose.parse_monitor_line('wlp2s0: disconnected', state, resolver, stamp='t3'))
        # Non-SEU-WLAN connection is ignored.
        self.assertIsNone(diagnose.parse_monitor_line("wlp2s0: using connection 'Phone'", state, resolver, stamp='t4'))
        self.assertIsNone(diagnose.parse_monitor_line('wlp2s0: connected', state, resolver, stamp='t5'))
        self.assertIsNone(diagnose.parse_monitor_line('wlp2s0: disconnected', state, resolver, stamp='t6'))
        # Failed campus connection emits 8002.
        diagnose.parse_monitor_line("wlp2s0: using connection 'SEU-WLAN'", state, resolver, stamp='t7')
        ev = diagnose.parse_monitor_line('wlp2s0: connection failed', state, resolver, stamp='t8')
        self.assertEqual(ev, {'time': 't8', 'event': '8002', 'reason': 'connection failed'})


class LinuxWirelessTests(unittest.TestCase):
    def _mock_nmcli(self, radio='enabled', devices='', conns='', details=None):
        details = details or {}

        def fake(*args):
            if args == ('radio', 'wifi'):
                return radio
            if args == ('-t', '-f', 'DEVICE,TYPE,STATE,CONNECTION', 'device'):
                return devices
            if args == ('-t', '-f', 'NAME,TYPE', 'connection', 'show'):
                return conns
            if args[:2] == ('-t', '-f') and args[3:5] == ('connection', 'show'):
                return details.get(args[5], '')
            return ''

        return fake

    def test_radio_disabled(self):
        mock = self._mock_nmcli(radio='disabled', devices='wlp2s0:wifi:unavailable:\n')
        with patch.object(wireless, '_nmcli', side_effect=mock):
            state = wireless.status()
        self.assertIsNone(state.auto)
        self.assertIn('开启 Wi-Fi', state.error)

    def test_missing_and_ambiguous_profiles(self):
        mock = self._mock_nmcli(
            devices='wlp2s0:wifi:disconnected:\n',
            conns='Home:802-11-wireless\n',
            details={'Home': '802-11-wireless.ssid:HomeNet\nconnection.autoconnect:yes\nconnection.interface-name:\n'},
        )
        with patch.object(wireless, '_nmcli', side_effect=mock):
            state = wireless.status()
        self.assertIsNone(state.auto)
        self.assertIn('未保存', state.error)

        dup = self._mock_nmcli(
            devices='wlp2s0:wifi:disconnected:\n',
            conns='SEU-1:802-11-wireless\nSEU-2:802-11-wireless\n',
            details={
                'SEU-1': '802-11-wireless.ssid:SEU-WLAN\nconnection.autoconnect:yes\nconnection.interface-name:\n',
                'SEU-2': '802-11-wireless.ssid:SEU-WLAN\nconnection.autoconnect:no\nconnection.interface-name:\n',
            },
        )
        with patch.object(wireless, '_nmcli', side_effect=dup):
            state = wireless.status()
        self.assertIsNone(state.auto)
        self.assertIn('多个', state.error)

    def test_status_and_change_autoconnect_and_connect(self):
        before = Wifi('wlp2s0', '', False, 'campus')
        after_auto = Wifi('wlp2s0', '', True, 'campus')
        with patch.object(wireless, 'status', side_effect=[before, after_auto]), \
                patch.object(wireless, '_nmcli', return_value='') as nmcli:
            result = wireless.change('auto', before)
        self.assertEqual(result, after_auto)
        nmcli.assert_called_once_with('connection', 'modify', 'campus', 'connection.autoconnect', 'yes')

        after_conn = Wifi('wlp2s0', diagnose.SSID, False, 'campus')
        with patch.object(wireless, 'status', side_effect=[before, after_conn]), \
                patch.object(wireless, '_nmcli', return_value='') as nmcli, \
                patch.object(wireless.time, 'sleep'):
            result = wireless.change('connect', before)
        self.assertEqual(result, after_conn)
        nmcli.assert_called_once_with('connection', 'up', 'campus', 'ifname', 'wlp2s0')

        # Refuse modifying when state changed.
        with patch.object(wireless, 'status', return_value=after_conn), \
                patch.object(wireless, '_nmcli') as nmcli:
            with self.assertRaisesRegex(RuntimeError, '已变化'):
                wireless.change('disconnect', before)
            nmcli.assert_not_called()


class LinuxAuthStoreTests(unittest.TestCase):
    def test_roundtrip_with_keyring_backend(self):
        store = {}

        class FakeBackend:
            priority = 5

        def set_pw(service, key, val):
            store[(service, key)] = val

        def get_pw(service, key):
            return store.get((service, key))

        def del_pw(service, key):
            if (service, key) not in store:
                raise auth_store.PasswordDeleteError('missing')
            del store[(service, key)]

        with patch.object(auth_store.keyring, 'get_keyring', return_value=FakeBackend()), \
                patch.object(auth_store.keyring, 'set_password', side_effect=set_pw), \
                patch.object(auth_store.keyring, 'get_password', side_effect=get_pw), \
                patch.object(auth_store.keyring, 'delete_password', side_effect=del_pw):
            auth_store.save('SEU-TEST', '213000001', 'p@ss中文')
            self.assertEqual(auth_store.read('SEU-TEST'), ('213000001', 'p@ss中文'))
            auth_store.delete('SEU-TEST')
            auth_store.delete('SEU-TEST')  # Deleting absent credential is a no-op.
            with self.assertRaisesRegex(RuntimeError, '未找到'):
                auth_store.read('SEU-TEST')

    def test_fail_backend_is_rejected(self):
        fail_cls = type('Keyring', (), {'__module__': 'keyring.backends.fail', 'priority': 0})
        with patch.object(auth_store.keyring, 'get_keyring', return_value=fail_cls()):
            with self.assertRaisesRegex(RuntimeError, '密钥环不可用'):
                auth_store.save('SEU-TEST', 'u', 'p')
            with self.assertRaisesRegex(RuntimeError, '密钥环不可用'):
                auth_store.read('SEU-TEST')


class LinuxBrowserTests(unittest.TestCase):
    def test_is_snap_rejects_snap_paths_and_wrappers(self):
        with tempfile.TemporaryDirectory() as folder:
            wrapper = Path(folder) / 'chromium-browser'
            wrapper.write_text('#!/bin/sh\nexec /snap/bin/chromium "$@"\n', 'utf-8')
            self.assertTrue(browser._is_snap(wrapper))

            real_bin = Path(folder) / 'google-chrome'
            real_bin.write_bytes(b'\x7fELFfake-binary')
            self.assertFalse(browser._is_snap(real_bin))

            self.assertTrue(browser._is_snap('/snap/bin/chromium'))

    def test_launch_falls_back_to_system_chromium_only_when_missing(self):
        missing = PlaywrightError("BrowserType.launch: Executable doesn't exist at /ms-playwright/chromium")
        fake_pw = SimpleNamespace(chromium=unittest.mock.Mock())
        fake_pw.chromium.launch.side_effect = [missing, 'system-browser']
        with patch.object(browser, 'find_system_chromium', return_value='/usr/bin/google-chrome'):
            res = browser.launch(fake_pw, channel=None, args=['--no-proxy-server'])
        self.assertEqual(res, 'system-browser')
        self.assertEqual(fake_pw.chromium.launch.call_args_list[1].kwargs['executable_path'], '/usr/bin/google-chrome')


class LinuxIpcAndDesktopTests(unittest.TestCase):
    def test_ipc_single_instance_and_stop(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, XDG_RUNTIME_DIR=folder):
            self.assertFalse(ipc.running())
            stop = ipc.acquire()
            self.assertIsNotNone(stop)
            try:
                self.assertTrue(ipc.running())
                self.assertIsNone(ipc.acquire())
                t = threading.Thread(target=lambda: (time.sleep(0.05), ipc.running(stop=True)))
                t.start()
                self.assertTrue(stop.wait(2.0))
                t.join(timeout=1)
            finally:
                stop.close()
            self.assertFalse(ipc.running())
            self.assertFalse((Path(folder) / 'naibox-monitor.sock').exists())

    def test_desktop_autostart_and_panel_listener(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, XDG_RUNTIME_DIR=folder):
            desk = Path(folder) / 'naibox.desktop'
            cmd = ['/opt/venv/bin/python', '/opt/NaiBox/src/monitor.py']
            with patch.object(desktop, 'AUTOSTART_DIR', Path(folder)), \
                    patch.object(desktop, 'AUTOSTART_FILE', desk):
                self.assertFalse(desktop.autostart_enabled(cmd))
                desktop.set_autostart(True, cmd, runtime.ICON, Path(folder))
                self.assertTrue(desktop.autostart_enabled(cmd))
                content = desk.read_text('utf-8')
                self.assertIn('[Desktop Entry]', content)
                self.assertIn('X-GNOME-Autostart-enabled=true', content)
                self.assertTrue((Path(folder) / 'NaiBox.png').is_file())
                desktop.set_autostart(False, cmd, runtime.ICON, Path(folder))
                self.assertFalse(desk.exists())

            woke = threading.Event()
            cleanup = desktop.start_panel_listener(woke.set)
            try:
                self.assertTrue(desktop.focus_existing_panel())
                self.assertTrue(woke.wait(1.0))
            finally:
                cleanup()
            self.assertFalse(desktop.focus_existing_panel())


class LinuxMonitorAndUiRegressionTests(unittest.TestCase):
    def test_main_uses_ascii_application_name_on_linux(self):
        from PySide6.QtCore import QObject
        import dashboard

        class FakeWindow(QObject):
            def __init__(self):
                super().__init__()
                self.guide = unittest.mock.Mock()
                self.show = unittest.mock.Mock()
                self.showNormal = unittest.mock.Mock()
                self.raise_ = unittest.mock.Mock()
                self.activateWindow = unittest.mock.Mock()

        fake_app = unittest.mock.Mock()
        fake_app.palette.return_value = unittest.mock.Mock()
        with patch.object(dashboard.linux_desktop, 'focus_existing_panel', return_value=False), \
                patch.object(dashboard.linux_desktop, 'start_panel_listener', return_value=lambda: None), \
                patch.object(dashboard, 'QApplication', return_value=fake_app), \
                patch.object(dashboard, 'Dashboard', return_value=FakeWindow()), \
                patch.object(dashboard, 'taskbar_icon'):
            dashboard.main()
        fake_app.setApplicationName.assert_called_once_with('NaiBox')
        fake_app.setDesktopFileName.assert_called_once_with('naibox')

    def test_link_recovery_and_auto_auth_flow_offline(self):
        import auth
        import monitor

        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            with patch.object(auth, 'ENABLED', base / 'auto.enabled'), \
                    patch.object(auth, 'PAUSED', base / 'auto.paused'), \
                    patch.object(monitor, 'LAST', base / 'last-attempt'):
                auth.ENABLED.write_text('', encoding='ascii')

                # 1. Stalled link triggers disconnect -> reconnect after 60s on Linux.
                recovery = monitor.LinkRecovery()
                stalled = dict(
                    wifi=diagnose.SSID, adapter='wlp2s0', ip='10.0.0.2',
                    ping='无响应', account='未知/curl-28',
                    external='curl-28', campus='curl-6', backup='curl-6',
                )
                connected = Wifi('wlp2s0', diagnose.SSID, True, 'SEU-WLAN')
                disconnected = connected._replace(ssid='')
                with patch.object(monitor.wireless, 'status', return_value=connected), \
                        patch.object(monitor.wireless, 'change', side_effect=[disconnected, connected]) as change:
                    recovery.check(stalled, 0)
                    recovery.check(stalled, 30)
                    change.assert_not_called()
                    recovery.check(stalled, 60)
                self.assertEqual(
                    change.call_args_list,
                    [unittest.mock.call('disconnect', connected), unittest.mock.call('connect', disconnected)],
                )

                # 2. Two consecutive offline samples trigger guarded auto-auth and clear PAUSED on success.
                offline = dict(
                    wifi=diagnose.SSID, adapter='wlp2s0', ip='10.0.0.2',
                    ping='2ms', account='离线', external='疑似门户/302',
                    campus='200', backup='curl-28',
                )
                offline['state'] = diag_mod.classify(offline)
                self.assertFalse(monitor.eligible({}, offline))
                self.assertTrue(monitor.eligible(offline, offline))

                online = dict(offline, account='在线', external='正常', state='正常')
                with patch.object(auth, 'login', return_value='校方已确认在线') as login, \
                        patch.object(diag_mod, 'sample', return_value=online):
                    result = monitor.attempt(offline)
                login.assert_called_once()
                self.assertEqual(result['account'], '在线')
                self.assertFalse(auth.PAUSED.exists())
                # 5-minute cooldown prevents immediate duplicate login.
                self.assertFalse(monitor.eligible(offline, offline))


if __name__ == '__main__':
    unittest.main()
