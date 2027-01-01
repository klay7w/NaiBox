from contextlib import ExitStack
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from playwright.sync_api import Route
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from backend import probes, wireless
from common import WIRED, auth, campus, diagnose as net, health, monitor, tooltip
import runtime
from ui import dashboard, quickstart

windows = unittest.skipUnless(sys.platform == 'win32', 'Windows-only')
NOW = int(time.time())


class ConnectionConfigTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config_path = Path(temp.name) / 'connection.json'
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(runtime, 'CONNECTION', self.config_path))
        stack.enter_context(patch.object(runtime, 'WIRED_SUPPORTED', True))
        stack.enter_context(patch.object(probes, 'WIRED_SUPPORTED', True))

    def test_defaults_and_atomic_persistence(self):
        self.assertEqual(runtime.connection_config(),
                         {'mode': 'wifi', 'adapter': '', 'interval': 10, 'portal': 'auto', 'wired_renew': False})
        self.assertEqual(runtime.connection_mode(), 'wifi')
        self.assertEqual(runtime.wired_adapter(), '')
        self.assertEqual(runtime.poll_interval(), 10)
        self.assertEqual(runtime.wired_portal(), 'auto')
        self.assertFalse(runtime.wired_renew())
        self.assertEqual(runtime.stale_after(), 45)

        saved = runtime.save_connection('wired', ' 以太网 ', interval=30, portal='wuxi', wired_renew=True)
        self.assertEqual(saved, {'mode': 'wired', 'adapter': '以太网', 'interval': 30,
                                 'portal': 'wuxi', 'wired_renew': True})
        self.assertTrue(self.config_path.is_file())
        self.assertFalse(self.config_path.with_suffix('.tmp').exists())
        self.assertEqual(runtime.connection_config(), saved)
        self.assertEqual(runtime.connection_mode(), 'wired')
        self.assertEqual(runtime.wired_adapter(), '以太网')
        self.assertEqual(runtime.poll_interval(), 30)
        self.assertEqual(runtime.wired_portal(), 'wuxi')
        self.assertTrue(runtime.wired_renew())
        self.assertEqual(runtime.stale_after(), 75)

        # Updating mode/adapter preserves previously saved interval, portal and wired_renew
        runtime.save_connection('wifi', '')
        self.assertEqual(runtime.connection_config(),
                         {'mode': 'wifi', 'adapter': '', 'interval': 30, 'portal': 'wuxi', 'wired_renew': True})

        runtime.save_connection('wired', '以太网', interval=60, portal='nanjing', wired_renew=False)
        self.assertEqual(runtime.poll_interval(), 60)
        self.assertEqual(runtime.wired_portal(), 'nanjing')
        self.assertFalse(runtime.wired_renew())
        self.assertEqual(runtime.stale_after(), 135)

    def test_invalid_mode_and_corrupt_json_fallback(self):
        with self.assertRaises(ValueError):
            runtime.save_connection('cellular', '')
        for bad in (0, 5, 15, 120, '30', True):
            with self.assertRaises(ValueError):
                runtime.save_connection('wired', '以太网', interval=bad)
        for bad_portal in ('shanghai', '', 123, 'https://evil.example/'):
            with self.assertRaises(ValueError):
                runtime.save_connection('wired', '以太网', portal=bad_portal)
        for bad_renew in (1, 0, 'true'):
            with self.assertRaises(ValueError):
                runtime.save_connection('wired', '以太网', wired_renew=bad_renew)
        default = {'mode': 'wifi', 'adapter': '', 'interval': 10, 'portal': 'auto', 'wired_renew': False}
        self.config_path.write_text('{broken json', encoding='utf-8')
        self.assertEqual(runtime.connection_config(), default)
        self.config_path.write_text(json.dumps({'mode': 'unknown', 'adapter': 'eth0'}), encoding='utf-8')
        self.assertEqual(runtime.connection_config(), default)
        self.config_path.write_text(
            json.dumps({'mode': 'wired', 'adapter': '以太网', 'interval': 99, 'portal': 'invalid', 'wired_renew': 'yes'}),
            encoding='utf-8',
        )
        self.assertEqual(runtime.connection_config(),
                         {'mode': 'wired', 'adapter': '以太网', 'interval': 10, 'portal': 'auto', 'wired_renew': False})

    def test_saved_wired_config_falls_back_to_wifi_when_unsupported(self):
        self.config_path.write_text(
            json.dumps({'mode': 'wired', 'adapter': 'eth0', 'interval': 30, 'portal': 'wuxi', 'wired_renew': True}),
            encoding='utf-8',
        )
        with patch.object(runtime, 'WIRED_SUPPORTED', False), \
                patch.object(probes, 'WIRED_SUPPORTED', False):
            self.assertFalse(runtime.supports_wired())
            self.assertFalse(net.supports_wired())
            cfg = runtime.connection_config()
            self.assertEqual(cfg, {'mode': 'wifi', 'adapter': '', 'interval': 30, 'portal': 'wuxi', 'wired_renew': True})
            self.assertEqual(runtime.connection_mode(), 'wifi')
            with self.assertRaises(ValueError):
                runtime.save_connection('wired', 'eth0')

    def test_linux_probes_network_accepts_mode_and_adapter_without_type_error(self):
        from linux import probes as linux_probes

        self.assertFalse(linux_probes.WIRED_SUPPORTED)
        device = {'adapter': 'wlan0', 'wifi': net.SSID, 'profile': 'campus',
                  'bssid': '11:22:33:44:55:66', 'band': '5 GHz', 'signal': '90%', 'channel': '36'}
        cfg = ['GENERAL.CON-UUID:campus', 'IP4.ADDRESS[1]:10.1.2.3/24', 'IP4.GATEWAY:10.1.2.1']
        with patch.object(linux_probes, 'interfaces', return_value=[dict(device)]), \
                patch.object(linux_probes, 'nm', return_value=cfg):
            result = linux_probes.network(details=False, mode='wired', adapter='eth0')
        self.assertEqual(result['wifi'], net.SSID)
        self.assertEqual(result['adapter'], 'wlan0')
        self.assertEqual(result['ip'], '10.1.2.3')

    @windows
    def test_windows_edge_fallback_when_chromium_missing(self):
        pw = SimpleNamespace(chromium=SimpleNamespace(executable_path=r'Z:\missing\chrome.exe'))
        with patch.object(runtime, 'CHANNEL', None), \
                patch.object(runtime, 'windows_edge', return_value=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'):
            self.assertEqual(runtime.browser_options(pw), {'channel': 'msedge'})
        with patch.object(runtime, 'CHANNEL', None), \
                patch.object(runtime, 'windows_edge', return_value=None):
            self.assertEqual(runtime.browser_options(pw), {'channel': None})
        with patch.object(runtime, 'CHANNEL', None), \
                patch.object(os.path, 'isfile', return_value=True), \
                patch.object(runtime, 'windows_edge', return_value=r'C:\Edge\msedge.exe'):
            self.assertEqual(runtime.browser_options(pw), {'channel': None})


@windows
class WiredProbeTests(unittest.TestCase):
    EN_ADDRS = (
        'Configuration for interface "ProxyTUN"\r\n'
        '    DHCP enabled:                         No\r\n'
        '    IP Address:                           198.18.0.1\r\n'
        '    Subnet Prefix:                        198.18.0.0/30 (mask 255.255.255.252)\r\n'
        '    Default Gateway:                      198.18.0.2\r\n'
        '    InterfaceMetric:                      0\r\n\r\n'
        'Configuration for interface "以太网"\r\n'
        '    DHCP enabled:                         Yes\r\n'
        '    IP Address:                           10.9.200.42\r\n'
        '    Subnet Prefix:                        10.9.130.0/24 (mask 255.255.255.0)\r\n'
        '    Default Gateway:                      10.9.200.254\r\n'
        '    InterfaceMetric:                      25\r\n\r\n'
        'Configuration for interface "WLAN"\r\n'
        '    DHCP enabled:                         Yes\r\n'
        '    IP Address:                           10.10.0.5\r\n'
        '    Default Gateway:                      10.10.0.1\r\n'
        '    InterfaceMetric:                      10\r\n\r\n'
        'Configuration for interface "vEthernet (WSL)"\r\n'
        '    DHCP enabled:                         No\r\n'
        '    IP Address:                           172.25.0.1\r\n'
        '    Default Gateway:                      172.25.0.2\r\n'
        '    InterfaceMetric:                      15\r\n\r\n'
        'Configuration for interface "Ethernet 2"\r\n'
        '    DHCP enabled:                         Yes\r\n'
        '    IP Address:                           10.9.131.20\r\n'
        '    InterfaceMetric:                      35\r\n\r\n'
        'Configuration for interface "蓝牙网络连接"\r\n'
        '    DHCP enabled:                         Yes\r\n'
        '    InterfaceMetric:                      65\r\n\r\n'
        'Configuration for interface "Loopback Pseudo-Interface 1"\r\n'
        '    DHCP enabled:                         No\r\n'
        '    IP Address:                           127.0.0.1\r\n'
        '    InterfaceMetric:                      75\r\n'
    )

    EN_IFACES = (
        'Idx     Met         MTU          State                Name\r\n'
        '---  ----------  ----------  ------------  ---------------------------\r\n'
        '  1          75  4294967295  connected     Loopback Pseudo-Interface 1\r\n'
        '  3           0        9000  connected     ProxyTUN\r\n'
        '  5          10        1500  connected     WLAN\r\n'
        '  7          15        1500  connected     vEthernet (WSL)\r\n'
        ' 12          25        1500  connected     以太网\r\n'
        ' 14          35        1500  disconnected  Ethernet 2\r\n'
        ' 18          65        1500  disconnected  蓝牙网络连接\r\n'
    )

    ZH_ADDRS = (
        '接口 "ClashTun" 的配置\r\n'
        '    DHCP 已启用:                          否\r\n'
        '    IP 地址:                           198.18.0.1\r\n'
        '    默认网关:                      198.18.0.2\r\n'
        '    InterfaceMetric:                      0\r\n\r\n'
        '接口 "以太网" 的配置\r\n'
        '    DHCP 已启用:                          是\r\n'
        '    IP 地址:                           10.9.200.42\r\n'
        '    默认网关:                      10.9.200.254\r\n'
        '    InterfaceMetric:                      25\r\n'
    )

    TW_ADDRS = (
        '介面 "乙太網路" 的設定\r\n'
        '    已啟用 DHCP:                          是\r\n'
        '    IP 位址:                           10.9.130.88\r\n'
        '    預設閘道:                      10.9.200.254\r\n'
        '    介面計量:                             20\r\n'
    )

    WLAN_OUT = 'Name : WLAN\r\nState : connected\r\nSSID : SEU-WLAN\r\n'

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(runtime, 'CONNECTION', Path(temp.name) / 'connection.json'))
        runtime.save_connection('wired', '')

    def _mock_netsh(self, addrs, ifaces, wlan=WLAN_OUT, wlan_code=0, dns='172.19.2.1\n221.228.255.1'):
        def fake_run(name, *args):
            if name == 'netsh' and args[:3] == ('interface', 'ipv4', 'show'):
                if args[3] == 'addresses':
                    return SimpleNamespace(returncode=0, stdout=addrs.encode('utf-8'))
                if args[3] == 'interfaces':
                    return SimpleNamespace(returncode=0, stdout=ifaces.encode('utf-8'))
                if args[3] == 'dnsservers':
                    return SimpleNamespace(returncode=0, stdout=dns.encode('utf-8'))
            if name == 'netsh' and args == ('wlan', 'show', 'interfaces'):
                return SimpleNamespace(returncode=wlan_code, stdout=wlan.encode('utf-8'))
            raise AssertionError(f'Unexpected command: {name} {args}')
        return fake_run

    def test_english_wired_discovery_filters_tun_wifi_loopback_and_virtual(self):
        with patch.object(probes, 'run', side_effect=self._mock_netsh(self.EN_ADDRS, self.EN_IFACES)), \
                patch.object(probes, 'link_details', return_value=('Realtek PCIe GbE Family Controller', '1000 Mbps', '1000 Mbps')):
            self.assertEqual(probes.wired_adapters(), ['以太网', 'Ethernet 2'])
            data = net.network(details=True)
            self.assertEqual(data['mode'], 'wired')
            self.assertEqual(data['wifi'], WIRED)
            self.assertEqual(data['adapter'], '以太网')
            self.assertEqual(data['ip'], '10.9.200.42')
            self.assertEqual(data['gateway'], '10.9.200.254')
            self.assertEqual(data['dhcp'], 'Yes')
            self.assertEqual(data['model'], 'Realtek PCIe GbE Family Controller')
            self.assertEqual(data['link_speed'], '1000 Mbps')
            for wireless_key in ('bssid', 'band', 'signal', 'channel', 'radio'):
                self.assertEqual(data[wireless_key], '')

    def test_localized_chinese_and_traditional_parsing_without_wlansvc(self):
        zh_ifaces = (
            'Idx     Met         MTU          State                Name\r\n'
            '  3           0        9000  已连接     ClashTun\r\n'
            ' 12          25        1500  已连接     以太网\r\n'
        )
        with patch.object(probes, 'run', side_effect=self._mock_netsh(self.ZH_ADDRS, zh_ifaces, wlan='', wlan_code=1)):
            data = net.network(details=True)
            self.assertEqual((data['adapter'], data['ip'], data['gateway'], data['dhcp']),
                             ('以太网', '10.9.200.42', '10.9.200.254', '是'))

        tw_ifaces = ' 10 20 1500 已連線 乙太網路\r\n'
        with patch.object(probes, 'run', side_effect=self._mock_netsh(self.TW_ADDRS, tw_ifaces, wlan='', wlan_code=1)):
            data = net.network(details=True)
            self.assertEqual((data['adapter'], data['ip'], data['gateway'], data['dhcp']),
                             ('乙太網路', '10.9.130.88', '10.9.200.254', '是'))

    def test_explicit_adapter_selection_and_disconnected_state(self):
        runtime.save_connection('wired', 'Ethernet 2')
        with patch.object(probes, 'run', side_effect=self._mock_netsh(self.EN_ADDRS, self.EN_IFACES)):
            data = net.network()
            self.assertEqual(data, {'mode': 'wired', 'wifi': '未连接有线网络'})
            sampled = net.sample()
            self.assertEqual(sampled['state'], '未连接有线网络')
            self.assertEqual(net.checkup('网络体检'), [('有线网络', '未连接有线网络')])

    def test_wired_settings_skips_wlan_profile_and_reads_dns(self):
        data = dict(mode='wired', wifi=WIRED, adapter='以太网', ip='10.9.200.42',
                    gateway='10.9.200.254', dhcp='Yes', model='以太网')
        with patch.object(probes, 'run', side_effect=self._mock_netsh(self.EN_ADDRS, self.EN_IFACES)) as run_mock:
            items = probes.settings(data)
            self.assertEqual(items, [('DNS 服务器', '172.19.2.1、221.228.255.1')])
            run_mock.assert_called_once_with('netsh', 'interface', 'ipv4', 'show', 'dnsservers', 'name=以太网')

    def test_link_details_parses_mib_if_row2_and_falls_back(self):
        import struct

        self.assertEqual(probes.format_link_speed(1_000_000_000), '1000 Mbps')
        self.assertEqual(probes.format_link_speed(100_000_000), '100 Mbps')
        self.assertEqual(probes.format_link_speed(2_500_000_000), '2500 Mbps')
        self.assertEqual(probes.format_link_speed(0), '')
        self.assertEqual(probes.format_link_speed(2**64 - 1), '')

        encoded_desc = 'Realtek PCIe GbE Family Controller'.encode('utf-16-le')

        def fake_get_entry(buf):
            buf[542:542 + len(encoded_desc)] = encoded_desc
            struct.pack_into('<QQ', buf, 1192, 1_000_000_000, 1_000_000_000)
            return 0

        fake_api = SimpleNamespace(
            ConvertInterfaceAliasToLuid=lambda name, buf: 0 if name == '以太网' else 1,
            GetIfEntry2=fake_get_entry,
        )
        with patch.object(probes.ctypes, 'windll', SimpleNamespace(iphlpapi=fake_api)):
            self.assertEqual(probes.link_details('以太网'), ('Realtek PCIe GbE Family Controller', '1000 Mbps', '1000 Mbps'))
            self.assertEqual(probes.link_details('不存在'), ('', '', ''))

        with patch.object(probes, 'run', side_effect=self._mock_netsh(self.EN_ADDRS, self.EN_IFACES)), \
                patch.object(probes, 'link_details', return_value=('Realtek PCIe GbE Family Controller', '1000 Mbps', '1000 Mbps')):
            data = net.network(details=True)
            self.assertEqual(data['model'], 'Realtek PCIe GbE Family Controller')
            self.assertEqual(data['rx'], '1000 Mbps')
            self.assertEqual(data['tx'], '1000 Mbps')
            self.assertEqual(data['link_speed'], '1000 Mbps')

    def test_renew_wired_uses_ipconfig_and_handles_errors(self):
        with self.assertRaisesRegex(RuntimeError, '未指定'):
            probes.renew_wired('')
        with patch.object(probes, 'run', return_value=SimpleNamespace(returncode=0)) as run_mock:
            self.assertTrue(probes.renew_wired(' 以太网 '))
            run_mock.assert_called_once_with('ipconfig', '/renew', '以太网', timeout=15)
        with patch.object(probes, 'run', return_value=SimpleNamespace(returncode=28)), \
                self.assertRaisesRegex(RuntimeError, '超时'):
            probes.renew_wired('以太网')
        with patch.object(probes, 'run', return_value=SimpleNamespace(returncode=1)), \
                self.assertRaisesRegex(RuntimeError, '失败'):
            probes.renew_wired('以太网')

    def test_connected_wired_without_route_retains_adapter_and_triggers_renew_e2e(self):
        runtime.save_connection('wired', '', wired_renew=True)

        scenarios = [
            (
                'apipa_no_gateway',
                (
                    'Configuration for interface "ProxyTUN"\r\n'
                    '    IP Address:                           198.18.0.1\r\n'
                    '    Default Gateway:                      198.18.0.2\r\n'
                    '    InterfaceMetric:                      0\r\n\r\n'
                    'Configuration for interface "以太网"\r\n'
                    '    DHCP enabled:                         Yes\r\n'
                    '    IP Address:                           169.254.12.34\r\n'
                    '    InterfaceMetric:                      25\r\n\r\n'
                    'Configuration for interface "WLAN"\r\n'
                    '    IP Address:                           10.10.0.5\r\n'
                    '    Default Gateway:                      10.10.0.1\r\n'
                    '    InterfaceMetric:                      10\r\n'
                ),
                self.EN_IFACES,
                '169.254.12.34',
                '有线已连接，未获取有效 IPv4',
            ),
            (
                'missing_ip_only_in_interfaces',
                (
                    'Configuration for interface "ProxyTUN"\r\n'
                    '    IP Address:                           198.18.0.1\r\n'
                    '    Default Gateway:                      198.18.0.2\r\n'
                    '    InterfaceMetric:                      0\r\n\r\n'
                    'Configuration for interface "Loopback Pseudo-Interface 1"\r\n'
                    '    IP Address:                           127.0.0.1\r\n'
                    '    InterfaceMetric:                      75\r\n'
                ),
                self.EN_IFACES,
                '',
                '有线已连接，未获取 IPv4',
            ),
            (
                'valid_ip_missing_gateway',
                (
                    'Configuration for interface "ProxyTUN"\r\n'
                    '    IP Address:                           198.18.0.1\r\n'
                    '    Default Gateway:                      198.18.0.2\r\n'
                    '    InterfaceMetric:                      0\r\n\r\n'
                    'Configuration for interface "以太网"\r\n'
                    '    DHCP enabled:                         Yes\r\n'
                    '    IP Address:                           10.9.200.42\r\n'
                    '    InterfaceMetric:                      25\r\n'
                ),
                self.EN_IFACES,
                '10.9.200.42',
                '网关及校内探测异常，检查有线链路',
            ),
        ]

        for label, addrs_out, ifaces_out, expected_ip, expected_state in scenarios:
            with self.subTest(case=label):
                ipconfig_calls = []

                def fake_run(name, *args, **kwargs):
                    if name == 'ipconfig':
                        ipconfig_calls.append((args, kwargs))
                        return SimpleNamespace(returncode=0, stdout=b'')
                    if name == 'curl':
                        return SimpleNamespace(returncode=28, stdout=b'')
                    return self._mock_netsh(addrs_out, ifaces_out)(name, *args)

                recovery = monitor.LinkRecovery()
                with patch.object(probes, 'run', side_effect=fake_run), \
                        patch.object(net, 'run', side_effect=fake_run):
                    probed = probes.network()
                    self.assertEqual(probed['adapter'], '以太网')
                    self.assertEqual(probed['wifi'], WIRED)
                    self.assertEqual(probed['ip'], expected_ip)
                    self.assertFalse(probed['has_route'])

                    sampled = net.sample()
                    self.assertEqual(sampled['adapter'], '以太网')
                    self.assertEqual(sampled['state'], expected_state)

                    for t in (0, 20, 40, 59):
                        recovery.check(sampled, t)
                    self.assertEqual(ipconfig_calls, [])

                    recovery.check(sampled, 60)
                    self.assertEqual(ipconfig_calls, [(('/renew', '以太网'), {'timeout': 15})])

                    # 300s cooldown blocks another renew until t=360
                    for t in (300, 320, 340, 359):
                        recovery.check(sampled, t)
                    self.assertEqual(len(ipconfig_calls), 1)

                    recovery.check(sampled, 360)
                    self.assertEqual(len(ipconfig_calls), 2)

        # When both a routed Ethernet and an APIPA Ethernet are connected, auto-selection prefers the routed one
        dual_addrs = (
            'Configuration for interface "以太网"\r\n'
            '    DHCP enabled:                         Yes\r\n'
            '    IP Address:                           169.254.12.34\r\n'
            '    InterfaceMetric:                      10\r\n\r\n'
            'Configuration for interface "Ethernet 2"\r\n'
            '    DHCP enabled:                         Yes\r\n'
            '    IP Address:                           10.9.200.42\r\n'
            '    Default Gateway:                      10.9.200.254\r\n'
            '    InterfaceMetric:                      35\r\n'
        )
        dual_ifaces = (
            'Idx     Met         MTU          State                Name\r\n'
            ' 12          10        1500  connected     以太网\r\n'
            ' 14          35        1500  connected     Ethernet 2\r\n'
        )
        with patch.object(probes, 'run', side_effect=self._mock_netsh(dual_addrs, dual_ifaces)):
            preferred = probes.network()
            self.assertEqual(preferred['adapter'], 'Ethernet 2')
            self.assertTrue(preferred['has_route'])
            self.assertTrue(preferred['addresses_ok'])

    def test_addresses_probe_failure_never_triggers_dhcp_renew(self):
        runtime.save_connection('wired', '', wired_renew=True)

        failure_modes = [
            ('timeout', 28, b''),
            ('nonzero_error', 1, b'Access is denied.'),
            ('unparseable_output', 0, b'Unexpected netsh output without headers'),
            ('empty_output', 0, b'   \r\n'),
        ]

        for label, addr_code, addr_stdout in failure_modes:
            with self.subTest(failure=label):
                ipconfig_calls = []

                def fake_run(name, *args, **kwargs):
                    if name == 'ipconfig':
                        ipconfig_calls.append((args, kwargs))
                        return SimpleNamespace(returncode=0, stdout=b'')
                    if name == 'netsh' and args == ('interface', 'ipv4', 'show', 'addresses'):
                        return SimpleNamespace(returncode=addr_code, stdout=addr_stdout)
                    return self._mock_netsh('', self.EN_IFACES)(name, *args)

                recovery = monitor.LinkRecovery()
                with patch.object(probes, 'run', side_effect=fake_run), \
                        patch.object(net, 'run', side_effect=fake_run):
                    probed = probes.network()
                    self.assertEqual(probed['adapter'], '以太网')
                    self.assertEqual(probed['wifi'], WIRED)
                    self.assertFalse(probed['has_route'])
                    self.assertFalse(probed['addresses_ok'])

                    sampled = net.sample()
                    self.assertEqual(sampled['adapter'], '以太网')
                    self.assertFalse(sampled['addresses_ok'])
                    self.assertEqual(sampled['state'], '有线地址探测失败')
                    self.assertFalse(monitor.wired_stalled(sampled))

                    # Must never accumulate stall time or renew even well past 60s
                    for t in (0, 20, 40, 60, 120, 200):
                        recovery.check(sampled, t)
                    self.assertEqual(ipconfig_calls, [])
                    self.assertIsNone(recovery.adapter)

                    # Even if a confirmed stall started earlier, a probe failure resets stall tracking without renewing
                    confirmed_missing = dict(sampled, addresses_ok=True, ip='', state='有线已连接，未获取 IPv4')
                    recovery.check(confirmed_missing, 300)
                    recovery.check(confirmed_missing, 330)
                    recovery.check(sampled, 360)
                    self.assertEqual(ipconfig_calls, [])
                    self.assertIsNone(recovery.adapter)


class WiredFlowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        stack = ExitStack()
        self.addCleanup(stack.close)
        for module, name in [(auth, 'ENABLED'), (auth, 'PAUSED'), (monitor, 'LAST')]:
            stack.enter_context(patch.object(module, name, Path(temp.name) / name))
        stack.enter_context(patch.object(runtime, 'CONNECTION', Path(temp.name) / 'connection.json'))
        stack.enter_context(patch.object(runtime, 'WIRED_SUPPORTED', True))
        stack.enter_context(patch.object(probes, 'WIRED_SUPPORTED', True))
        stack.enter_context(patch.object(auth, 'TARGET', 'SEU-WiredTest-' + uuid.uuid4().hex))
        runtime.save_connection('wired', '以太网')
        auth.ENABLED.touch()
        self.wired_base = dict(mode='wired', wifi=WIRED, adapter='以太网', bssid='', band='',
                               signal='', channel='', ip='10.9.200.42', gateway='10.9.200.254')

    def test_wired_portal_urls_and_account_probe(self):
        self.assertEqual(net.portal(ip='10.9.200.42'), net.WIRED_PORTAL)
        self.assertEqual(net.status_url(ip='10.9.200.42'), net.WIRED_STATUS)
        self.assertEqual(net.portal(ip='223.3.100.5'), net.PORTAL)
        self.assertEqual(net.status_url(ip='223.3.100.5'), net.STATUS)
        self.assertEqual(net.portal(wired=False, ip='10.9.200.42'), net.PORTAL)
        self.assertEqual(net.status_url(wired=False, ip='10.9.200.42'), net.STATUS)

        runtime.save_connection('wired', '以太网', portal='nanjing')
        self.assertEqual(net.portal(ip='10.9.200.42'), net.PORTAL)
        runtime.save_connection('wired', '以太网', portal='wuxi')
        self.assertEqual(net.portal(ip='223.3.100.5'), net.WIRED_PORTAL)
        runtime.save_connection('wired', '以太网', portal='auto')

        with patch.object(net, 'fetch', return_value=('200', b'seucheck({"result":1})')) as fetch:
            self.assertEqual(net.account('10.9.200.42'), '在线')
            fetch.assert_called_once_with('10.9.200.42', net.WIRED_STATUS)

        with patch.object(net, 'fetch', return_value=('200', b'seucheck({"result":1})')) as fetch:
            self.assertEqual(net.account('223.3.100.5'), '在线')
            fetch.assert_called_once_with('223.3.100.5', net.STATUS)

        runtime.save_connection('wifi', '')
        with patch.object(net, 'fetch', return_value=('200', b'seucheck({"result":0})')) as fetch:
            self.assertEqual(net.account('10.10.0.1'), '离线')
            fetch.assert_called_once_with('10.10.0.1', net.STATUS)
        runtime.save_connection('wired', '以太网', portal='auto')

    def test_wired_auth_allowlist(self):
        self.assertTrue(auth.supports_auto_login(net.PORTAL))
        self.assertFalse(auth.supports_auto_login(net.WIRED_PORTAL))
        self.assertFalse(auth.supports_auto_login('http://w.seu.edu.cn/'))
        self.assertFalse(auth.supports_auto_login('https://example.org/'))

        for blocked in [
            'http://10.9.10.100/',
            'http://10.9.10.100/a79.htm',
            'http://10.9.10.100:80/drcom/login?test=1',
            'http://10.9.10.100:801/eportal/?c=ACSetting&a=Login',
            'http://10.9.10.100:803/eportal/portal/login',
            'https://10.9.10.100/',
            'http://w.seu.edu.cn/',
            'https://w.seu.edu.cn/logout',
            'https://w.seu.edu.cn.example.org/',
            'https://user:pass@w.seu.edu.cn/',
        ]:
            self.assertFalse(auth.allowed(blocked, wired=True), blocked)
            self.assertFalse(auth.allowed(blocked, wired=True, portal=net.WIRED_PORTAL), blocked)
            self.assertFalse(auth.allowed(blocked, wired=True, portal=net.PORTAL), blocked)
            self.assertFalse(auth.allowed(blocked), blocked)

        # Only verifiable HTTPS w.seu.edu.cn portal is accepted for auto-login
        self.assertTrue(auth.allowed('https://w.seu.edu.cn/', wired=True, portal=net.PORTAL))
        self.assertTrue(auth.allowed('https://w.seu.edu.cn:804/eportal/portal/login', wired=True, portal=net.PORTAL))
        self.assertFalse(auth.allowed('https://w.seu.edu.cn/', wired=True, portal=net.WIRED_PORTAL))
        self.assertFalse(auth.allowed('https://example.org/', wired=True, portal='https://example.org/'))

    def test_http_portal_never_reads_credentials_or_launches_playwright(self):
        # Case 1: portal='auto' on 10.9.* resolves to http://10.9.10.100/
        runtime.save_connection('wired', '以太网', portal='auto')
        self.assertFalse(net.auto_login_supported(wired=True, ip='10.9.200.42'))
        with patch.object(net, 'network', return_value=dict(self.wired_base)), \
                patch.object(auth.credentials, 'read') as cred, \
                patch.object(auth, 'sync_playwright') as pw:
            msg = auth.login('10.9.200.42', adapter='以太网')
            self.assertIn('手动登录', msg)
            cred.assert_not_called()
            pw.assert_not_called()

        # Case 2: explicit portal='wuxi' even on a non-10.9 IP
        runtime.save_connection('wired', '以太网', portal='wuxi')
        nanjing_ip_row = dict(self.wired_base, ip='223.3.100.5', gateway='223.3.100.1')
        self.assertFalse(net.auto_login_supported(wired=True, ip='223.3.100.5'))
        with patch.object(net, 'network', return_value=nanjing_ip_row), \
                patch.object(auth.credentials, 'read') as cred, \
                patch.object(auth, 'sync_playwright') as pw:
            msg = auth.login('223.3.100.5', adapter='以太网')
            self.assertIn('手动登录', msg)
            cred.assert_not_called()
            pw.assert_not_called()

        # Case 3: monitor loop on HTTP portal surfaces offline cleanly without calling login/credentials.read
        runtime.save_connection('wired', '以太网', portal='auto')
        offline = dict(self.wired_base, account='离线', ping='1ms', probes=[1, 1, 1],
                       external='疑似门户/302', campus='200', backup='curl-28')
        offline['state'] = net.classify(offline)
        self.assertFalse(monitor.eligible(offline, offline))
        latest = SimpleNamespace(data=None)
        before = list(monitor.logger.handlers)
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(monitor, 'LOG', Path(folder) / 'diagnosis.jsonl'), \
                patch.object(monitor, 'STATUS', Path(folder) / 'status.json'), \
                patch.object(net, 'sample', side_effect=[dict(offline), dict(offline)]), \
                patch.object(monitor.system, 'wait', side_effect=[False, False, False, True]), \
                patch.object(auth, 'login') as login_mock, \
                patch.object(auth.credentials, 'read') as cred:
            try:
                monitor.monitor(object(), latest, events_since=lambda _: [])
            finally:
                for handler in list(monitor.logger.handlers):
                    if handler not in before:
                        monitor.logger.removeHandler(handler)
                        handler.close()
        self.assertEqual(latest.data['state'], '校园网账号离线')
        login_mock.assert_not_called()
        cred.assert_not_called()
        self.assertFalse(auth.PAUSED.exists())

    def test_wired_dhcp_auto_renew_opt_in_and_cooldown(self):
        recovery = monitor.LinkRecovery()
        stalled_row = dict(self.wired_base, ip='169.254.1.2', ping='无响应',
                           account='未知/curl-28', external='curl-28', campus='curl-28', backup='curl-28')

        # Disabled by default -> never calls renew_wired
        with patch.object(monitor.probes, 'renew_wired') as renew:
            for t in (0, 30, 60, 120):
                recovery.check(stalled_row, t)
            renew.assert_not_called()

        # Enabled -> triggers only after 60s continuous stall, then obeys 300s cooldown
        runtime.save_connection('wired', '以太网', wired_renew=True)
        with patch.object(monitor.probes, 'renew_wired') as renew:
            for t in (0, 20, 40, 59):
                recovery.check(stalled_row, t)
            renew.assert_not_called()
            recovery.check(stalled_row, 60)
            renew.assert_called_once_with('以太网')
            for t in (300, 320, 340, 359):
                recovery.check(stalled_row, t)
            self.assertEqual(renew.call_count, 1)
            recovery.check(stalled_row, 360)
            self.assertEqual(renew.call_count, 2)

        # Working or portal-redirecting link resets stall timer without renewing
        recovery2 = monitor.LinkRecovery()
        with patch.object(monitor.probes, 'renew_wired') as renew:
            for t in (0, 30):
                recovery2.check(stalled_row, t)
            recovery2.check(dict(stalled_row, ip='10.9.200.42', external='疑似门户/302'), 50)
            recovery2.check(stalled_row, 70)
            renew.assert_not_called()

    def test_sample_and_checkup_in_wired_mode(self):
        with patch.object(net, 'network', return_value=dict(self.wired_base)), \
                patch.object(net, 'ping', return_value=('2ms', [2, 2, 2])), \
                patch.object(net, 'account', return_value='在线'), \
                patch.object(net, 'external', return_value='正常'):
            result = net.sample()
            self.assertEqual(result['state'], '正常')
            self.assertEqual(result['adapter'], '以太网')
            self.assertEqual(result['ip'], '10.9.200.42')

        with patch.object(net, 'network', return_value=dict(self.wired_base, ip='')), \
                patch.object(net, 'fetch') as fetch:
            self.assertEqual(net.sample()['state'], '有线已连接，未获取 IPv4')
            fetch.assert_not_called()

        with patch.object(net, 'network', return_value=dict(self.wired_base)), \
                patch.object(net, 'ping', return_value=('无响应', [None] * 3)), \
                patch.object(net, 'account', return_value='未知/curl-28'), \
                patch.object(net, 'external', return_value='curl-28'), \
                patch.object(net, 'fetch', return_value=('curl-28', b'')):
            result = net.sample()
            self.assertEqual(result['state'], '网关及校内探测异常，检查有线链路')
            self.assertEqual(health.problem(result), '网关与校内失联')

        details = dict(self.wired_base, model='Realtek PCIe GbE Family Controller', dhcp='Yes',
                       radio='', rx='1000 Mbps', tx='1000 Mbps', link_speed='1000 Mbps', profile='')
        with patch.object(net, 'network', return_value=details), \
                patch.object(probes, 'settings', return_value=[('DNS 服务器', '172.19.2.1')]), \
                patch.object(net, 'fetch', return_value=('200', b'')) as fetch_mock, \
                patch.object(net, 'account', return_value='在线'), \
                patch.object(net, 'ping', return_value=('1ms', [1, 1, 1])), \
                patch.object(net, 'run', return_value=SimpleNamespace(returncode=0, stdout=b'')):
            short = dict(net.checkup('连接详情'))
            self.assertEqual(short['连接方式'], '有线网络（以太网）')
            self.assertEqual(short['网卡'], 'Realtek PCIe GbE Family Controller')
            self.assertEqual(short['协商速率'], '1000 Mbps')
            self.assertEqual(short['认证入口'], '无锡校区 (10.9.10.100)')
            self.assertNotIn('频段', short)
            full = dict(net.checkup('网络体检'))
            self.assertEqual(full['DNS 服务器'], '172.19.2.1')
            self.assertEqual(full['校园网账号'], '在线')
            self.assertEqual(full['认证页'], '可达')
            probed_urls = [c.args[1] for c in fetch_mock.call_args_list]
            self.assertIn(net.WIRED_PORTAL, probed_urls)
            self.assertNotIn(net.PORTAL, probed_urls)

    def test_monitor_eligible_and_link_recovery_skipped_in_wired_mode(self):
        nanjing_wired = dict(self.wired_base, ip='223.3.100.5', gateway='223.3.100.1')
        offline = dict(nanjing_wired, account='离线', ping='1ms',
                       external='疑似门户/302', campus='200', backup='curl-28')
        offline['state'] = net.classify(offline)
        self.assertEqual(offline['state'], '校园网账号离线')
        self.assertTrue(monitor.eligible(offline, offline))
        self.assertFalse(monitor.eligible(offline, dict(offline, adapter='Ethernet 2')))
        self.assertFalse(monitor.eligible(offline, dict(offline, ip='223.3.100.6')))
        self.assertFalse(monitor.eligible(dict(offline, wifi=net.SSID), offline))
        self.assertFalse(monitor.stalled(dict(offline, ip='')))

        # HTTP Wuxi portal is never eligible for auto-login
        wuxi_offline = dict(offline, ip='10.9.200.42', gateway='10.9.200.254')
        self.assertFalse(monitor.eligible(wuxi_offline, wuxi_offline))
        runtime.save_connection('wired', '以太网', portal='wuxi')
        self.assertFalse(monitor.eligible(offline, offline))
        runtime.save_connection('wired', '以太网', portal='auto')

        recovery = monitor.LinkRecovery()
        recovery.pending = wireless.Wifi('WLAN', '', True, 'SEU-WLAN')
        with patch.object(wireless, 'status') as status, patch.object(wireless, 'change') as change:
            for t in (0, 30, 60, 120):
                recovery.check(dict(self.wired_base, ip='', ping='无响应', account='未知/curl-28',
                                    external='curl-28', campus='curl-28', backup='curl-28'), t)
            status.assert_not_called()
            change.assert_not_called()
            self.assertIsNone(recovery.pending)
            self.assertIsNone(recovery.adapter)

    def test_monitor_loop_skips_wlan_events_in_wired_mode(self):
        sample_row = dict(self.wired_base, state='正常', account='在线', external='正常', ping='1ms', probes=[1, 1, 1])
        latest = SimpleNamespace(data=None)
        before = list(monitor.logger.handlers)
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(monitor, 'LOG', Path(folder) / 'diagnosis.jsonl'), \
                patch.object(monitor, 'STATUS', Path(folder) / 'status.json'), \
                patch.object(net, 'sample', return_value=sample_row), \
                patch.object(monitor.system, 'wait', side_effect=[False, True]):
            try:
                events_called = []
                monitor.monitor(object(), latest, events_since=lambda since: events_called.append(since) or [])
                self.assertEqual(events_called, [])
                self.assertEqual(latest.data['adapter'], '以太网')
                self.assertEqual(latest.data['mode'], 'wired')
            finally:
                for handler in list(monitor.logger.handlers):
                    if handler not in before:
                        monitor.logger.removeHandler(handler)
                        handler.close()

    def test_monitor_loop_uses_dynamic_poll_interval_and_fast_offline_retry(self):
        online = dict(self.wired_base, state='正常', account='在线', external='正常', ping='1ms', probes=[1, 1, 1])
        offline = dict(self.wired_base, state='校园网账号离线', account='离线', external='疑似门户/302', ping='1ms', probes=[1, 1, 1])
        latest = SimpleNamespace(data=None)
        delays = []
        samples = [online, online, online, offline]
        intervals = [10, 30, 60, 60]
        step = {'n': 0}

        def next_sample():
            i = step['n']
            runtime.save_connection('wired', '以太网', interval=intervals[i])
            step['n'] += 1
            return dict(samples[i])

        def fake_wait(stop, seconds=0):
            if seconds:
                delays.append(seconds)
                return len(delays) >= len(samples)
            return False

        before = list(monitor.logger.handlers)
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(monitor, 'LOG', Path(folder) / 'diagnosis.jsonl'), \
                patch.object(monitor, 'STATUS', Path(folder) / 'status.json'), \
                patch.object(net, 'sample', side_effect=next_sample), \
                patch.object(monitor.system, 'wait', side_effect=fake_wait):
            try:
                monitor.monitor(object(), latest, events_since=lambda _: [])
            finally:
                for handler in list(monitor.logger.handlers):
                    if handler not in before:
                        monitor.logger.removeHandler(handler)
                        handler.close()
        self.assertEqual(delays, [10, 30, 60, 4])

    def test_dynamic_stale_threshold_at_60s_interval(self):
        runtime.save_connection('wired', '以太网', interval=60)
        now = datetime.now()
        row = dict(self.wired_base, state='正常', ping='2ms', account='在线',
                   external='正常', time=now.isoformat(), ts=now.timestamp(), probes=[2, 2, 2])
        self.assertEqual(tooltip.describe(row, now + timedelta(seconds=70)), '有线校园网 · 正常')
        self.assertIn('采样超时', tooltip.describe(row, now + timedelta(seconds=136)))

        t = now.timestamp()
        bad = dict(row, ts=t - 60, external='curl-28', probes=[320, 320, 320])
        good = dict(row, ts=t, external='正常', probes=[2, 2, 2])
        combined = health.combine([bad, good], [], t)
        self.assertEqual(combined[-1]['count'], 6)
        self.assertEqual(health.daily_summary(combined, t - 120)[1:], (60, 60))

    def test_wired_auth_login_checks_ip_and_adapter(self):
        submitted = []
        original = Route.fulfill
        nanjing_wired = dict(self.wired_base, ip='223.3.100.5', gateway='223.3.100.1')

        def fetch(route, **kwargs):
            if route.request.url == net.PORTAL:
                return SimpleNamespace(status=200)
            submitted.append((route.request.url, kwargs['max_redirects']))
            return SimpleNamespace(status=302)

        def serve(route, **kwargs):
            return original(route, content_type='text/html', body='''
                <script>function ee(){}</script>
                <input type=hidden name=DDDDD><input type=text name=DDDDD>
                <input type=password name=upass><input type=submit name=0MKKey value="登录"
                onclick="event.preventDefault(); fetch('https://w.seu.edu.cn:804/eportal/portal/login?v=1'); fetch('https://w.seu.edu.cn:804/eportal/portal/login?dup=1')">''')

        with patch.object(Route, 'fetch', fetch), patch.object(Route, 'fulfill', serve), \
                patch.object(net, 'network', return_value=nanjing_wired), \
                patch.object(net, 'account', side_effect=['离线', '在线']), \
                patch.object(auth.credentials, 'read', return_value=('test', 'test')) as cred:
            self.assertEqual(auth.login('223.3.100.5', adapter='Ethernet 2'), '状态变化，取消登录')
            self.assertEqual(auth.login('223.3.100.99', adapter='以太网'), '状态变化，取消登录')
            cred.assert_not_called()
            self.assertEqual(auth.login('223.3.100.5', adapter='以太网'), '校方已确认在线')
        self.assertEqual(submitted, [('https://w.seu.edu.cn:804/eportal/portal/login?v=1', 0)])

    def test_wired_https_auth_waits_for_async_ee_on_f1_form(self):
        submitted = []
        original = Route.fulfill
        nanjing_wired = dict(self.wired_base, ip='223.3.100.5', gateway='223.3.100.1')

        def fetch(route, **kwargs):
            url = route.request.url
            if url == net.PORTAL:
                return SimpleNamespace(status=200)
            submitted.append((url, kwargs['max_redirects']))
            return SimpleNamespace(status=302)

        def serve(route, **kwargs):
            return original(route, content_type='text/html', body='''
                <form name="f1" method="post" action="" onsubmit="return ee(1)">
                    <input type=text name=DDDDD>
                    <input type=password name=upass>
                    <input type=submit name=0MKKey value="登录">
                </form>
                <script>
                    setTimeout(function() {
                        window.ee = function() {
                            fetch('https://w.seu.edu.cn:804/eportal/portal/login?v=1');
                            return false;
                        };
                    }, 150);
                </script>''')

        with patch.object(Route, 'fetch', fetch), patch.object(Route, 'fulfill', serve), \
                patch.object(net, 'network', return_value=nanjing_wired), \
                patch.object(net, 'account', side_effect=['离线', '在线']), \
                patch.object(auth.credentials, 'read', return_value=('test', 'test')):
            self.assertEqual(auth.login('223.3.100.5', adapter='以太网'), '校方已确认在线')
        self.assertEqual(submitted, [('https://w.seu.edu.cn:804/eportal/portal/login?v=1', 0)])

    @windows
    def test_windows_spec_bundles_win32timezone_for_credread(self):
        spec = (Path(__file__).resolve().parents[1] / 'scripts' / 'NaiBox.spec').read_text(encoding='utf-8')
        self.assertIn('win32timezone', spec)
        self.assertTrue(hasattr(auth.credentials, 'win32timezone'))

    def test_tooltip_and_health_wired_descriptions(self):
        now = datetime.now()
        self.assertEqual(tooltip.describe(None, now), '有线校园网 · 正在检测')
        row = dict(self.wired_base, state='正常', ping='2ms', account='在线',
                   external='正常', time=now.isoformat(), ts=now.timestamp(), probes=[2, 2, 2])
        self.assertEqual(tooltip.describe(row, now), '有线校园网 · 正常')
        details = tooltip.describe(row, now, details=True)
        self.assertIn('网卡 以太网    网关 2 ms', details)
        self.assertIn('认证 在线', details)
        rows = health.combine([dict(row, ts=NOW - 10), dict(row, ts=NOW)], [], NOW)
        self.assertIn('有线 以太网', health.describe(rows[-1])[1])
        self.assertEqual(health.problem({'state': '未连接有线网络'}), '未连接校园网')


class WiredDashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyleSheet(dashboard.STYLE)

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.temp = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.object(runtime, 'CONNECTION', self.temp / 'connection.json'))
        self.stack.enter_context(patch.object(runtime, 'WIRED_SUPPORTED', True))
        self.stack.enter_context(patch.object(probes, 'WIRED_SUPPORTED', True))
        self.stack.enter_context(patch.object(dashboard.Reader, 'start'))
        self.stack.enter_context(patch.object(dashboard.WirelessTask, 'start'))
        self.stack.enter_context(patch.object(dashboard.WiredTask, 'start'))
        self.running = self.stack.enter_context(patch.object(monitor, 'running', return_value=True))
        self.stack.enter_context(patch.object(dashboard, 'QSettings', return_value=QSettings(
            str(self.temp / 'settings.ini'), QSettings.IniFormat)))
        for module, name in [(monitor, 'LOG'), (monitor, 'STATUS'), (campus, 'PROFILE'), (dashboard.auth, 'ENABLED')]:
            self.stack.enter_context(patch.object(module, name, self.temp / name))
        self.w = dashboard.Dashboard()
        self.addCleanup(self.w.close)
        self.w.setAttribute(Qt.WA_DontShowOnScreen)
        self.w.show()
        self.w.timer.stop()

    def test_quickstart_and_settings_switch_wired_and_wifi(self):
        w = self.w
        g = w.guide
        g.initialize()
        self.assertTrue(g.isVisible())
        self.assertEqual(w.conn_mode, 'wifi')
        self.assertEqual(w.net_title.text(), net.SSID)
        self.assertTrue(w.connect_btn.isVisible())
        self.assertTrue(w.auto_wifi.isVisible())
        self.assertTrue(w.adapter_row.isHidden())
        self.assertTrue(g.adapter_box.isHidden())

        # Switch to wired from QuickStart Step 1
        g.mode_tabs.setCurrentIndex(1)
        self.assertEqual(w.conn_mode, 'wired')
        self.assertEqual(runtime.connection_mode(), 'wired')
        self.assertEqual(w.mode_picker.currentIndex(), 1)
        self.assertEqual(w.net_title.text(), '有线校园网')
        self.assertTrue(w.connect_btn.isHidden())
        self.assertTrue(w.auto_wifi.isHidden())
        self.assertTrue(w.strength.isHidden())
        self.assertTrue(g.connect_btn.isHidden())
        self.assertTrue(g.reconnect.isHidden())
        self.assertTrue(g.adapter_box.isVisible())

        # Deliver wired probe result -> auto-selects active physical Ethernet adapter and shows link speed
        wired_info = dict(mode='wired', wifi=WIRED, adapter='以太网', ip='10.9.200.42',
                          gateway='10.9.200.254', model='Realtek PCIe GbE Family Controller', link_speed='1000 Mbps')
        with patch.object(quickstart.AccountProbe, 'start'):
            w.wired_result(wired_info, ['以太网', 'Ethernet 2'], '')
        self.assertEqual(w.conn_adapter, '以太网')
        self.assertEqual(runtime.wired_adapter(), '以太网')
        self.assertEqual(w.adapter_picker.currentText(), '以太网')
        self.assertEqual(g.adapter_picker.currentText(), '以太网')
        self.assertIn('以太网', w.signal.text())
        self.assertEqual(w.channel.text(), '1000 Mbps  ›')
        self.assertIn('Realtek PCIe GbE Family Controller', w.channel.toolTip())

        # Logout menu item and manual portal open wired portal in wired mode
        with patch.object(dashboard.Popup, 'open_at_button', autospec=True) as opened:
            w.more_menu()
            menu = opened.call_args.args[0]
            logout = next(a for a in menu.actions() if '注销校园网' in a.text())
            self.assertTrue(logout.isEnabled())
        self.assertTrue(w.portal.isEnabled())
        with patch.object(dashboard.webbrowser, 'open') as browser:
            w.portal.click()
            g.portal.click()
            self.assertEqual([c.args[0] for c in browser.call_args_list], [net.WIRED_PORTAL, net.WIRED_PORTAL])
        with patch.object(dashboard.QMessageBox, 'question', return_value=dashboard.QMessageBox.Yes), \
                patch.object(dashboard.webbrowser, 'open') as browser:
            w.logout()
            browser.assert_called_once_with(net.WIRED_PORTAL)

        # Speed counters work for wired Ethernet adapter
        with patch.object(net, 'octets', side_effect=[(100, 200), (2000100, 1000200)]) as octets_mock, \
                patch.object(time, 'time', side_effect=[NOW - 1, NOW]):
            w.speed_tick()
            w.speed_tick()
            self.assertEqual(octets_mock.call_args.args, ('以太网',))
            self.assertEqual(w.rates[-1]['metrics'][3:], [2.0, 1.0])

        # QuickStart reaches 4/4 in wired mode without requiring Wi-Fi auto-reconnect
        dashboard.auth.ENABLED.touch()
        w.refresh()
        wired_sample = dict(wired_info, ts=time.time(), state='正常', account='在线',
                            external='正常', ping='1ms', probes=[1, 1, 1])
        w.update_data(health.combine([wired_sample], [], time.time()), [], '')
        self.assertEqual(g.progress.text(), '已完成 4/4')
        self.assertTrue(g.success.isVisible())

        # Adapter picker in QuickStart updates Settings & persisted config
        g.adapter_picker.setCurrentIndex(g.adapter_picker.findText('Ethernet 2'))
        self.assertEqual(w.conn_adapter, 'Ethernet 2')
        self.assertEqual(runtime.wired_adapter(), 'Ethernet 2')
        self.assertEqual(w.adapter_picker.currentText(), 'Ethernet 2')

        # Wired home hint and QuickStart wording distinguish HTTP manual-only vs HTTPS auto-login
        self.assertTrue(w.wired_auth_hint.isVisible())
        self.assertIn('HTTP', w.wired_auth_hint.text())
        self.assertIn('手动', w.wired_auth_hint.text())
        self.assertIn('HTTP', g.steps[3][1].text())
        self.assertIn('手动', g.steps[3][1].text())
        w.portal_picker.setCurrentIndex(1)  # Nanjing HTTPS
        self.assertIn('自动认证', w.wired_auth_hint.text())
        self.assertIn('定时断网', g.steps[3][1].text())
        w.portal_picker.setCurrentIndex(0)  # Back to auto

        # Settings polling interval persists and scales live stale threshold dynamically
        w.navigate(3)
        self.assertEqual(w.interval_picker.currentText(), '10 秒')
        w.interval_picker.setCurrentIndex(2)
        self.assertEqual(w.conn_interval, 60)
        self.assertEqual(runtime.poll_interval(), 60)
        w.adapter_picker.setCurrentIndex(w.adapter_picker.findText('以太网'))
        with patch.object(quickstart.AccountProbe, 'start'):
            w.wired_result(wired_info, ['以太网', 'Ethernet 2'], '')
        w.navigate(0)
        aged_ts = time.time() - 70
        w.changed_at = aged_ts - 5
        aged_sample = dict(wired_info, ts=aged_ts, state='正常', account='在线',
                           external='正常', ping='1ms', probes=[1, 1, 1])
        w.update_data(health.combine([aged_sample], [], time.time()), [], '')
        self.assertIn('更新于', w.stamp.text())
        self.assertNotEqual(w.stamp.text(), '采样超时')
        too_old = dict(wired_info, ts=time.time() - 140, state='正常', account='在线',
                       external='正常', ping='1ms', probes=[1, 1, 1])
        w.changed_at = too_old['ts'] - 5
        w.update_data(health.combine([too_old], [], time.time()), [], '')
        self.assertEqual(w.stamp.text(), '采样超时')

        # Settings portal picker & DHCP auto-renew toggle persist cleanly and stay hidden in Wi-Fi mode
        w.navigate(3)
        self.assertTrue(w.portal_row.isVisible())
        self.assertTrue(w.renew_row.isVisible())
        self.assertEqual(w.portal_picker.currentText(), '自动识别')
        self.assertFalse(w.renew_switch.isChecked())
        w.portal_picker.setCurrentIndex(1)
        self.assertEqual(runtime.wired_portal(), 'nanjing')
        self.assertEqual(w.current_portal(), net.PORTAL)
        w.portal_picker.setCurrentIndex(2)
        self.assertEqual(runtime.wired_portal(), 'wuxi')
        self.assertEqual(w.current_portal(), net.WIRED_PORTAL)
        w.portal_picker.setCurrentIndex(0)
        self.assertEqual(runtime.wired_portal(), 'auto')
        w.renew_switch.click()
        self.assertTrue(w.conn_renew)
        self.assertTrue(runtime.wired_renew())

        # Switch back to Wi-Fi from Settings
        w.navigate(3)
        self.assertTrue(w.adapter_row.isVisible())
        w.mode_picker.setCurrentIndex(0)
        self.assertEqual(w.conn_mode, 'wifi')
        self.assertEqual(runtime.connection_mode(), 'wifi')
        self.assertEqual(runtime.poll_interval(), 60)
        self.assertTrue(runtime.wired_renew())
        self.assertEqual(w.net_title.text(), net.SSID)
        self.assertTrue(w.wired_auth_hint.isHidden())
        self.assertTrue(w.adapter_row.isHidden())
        self.assertTrue(w.portal_row.isHidden())
        self.assertTrue(w.renew_row.isHidden())
        self.assertEqual(g.mode_tabs.currentIndex(), 0)

    def test_unsupported_backend_hides_wired_controls_and_falls_back_to_wifi(self):
        (self.temp / 'connection.json').write_text(
            json.dumps({'mode': 'wired', 'adapter': 'eth0', 'interval': 30, 'portal': 'wuxi', 'wired_renew': True}),
            encoding='utf-8',
        )
        with patch.object(runtime, 'WIRED_SUPPORTED', False), \
                patch.object(probes, 'WIRED_SUPPORTED', False):
            w = dashboard.Dashboard()
            self.addCleanup(w.close)
            w.setAttribute(Qt.WA_DontShowOnScreen)
            w.show()
            w.timer.stop()
            w.guide.initialize()
            self.assertEqual(w.conn_mode, 'wifi')
            self.assertEqual(w.conn_adapter, '')
            self.assertEqual(w.net_title.text(), net.SSID)
            self.assertTrue(w.guide.mode_tabs.isHidden())
            self.assertTrue(w.guide.adapter_box.isHidden())
            w.navigate(3)
            self.assertTrue(w.mode_row.isHidden())
            self.assertFalse(w.mode_picker.isVisible())
            self.assertTrue(w.adapter_row.isHidden())
            self.assertTrue(w.portal_row.isHidden())
            self.assertTrue(w.renew_row.isHidden())
            with patch.object(w, 'request_wired') as req:
                w.set_connection_mode('wired', 'eth0')
                req.assert_not_called()
            self.assertEqual(w.conn_mode, 'wifi')

    def test_delayed_wired_probe_does_not_overwrite_wifi_switch(self):
        w = self.w
        g = w.guide
        g.initialize()
        self.assertEqual(w.conn_mode, 'wifi')

        # Switch to wired -> starts async WiredTask with req_id = 1
        g.mode_tabs.setCurrentIndex(1)
        self.assertEqual(w.conn_mode, 'wired')
        self.assertTrue(w.wired_busy)
        first_req = w.wired_task.req_id
        self.assertEqual(first_req, w._conn_req_id)

        # User switches back to wifi before async wired probe completes
        g.mode_tabs.setCurrentIndex(0)
        self.assertEqual(w.conn_mode, 'wifi')
        self.assertEqual(runtime.connection_mode(), 'wifi')
        self.assertGreater(w._conn_req_id, first_req)

        # Deliver the delayed probe callback from the superseded wired request
        wired_info = dict(mode='wired', wifi=WIRED, adapter='以太网', ip='223.3.100.5',
                          gateway='223.3.100.1', model='Realtek PCIe GbE Family Controller', link_speed='1000 Mbps')
        w.wired_task.result = (wired_info, ['以太网', 'Ethernet 2'], '')
        with patch.object(runtime, 'save_connection', wraps=runtime.save_connection) as save_spy:
            w.wired_finished()
            save_spy.assert_not_called()

        self.assertEqual(w.conn_mode, 'wifi')
        self.assertEqual(runtime.connection_mode(), 'wifi')
        self.assertEqual(w.conn_adapter, '')
        self.assertEqual(runtime.wired_adapter(), '')
        self.assertIsNone(w.wired)
        self.assertFalse(w.wired_busy)
        self.assertEqual(w.net_title.text(), net.SSID)
        self.assertEqual(w.mode_picker.currentIndex(), 0)
        self.assertEqual(g.mode_tabs.currentIndex(), 0)

        # Also verify wired -> wifi -> wired while a probe is in flight discards stale probe and starts a fresh one
        g.mode_tabs.setCurrentIndex(1)
        req_a = w.wired_task.req_id
        g.mode_tabs.setCurrentIndex(0)
        g.mode_tabs.setCurrentIndex(1)
        req_b = w._conn_req_id
        self.assertGreater(req_b, req_a)
        w.wired_task.result = (wired_info, ['以太网'], '')
        with patch.object(runtime, 'save_connection', wraps=runtime.save_connection) as save_spy:
            w.wired_finished()
            save_spy.assert_not_called()
        self.assertTrue(w.wired_busy)
        self.assertEqual(w.wired_task.req_id, req_b)


@windows
class WiredTrayTests(unittest.TestCase):
    def test_tray_popup_exit_signals_stop_event(self):
        from windows import tray

        stop = object()
        appended = []
        with patch.object(tray.gui, 'CreatePopupMenu', return_value=101), \
                patch.object(tray.gui, 'AppendMenu', side_effect=lambda *args: appended.append(args)), \
                patch.object(tray.gui, 'SetMenuDefaultItem'), \
                patch.object(tray, 'foreground'), \
                patch.object(tray.gui, 'GetCursorPos', return_value=(10, 20)), \
                patch.object(tray.gui, 'TrackPopupMenu', return_value=3), \
                patch.object(tray.gui, 'PostMessage') as post, \
                patch.object(tray.gui, 'DestroyMenu') as destroy, \
                patch.object(tray, 'open_panel') as reopen, \
                patch.object(tray.subprocess, 'Popen') as popen, \
                patch.object(tray.win32event, 'SetEvent') as set_event:
            tray.popup(202, '有线校园网 · 正常\n认证 在线', Path('diagnosis.jsonl'), stop)

        self.assertIn((101, tray.c.MF_SEPARATOR, 0, ''), appended[-2:-1])
        self.assertEqual(appended[-1], (101, tray.c.MF_STRING, 3, '停止监测并退出'))
        set_event.assert_called_once_with(stop)
        reopen.assert_not_called()
        popen.assert_not_called()
        post.assert_called_once_with(202, tray.c.WM_NULL, 0, 0)
        destroy.assert_called_once_with(101)

    def test_tray_popup_cancel_does_not_signal_stop(self):
        from windows import tray

        with patch.object(tray.gui, 'CreatePopupMenu', return_value=101), \
                patch.object(tray.gui, 'AppendMenu'), \
                patch.object(tray.gui, 'SetMenuDefaultItem'), \
                patch.object(tray, 'foreground'), \
                patch.object(tray.gui, 'GetCursorPos', return_value=(10, 20)), \
                patch.object(tray.gui, 'TrackPopupMenu', return_value=0), \
                patch.object(tray.gui, 'PostMessage'), \
                patch.object(tray.gui, 'DestroyMenu'), \
                patch.object(tray.win32event, 'SetEvent') as set_event:
            tray.popup(202, '有线校园网 · 正常', Path('diagnosis.jsonl'), object())
        set_event.assert_not_called()


if __name__ == '__main__':
    unittest.main()
