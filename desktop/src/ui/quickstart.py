"""Four live setup steps on the network page."""
import time
from ipaddress import IPv4Address

from PySide6.QtCore import Qt, QThread, QTimer
from PySide6.QtWidgets import QFrame

from common import auth, campus, diagnose, monitor
from runtime import FROZEN, WINDOWS
from ui.widgets import GREEN, INK, MUTED, box, button, icon, label, row, rule


class AccountProbe(QThread):
    def run(self):
        self.result = '未知'
        try:
            net = diagnose.network()
            if net.get('adapter') == self.key[0] and net['wifi'] == diagnose.SSID:
                ip = str(IPv4Address(net['ip']))
                self.result = diagnose.account(ip).split('/')[0]
        except (OSError, RuntimeError, ValueError):
            pass


class QuickStart(QFrame):
    def __init__(self, home):
        super().__init__()
        self.home = home
        self.manual = self.setting_auth = False
        self.probe = AccountProbe(self)
        self.probe.finished.connect(self.checked)
        self.probe_key = None
        self.finish = QTimer(self, singleShot=True, interval=3000)
        self.finish.timeout.connect(self.dismiss)
        self.hide()
        self.setObjectName('card')
        body = box(self,margin=14,gap=8)
        self.progress = label('',12,MUTED)
        dismiss = button('×',self.dismiss,'activity')
        dismiss.setFixedSize(24,24)
        dismiss.setAccessibleName('关闭快速上手')
        dismiss.setToolTip('关闭后可从设置中重新打开')
        row(body,label('快速上手',14,INK,True),self.progress,None,dismiss)

        self.connect_btn = button('Wi-Fi 设置 ↗',home.connect_btn.click)
        self.portal = button('手动认证 ↗',home.portal.click)
        self.watch = button('开启监测',lambda:home.toggle_monitor(start_only=True))
        self.reconnect = button('开启自动重连',home.auto_wifi.click)
        self.login = button('设置自动认证',self.enable_auth)
        self.tick = icon('选中','white').pixmap(14,14)
        self.steps = []
        for title,actions in [('连接校园网',[self.connect_btn]), ('完成校园网认证',[self.portal]),
                              ('开启后台监测',[self.watch]), ('开启自动重连与认证',[self.reconnect,self.login])]:
            if self.steps:
                rule(body)
            line = box(horizontal=True,gap=9)
            body.addLayout(line)
            mark = label()
            mark.setFixedSize(18,18)
            mark.setAlignment(Qt.AlignCenter)
            line.addWidget(mark,0,Qt.AlignTop)
            content = box(gap=3)
            line.addLayout(content,1)
            content.addWidget(label(title,13,INK,True))
            hint = label('',12,MUTED,wrap=True)
            content.addWidget(hint)
            if not WINDOWS and self.login in actions:
                install = ('在解压目录运行\n./setup.sh' if FROZEN else
                           '在虚拟环境中运行\npython -m playwright install --no-shell chromium')
                note = label('自动认证和账户查询需要 Chrome 或 Chromium。若未安装或无法启动，请先手动认证联网，再'
                             + install, 12, MUTED, wrap=True)
                note.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
                content.addWidget(note)
            row(content,*actions,None,gap=14)
            self.steps.append((mark,hint))
        self.success = label('全部设置完成！',13,GREEN,True)
        self.success.setAlignment(Qt.AlignCenter)
        body.addWidget(self.success)

    def initialize(self):
        prefs = self.home.prefs
        if not prefs.contains('quickStart'):
            # Older versions have no first-run flag. Decide before this session creates any data.
            previous = prefs.allKeys() or any(p.exists() for p in (
                monitor.LOG, monitor.STATUS, auth.ENABLED, auth.ENABLED.with_suffix('.disabled'), campus.PROFILE))
            prefs.setValue('quickStart','hidden' if previous else 'active')
        if prefs.value('quickStart') == 'active':
            self.show_home()

    def reopen(self):
        self.manual = True
        self.finish.stop()
        self.show_home()

    def show_home(self):
        self.home.navigate(0)
        self.show()
        self.home.show_status()
        self.home.pages.currentWidget().verticalScrollBar().setValue(0)

    def dismiss(self):
        self.finish.stop()
        self.probe_key = None
        self.home.prefs.setValue('quickStart','hidden')
        self.hide()
        self.home.show_status()

    def enable_auth(self):
        self.home.auto_auth.click()
        self.setting_auth = self.home.pages.currentIndex() == 3

    def checked(self):
        if self.probe_key == self.probe.key:
            self.account = self.probe.result
            self.checked_at = time.monotonic()
            self.home.show_status()

    def account_status(self, connected, account):
        w = self.home
        # Never apply an old probe after switching adapters, reconnecting or receiving a live sample.
        key = (w.wifi[0],w.changed_at) if connected and account == '—' else None
        if self.probe_key != key:
            self.probe_key = key
            self.account = '—'
            self.checked_at = 0
        if not key:
            return account
        age = time.monotonic()-self.checked_at
        interval = 10 if self.account == '在线' else 5
        if w.pages.currentIndex() == 0 and age >= interval and not self.probe.isRunning():
            self.probe.key = key
            self.probe.start()
        return self.account if age <= 45 else '—'

    def sync_wifi(self):
        w = self.home
        self.connect_btn.setEnabled(w.connect_btn.isEnabled())
        self.reconnect.setEnabled(w.auto_wifi.isEnabled())

    def refresh(self, account):
        w = self.home
        connected = bool(w.wifi and w.wifi[1] == diagnose.SSID)
        account = self.account_status(connected,account)
        auto = bool(w.wifi and w.wifi[2])
        login = w.auto_auth.isChecked()
        self.sync_wifi()
        self.watch.setEnabled(w.toggle.isEnabled())
        self.connect_btn.setText(w.connect_btn.text())
        self.login.setText('开启自动认证' if w.remove.isEnabled() else '设置自动认证')
        first = '选择「连接」接入 SEU-WLAN。'
        if w.wifi_unknown:
            first = '无线状态未知，请检查系统的 Wi-Fi 设置。'
        elif not w.wifi:
            first = '正在检测无线连接…'
        elif w.wifi[2] is None:
            first = '请在系统中开启 Wi-Fi 并连接 SEU-WLAN。'
        hints = [
            '已连接 SEU-WLAN' if connected else first,
            '校园网账号已在线' if account == '在线' else '使用校园网账号登录学校认证页面。',
            '关闭窗口后仍会监测，点击托盘图标可重新打开。' if w.running else '持续记录网络质量，关闭窗口后仍会运行。',
            'Wi-Fi 断开时自动重连，账号掉线后自动登录。',
        ]
        if not WINDOWS and account != '在线':
            hints[1] = '点击「手动认证」，用系统默认浏览器登录校园网。'
        if auto and login:
            hints[3] = '自动重连与认证已开启。'
        elif auto:
            hints[3] = '自动重连已开启。开启自动认证后，账号掉线时可自动登录。'
        elif login and not w.auto_wifi.isEnabled():
            hints[3] = '自动认证已开启。请先在系统中连接一次 SEU-WLAN，再开启自动重连。'
        elif login:
            hints[3] = '自动认证已开启。开启自动重连后，Wi-Fi 断开时可自动连接。'
        if login and w.pause.text():
            hints[3] += '自动认证状态为「' + w.pause.text() + '」。'
        done = [connected, connected and account == '在线', w.running, auto and login]
        count = sum(done)
        self.progress.setText(f'已完成 {count}/4')
        for i,(mark,hint) in enumerate(self.steps):
            if done[i]:
                mark.setStyleSheet(f'background:{GREEN};border-radius:9px;')
                mark.setPixmap(self.tick)
            else:
                mark.setStyleSheet(f'color:{MUTED};border:1px solid #a1a8b3;border-radius:9px;font-size:12px;')
                mark.setText(str(i+1))
            hint.setText(hints[i])
        primary = True
        for action,complete in [(self.connect_btn,connected),(self.portal,done[1]),(self.watch,w.running),
                                (self.reconnect,auto),(self.login,login)]:
            action.setVisible(not complete)
            if complete:
                continue
            style = 'primary' if primary and action.isEnabled() else 'link'
            if style == 'primary':
                primary = False
            if action.objectName() != style:
                action.setObjectName(style)
                action.style().polish(action)
                action.updateGeometry()
        self.success.setVisible(count == 4)
        if count < 4:
            self.finish.stop()
        elif not self.manual and not self.finish.isActive():
            w.prefs.setValue('quickStart','hidden')
            self.finish.start()
        return account
