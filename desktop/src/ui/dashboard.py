"""SEU-WLAN desktop control panel."""
import hashlib
from collections import deque
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from html import escape
from pathlib import Path
from statistics import median
import sys
import time
import webbrowser

from PySide6.QtCore import Qt, QTimer, QThread, Signal, QSettings
from PySide6.QtGui import QIcon, QPalette, QColor, QCursor
from PySide6.QtWidgets import (QApplication, QFrame, QLabel, QLineEdit, QToolTip, QListWidgetItem,
                               QInputDialog, QDialog, QFileDialog,
                               QListWidget, QMessageBox, QScrollArea, QStackedWidget, QWidget, QProgressBar, QSizePolicy)

from backend import system, tray, wireless
from common import auth, campus, diagnose, health, monitor
from ui.quickstart import QuickStart
import runtime
from runtime import VERSION, WINDOWS
from ui.widgets import (Replay, Trend, Switch, DailyBars, Picker, Popup, Segments, GREEN, BLUE, MUTED, INK, COLORS, STYLE, NUMBER_FONT, TEXT_FONTS,
                     box, button, card, clock, label, row, rule, nav_button, symbol, icon)

REPOSITORY = 'https://github.com/klay7w/NaiBox'
DAYS = (7, 14, 30)
DAY_LABELS = [f'近 {day} 天' for day in DAYS]
DOT = '●' if WINDOWS else '•'


def start():
    if not monitor.running():
        system.start()


def since(days):
    if days == 1:
        return datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return time.time()-days*health.DAY


def duration(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    if minutes >= 60:
        return f'{minutes//60} 小时 {minutes%60} 分'
    return f'{minutes} 分 {seconds} 秒' if minutes else f'{seconds} 秒'


class Reader(QThread):
    ready = Signal(object, object, str)

    def __init__(self):
        super().__init__()
        self.history = health.History(monitor.LOG)
        self.wifi = []
        self.checked = 0
        self.warning = ''
        self.key = None

    def run(self):
        now = time.time()
        if runtime.connection_mode() == 'wired':
            self.wifi = []
            self.warning = ''
            self.checked = now
        elif now-self.checked >= 60:
            try:
                self.wifi = diagnose.wlan_events(now-30*health.DAY)
                self.warning = ''
            except system.EventError:
                self.warning = '系统事件不可用，仅显示助手记录'
            self.checked = now
        try:
            logs = self.history.read(now)
            warning = self.warning
        except OSError:
            logs = []
            warning = '等待本机诊断日志'
        key = (len(logs), self.history.offset, self.checked, warning, self.history.key)
        if key == self.key:
            return
        self.key = key
        records = health.combine([r.copy() for r in logs], self.wifi, now)
        self.ready.emit(records, health.incidents(records), warning)


class WirelessTask(QThread):
    def run(self):
        try:
            data = wireless.change(self.action, self.expected) if self.action else wireless.status()
            self.result = data, data.error
        except (RuntimeError, OSError) as error:
            self.result = None, str(error)


class WiredTask(QThread):
    def __init__(self):
        super().__init__()
        self.adapter = ''
        self.req_id = 0
        self.result = (None, [], '')

    def run(self):
        try:
            adapters = diagnose.wired_adapters()
            data = diagnose.network(details=True, mode='wired', adapter=self.adapter)
            self.result = data, adapters, ''
        except (RuntimeError, OSError, TypeError) as error:
            self.result = None, [], str(error)


class Check(QThread):
    result = Signal(object)

    def run(self):
        try:
            self.result.emit(diagnose.checkup(self.title))
        except (RuntimeError,OSError):
            self.result.emit([('检测失败','无法读取网络配置')])


def number(text='—', size=20):
    w = label(text)
    if not WINDOWS:
        # Keep numeric rows at the Segoe UI line height even with shorter Linux fonts.
        w.setMinimumHeight(round(size * 1.35))
    w.setStyleSheet(f"font:600 {size}px '{NUMBER_FONT}', {TEXT_FONTS}; color:{INK};")
    return w


def columns(layout, names):
    boxes = box(horizontal=True, gap=6)
    result = []
    for name in names:
        column = box(gap=1)
        column.addWidget(label(name,12,MUTED))
        value = number(size=18)
        column.addWidget(value)
        result.append(value)
        boxes.addLayout(column,1)
    layout.addLayout(boxes)
    return result


class AccessPointList(QListWidget):
    def __init__(self):
        super().__init__()
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def add_record(self,template,*names):
        item = QListWidgetItem(self)
        item.setData(Qt.UserRole+2,(template,names))
        item.setData(Qt.AccessibleTextRole,template.format(*names))
        self.fit_names(item)
        return item

    def fit_names(self,item):
        template,names = item.data(Qt.UserRole+2)
        fm = self.fontMetrics()
        # Allow for the item padding and Qt's text margins.
        space = max(0,self.viewport().width()-22-fm.horizontalAdvance(template.replace('{}','')))
        limit = space
        if len(names)==2:
            limit -= min(space//2,*(fm.horizontalAdvance(name) for name in names))
        short = [fm.elidedText(name,Qt.ElideMiddle,limit) for name in names]
        if len(names)==2 and short[0]==short[1] and names[0]!=names[1]:
            # Keep the part that distinguishes two locations with a shared prefix.
            start = next((i for i,(a,b) in enumerate(zip(*names)) if a!=b),min(map(len,names)))
            short = [fm.elidedText('…'+name[start:],Qt.ElideRight,limit) for name in names]
        item.setText(template.format(*short))
        item.setToolTip(escape(' → '.join(names)) if short!=list(names) else '')

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if event.size().width()!=event.oldSize().width():
            for i in range(self.count()):
                self.fit_names(self.item(i))


class AccountList(QListWidget):
    def show_message(self,text):
        self.clear()
        self.addItem(text)
        self.setFixedHeight(self.sizeHintForRow(0))
        self.parentWidget().setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Maximum)
        self.show()

    def show_rows(self):
        self.setMinimumHeight(160)
        self.setMaximumHeight(self.window().maximumHeight())
        self.parentWidget().setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Expanding)
        self.show()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        # Qt can retain the old item widget widths when the viewport shrinks.
        if event.size().width() < event.oldSize().width():
            QTimer.singleShot(0,self.updateEditorGeometries)


class DeviceName(QLabel):
    def __init__(self,name,item):
        super().__init__()
        self.name,self.item = name,item
        self.setTextFormat(Qt.PlainText)
        self.setStyleSheet('font-weight:600;')
        self.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)

    def resizeEvent(self,event):
        text = self.fontMetrics().elidedText(self.name,Qt.ElideRight,self.width())
        self.setText(text)
        self.item.setToolTip(escape(self.name) if text!=self.name else '')


def account_row(listing,title,subtitle,value,detail,accent=INK,glyph=None):
    item = QListWidgetItem(listing)
    item.setData(Qt.AccessibleTextRole,' '.join([title,subtitle,value,detail]))
    pane = QWidget()
    pane.setAttribute(Qt.WA_TransparentForMouseEvents)
    layout = box(pane,horizontal=True,gap=9)
    if glyph:
        layout.addWidget(symbol(glyph))
    left = box(gap=2)
    left.addWidget(DeviceName(title,item) if glyph else label(title,13,INK,True))
    if subtitle:
        left.addWidget(label(subtitle,11,MUTED))
    layout.addLayout(left,1)
    right = box(gap=2)
    right.addWidget(label(value,14,accent,True),0,Qt.AlignRight)
    right.addWidget(label(detail,11,MUTED),0,Qt.AlignRight)
    layout.addLayout(right)
    hint = pane.sizeHint()
    hint.setWidth(0)
    hint.setHeight(hint.height()+22)
    item.setSizeHint(hint)
    listing.setItemWidget(item,pane)
    return item


def amount(text):
    try:
        value = Decimal(text.strip().replace(',','').strip('¥￥元 '))
        if value.is_finite() and value.copy_abs()<10**12:
            return value
    except InvalidOperation:
        pass


def money(value):
    return '—' if value is None else f'¥{value:,.2f}'


class Dashboard(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(tray.TITLE)
        self.setWindowIcon(QIcon(str(tray.ICON)))
        self.setObjectName('base')
        self.setWindowFlags(Qt.Window | Qt.WindowMinimizeButtonHint | Qt.WindowCloseButtonHint)
        self.setMinimumSize(400,500)
        self.setMaximumWidth(600)
        screen = (QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()).availableGeometry()
        self.resize(448, min(716,screen.height()-64))
        self.move(screen.right()-self.width()-18,screen.bottom()-self.height()-52)
        self.rows, self.samples, self.events, self.drops = [], [], [], []
        self.connected = self.wifi = None
        self.wifi_unknown = False
        config = runtime.connection_config()
        if config['mode'] == 'wired' and not diagnose.supports_wired():
            config = dict(config, mode='wifi', adapter='')
        self.conn_mode = config['mode']
        self.conn_adapter = config['adapter']
        self.conn_interval = config['interval']
        self.conn_portal = config['portal']
        self.conn_renew = config['wired_renew']
        self.wired = None
        self.wired_adapters = []
        self.wired_checked = False
        self.wired_check = 0
        self.wired_busy = False
        self._auto_select_wired = False
        self._conn_req_id = 0
        self._wired_req_id = 0
        self.warning = ''
        self.metric_index = 0
        self.running = None
        self.reader = Reader()
        self.reader.ready.connect(self.update_data)
        self.wlan = WirelessTask()
        self.wlan.finished.connect(self.wlan_finished)
        self.wired_task = WiredTask()
        self.wired_task.finished.connect(self.wired_finished)
        self.wlan_busy = False
        self.pending_wifi = ''
        self.wlan_check = 0
        self.wlan_failed = False
        self.changed_at = 0
        self.prefs = QSettings('SEU','WLAN')
        self.rates = deque(maxlen=60)
        self.counter = None
        self.check = Check()
        self.check.result.connect(self.tool_result)
        layout = box(self, gap=0)
        header = QFrame()
        header.setObjectName('top')
        top = box(header, horizontal=True, gap=5)
        top.setContentsMargins(14,7,14,7)
        self.nav = []
        for i,name in enumerate(['网络','账户','统计','设置']):
            b = nav_button(name, lambda checked=False,i=i:self.navigate(i))
            self.nav.append(b)
            top.addWidget(b,1)
        layout.addWidget(header)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages,1)
        self.build_home()
        self.build_account()
        self.stats, sections = self.sections(['概览','无线','记录'])
        self.build_patterns(sections[0])
        self.build_wireless(sections[1])
        self.build_history(sections[2])
        self.stats.currentChanged.connect(self.update_stats)
        self.build_settings()
        self.apply_connection_mode()
        self.navigate(0)
        footer = box(horizontal=True, gap=6)
        footer.setContentsMargins(18,3,16,10)
        self.dot, self.stamp = label(DOT,11), label('',12,MUTED)
        self.toggle = Switch('后台监测',self.toggle_monitor)
        footer.addWidget(self.dot)
        footer.addWidget(self.stamp)
        footer.addStretch()
        footer.addWidget(label('后台监测',12,MUTED))
        footer.addWidget(self.toggle)
        layout.addLayout(footer)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2000)
        self.speed_timer = QTimer(self)
        self.speed_timer.timeout.connect(self.speed_tick)
        self.speed_timer.start(1000)
        self.speed_tick()
        self.refresh()

    def page(self):
        area = QScrollArea()
        area.setWidgetResizable(True)
        pane = QWidget()
        area.setWidget(pane)
        self.pages.addWidget(area)
        return box(pane, margin=12, gap=9)

    def sections(self, names):
        body = self.page()
        tabs = Segments()
        tabs.setDrawBase(False)
        tabs.setCursor(Qt.PointingHandCursor)
        body.addWidget(tabs)
        sections = []
        for i,name in enumerate(names):
            tabs.addTab(name)
            pane = QWidget()
            body.addWidget(pane,1)
            pane.setVisible(i==0)
            tabs.currentChanged.connect(lambda idx,w=pane,j=i:w.setVisible(idx==j))
            sections.append(box(pane,gap=9))
        return tabs,sections

    def navigate(self, i):
        QToolTip.hideText()
        self.guide.setting_auth = False
        self.pages.setCurrentIndex(i)
        if i == 2:
            self.update_stats()
        for k, btn in enumerate(self.nav):
            btn.setChecked(i==k)

    def build_home(self):
        page = self.page()
        panel, net = card(12)
        page.addWidget(panel)
        wifi = QLabel()
        wifi.setPixmap(icon('网络',BLUE).pixmap(26,26))
        self.connection = label('',12,MUTED)
        self.connect_btn = button('连接',self.connect_wifi)
        self.connect_btn.setEnabled(False)
        header = box(horizontal=True, gap=10)
        header.addWidget(wifi)
        title = box(gap=0)
        self.net_title = number('SEU-WLAN',17)
        title.addWidget(self.net_title)
        title.addWidget(self.connection)
        header.addLayout(title,1)
        header.addWidget(self.connect_btn)
        self.more = button('•••',self.more_menu,'activity')
        self.more.setFixedWidth(30)
        self.more.setAccessibleName('连接选项与网络工具')
        self.more.setToolTip('更多')
        header.addWidget(self.more)
        net.addLayout(header)
        rule(net)
        self.account = label('',12,GREEN,True)
        self.portal = button('手动认证 ↗',lambda: webbrowser.open(self.current_portal()),'link')
        row(net,symbol('认证'),label('校园网认证'),self.account,None,self.portal,gap=7)
        self.auto_wifi_icon = symbol('重连')
        self.auto_wifi_label = label('自动重连')
        self.auto_wifi = Switch('自动重连',self.set_reconnect)
        self.auto_wifi.setEnabled(False)
        self.wired_auth_hint = label('定时断网由自动认证重登',12,MUTED)
        self.wired_auth_hint.setToolTip('有线以太网无需 Wi-Fi 重连；HTTPS 认证页（w.seu.edu.cn）掉线后可由「自动认证」自动重登，HTTP 入口仅支持手动认证。')
        self.wired_auth_hint.hide()
        self.auto_auth = Switch('自动认证',self.set_auth)
        self.pause = label('',12,MUTED)
        row(net,self.auto_wifi_icon,self.auto_wifi_label,self.auto_wifi,self.wired_auth_hint,None,label('自动认证'),self.pause,self.auto_auth,gap=7)
        self.notice = label('',12,'#b36116',wrap=True)
        self.notice.hide()
        net.addWidget(self.notice)

        panel, graph = card(12)
        page.addWidget(panel)
        self.range = Picker(['近 15 分钟','近 1 小时','近 6 小时'], 1)
        self.range.setAccessibleName('网关趋势范围')
        self.range.currentIndexChanged.connect(self.change_range)
        row(graph,label('网关质量',14,INK,True),None,self.range)
        metrics = box(horizontal=True, gap=7)
        graph.addLayout(metrics)
        self.values, self.numbers, self.sparks = [], [], []
        for i,name in enumerate(['延迟','抖动','丢包']):
            b = button('',lambda checked=False,i=i:self.choose_metric(i),'metric')
            b.setCheckable(True)
            b.setFixedHeight(92)
            b.setAccessibleName(name+'趋势')
            col = box(b,margin=5,gap=0)
            value = number()
            spark = Trend(mini=True)
            unit = label('%' if i==2 else 'ms',11,MUTED)
            col.addWidget(label(name,12,MUTED))
            row(col,value,unit,None,gap=4)
            col.addWidget(spark)
            metrics.addWidget(b,1)
            self.values.append(b)
            self.numbers.append(value)
            self.sparks.append(spark)
        self.trend = Trend()
        self.trend.hide()
        graph.addWidget(self.trend)
        rule(graph)
        self.signal_icon = symbol('信号')
        self.signal_label = label('信号',12,MUTED)
        self.signal = label('',12,INK,True)
        self.channel = button('',lambda:self.tool('连接详情'),'link')
        self.strength = QProgressBar()
        self.strength.setTextVisible(False)
        self.strength.setFixedHeight(5)
        self.strength.setStyleSheet('QProgressBar{background:#edf1f5;border:none;border-radius:2px;} QProgressBar::chunk{background:#22b08a;border-radius:2px;}')
        row(graph,self.signal_icon,self.signal_label,self.signal,self.strength,self.channel,gap=8)
        speeds = box(horizontal=True)
        graph.addLayout(speeds)
        for i,name in enumerate(('下载','上传'),3):
            b = button('',lambda checked=False,i=i:self.choose_metric(i),'metric')
            b.setAccessibleName(name+'速率 · 近 60 秒')
            b.setCheckable(True)
            speeds.addWidget(b,1)
            self.values.append(b)
        graph.setSpacing(5)
        self.change_range()

        panel, summary = card(12)
        summary.setSpacing(6)
        page.addWidget(panel)
        row(summary,label('今日',14,INK,True),None,button('统计  ›',self.overview,'link'))
        self.today = columns(summary,['无线断开','自动恢复','外网异常'])
        rule(summary)
        recent = label('最近活动',14,INK,True)
        row(summary,recent,None,button('全部  ›',self.open_history,'link'))
        self.activities = []
        for i in range(3):
            b = button('',lambda checked=False,i=i:self.open_activity(i),'activity')
            line = box(b,horizontal=True,gap=8)
            dot, name, detail, stamp = label(DOT,10),label(),label('',12,MUTED),label('',12,MUTED)
            for item in (dot, name, detail):
                line.addWidget(item)
            line.addStretch()
            line.addWidget(stamp)
            b.setFixedHeight(23)
            summary.addWidget(b)
            self.activities.append((b,dot,name,detail,stamp))
            b.hide()
        self.empty = label('暂无活动',12,MUTED)
        summary.addWidget(self.empty)
        page.addStretch()
        self.guide = QuickStart(self)
        page.insertWidget(0,self.guide)

    def change_range(self):
        QToolTip.hideText()
        self.plot()

    def choose_metric(self, i):
        QToolTip.hideText()
        self.metric_index = i
        for k,b in enumerate(self.values):
            if i!=k:
                b.setChecked(False)
        self.trend.setVisible(self.values[i].isChecked())
        self.range.setVisible(i<3 or not self.values[i].isChecked())
        self.plot()

    def plot(self):
        end = time.time()
        span = [900,3600,21600][self.range.currentIndex()]
        for i,spark in enumerate(self.sparks):
            spark.plot(self.samples,end,span,i)
        if self.metric_index < 3:
            self.trend.plot(self.samples,end,span,self.metric_index)
        else:
            self.trend.plot(self.rates,end,60,self.metric_index,self.unit.currentText())
        self.trend.setAccessibleName(['网关延迟','网关抖动','网关丢包率','下载','上传'][self.metric_index]+'趋势')

    def speed_tick(self):
        if self.pages.currentIndex() or self.isMinimized():
            self.counter = None
            return
        name = self.active_adapter() if self.is_connected() else ''
        now = time.time()
        counters = diagnose.octets(name) if name else None
        rates = [None,None]
        if counters and self.counter:
            old,stamp,prev = self.counter
            if old==name and 0 < now-stamp < 4 and all(v>=p for v,p in zip(counters,prev)):
                rates = [(v-p)/(now-stamp)/1e6 for v,p in zip(counters,prev)]
        self.counter = (name,now,counters) if counters else None
        self.rates.append(dict(ts=now,metrics=[None]*3+rates))
        for b,caption,v in zip(self.values[3:],['↓  下载','↑  上传'],rates):
            speed = '—'
            if v is not None:
                if self.unit.currentIndex():
                    speed = f'{v*8:.2f} Mbps'
                else:
                    speed = f'{v:.2f} MB/s' if v >= 1 else f'{v*1000:.1f} KB/s'
            b.setText(caption+'    '+speed)
        if self.metric_index>=3 and not self.trend.isHidden():
            self.trend.plot(self.rates,now,60,self.metric_index,self.unit.currentText())

    def show_activity(self, rows):
        entries = [(e.start,e.kind,e) for e in self.events]
        for r in rows:
            if r.get('event') == '8001':
                entries.append((r['ts'],'无线已连接',None))
            elif r.get('action') == '认证后复查' and r.get('account') == '在线':
                entries.append((r['ts'],'自动认证后在线',None))
        self.recent = []
        for ts,name,event in sorted(entries,key=lambda v:v[0],reverse=True):
            if any(item[1]==name for item in self.recent):
                continue
            self.recent.append((ts,name,event))
            if len(self.recent)==3:
                break
        self.empty.setVisible(not self.recent)
        for i,(b,dot,title,detail,stamp) in enumerate(self.activities):
            b.setVisible(i<len(self.recent))
            if i>=len(self.recent):
                continue
            ts,name,event = self.recent[i]
            color = 'green' if not event else 'red' if name in ('无线断开','连接失败','账号离线') else 'orange'
            dot.setStyleSheet(f'font-size:10px;color:{COLORS[color]};')
            title.setText(name)
            b.setAccessibleName(name)
            info = ''
            if event and event.end:
                info = f'{event.end-ts:.2f} 秒后重连' if name=='无线断开' else duration(event.end-ts)
            detail.setText(info)
            stamp.setText(clock(ts,'%H:%M:%S' if ts>=since(1) else '%m/%d %H:%M'))
            b.setCursor(Qt.PointingHandCursor if event else Qt.ArrowCursor)
            b.setAttribute(Qt.WA_TransparentForMouseEvents,not event)
            b.setEnabled(bool(event))

    def open_activity(self,i):
        self.open_history()
        self.select_event(self.recent[i][0])

    def overview(self):
        self.stats.setCurrentIndex(0)
        self.navigate(2)

    def open_history(self):
        self.stats.setCurrentIndex(2)
        self.navigate(2)
        self.period.setCurrentIndex(3)
        self.kind.setCurrentIndex(0)
        self.select_event(None)

    def build_history(self,body):
        panel, history = card()
        self.period = Picker(['今天','昨天','近 7 天','近 30 天'], 3)
        self.kind = Picker(['全部类型', *health.HINTS])
        self.total = label('',12,MUTED)
        row(history,label('事件',14,INK,True),self.total,None,self.kind,self.period,gap=5)
        self.list = QListWidget()
        self.list.setMinimumHeight(135)
        self.list.currentRowChanged.connect(self.view_event)
        history.addWidget(self.list)
        self.no_events = label('暂无记录',12,MUTED)
        self.no_events.setAlignment(Qt.AlignCenter)
        history.addWidget(self.no_events)
        body.addWidget(panel)
        self.replay_panel, details = card()
        self.event_title = label('',14,INK,True)
        self.event_sub = label('',12,MUTED,wrap=True)
        self.export = button('报修  ›',self.report_menu,'link')
        row(details,self.event_title,None,self.export)
        details.addWidget(self.event_sub)
        self.details = Replay()
        self.details.setMinimumHeight(180)
        details.addWidget(self.details,1)
        body.addWidget(self.replay_panel,3)
        body.addStretch()
        self.period.currentIndexChanged.connect(self.filter_history)
        self.kind.currentIndexChanged.connect(self.filter_history)
        self.filtered = []

    def filter_history(self):
        idx = self.list.currentRow()
        selected = self.filtered[idx].start if idx >= 0 else None
        period = self.period.currentIndex()
        end = since(1) if period == 1 else time.time()+1
        cutoff = end-health.DAY if period == 1 else since([1,1,7,30][period])
        self.filtered = [e for e in self.events if cutoff <= e.start < end and
                         (not self.kind.currentIndex() or e.kind == self.kind.currentText())]
        self.list.blockSignals(True)
        self.list.clear()
        for e in self.filtered:
            span = '     '+duration(e.end-e.start) if e.end and e.kind!='无线断开' else ''
            self.list.addItem(clock(e.start,'%m/%d   %H:%M:%S')+'     '+e.kind+span)
        self.list.blockSignals(False)
        self.total.setText(f'{len(self.filtered)} 条' if self.filtered else '')
        self.no_events.setVisible(not self.filtered)
        self.list.setVisible(bool(self.filtered))
        self.select_event(selected)

    def select_event(self, ts):
        if self.filtered:
            self.list.setCurrentRow(next((i for i,e in enumerate(self.filtered) if e.start==ts),0))
        else:
            self.view_event(-1)

    def view_event(self, i):
        self.replay_panel.setVisible(i>=0)
        if i < 0:
            return
        e = self.filtered[i]
        self.event_title.setText(e.kind)
        text = clock(e.start,'%m/%d  %H:%M:%S')
        end = e.restored or e.end
        if end:
            text += ' – ' + clock(end, '%H:%M:%S' if clock(e.start,'%x')==clock(end,'%x') else '%m/%d %H:%M:%S')
        self.event_sub.setText(text+f'    ·    {len(e.points)} 条记录')
        self.details.show_event(e)

    def build_patterns(self,body):
        panel, analysis = card()
        self.days = Picker(DAY_LABELS, 2)
        self.days.currentIndexChanged.connect(self.analyze)
        self.chart = Picker(['每日无线断开','外网异常时长','自动恢复次数','平均恢复耗时','高延迟时长','网关延迟热力图'])
        self.chart.currentIndexChanged.connect(self.analyze)
        row(analysis,self.chart,None,self.days)
        self.totals = columns(analysis,['无线断开','自动恢复','外网异常时长'])
        self.daily_bars = DailyBars()
        analysis.addWidget(self.daily_bars)
        self.recovery = label('',12,MUTED,wrap=True)
        analysis.addWidget(self.recovery)
        self.pattern_panel = QWidget()
        analysis.addWidget(self.pattern_panel)
        patterns = box(self.pattern_panel)
        rule(patterns)
        self.pattern_note = label('',12,MUTED)
        row(patterns,label('重复规律',14,INK,True),None,self.pattern_note)
        self.rules = QListWidget()
        self.rules.setFixedHeight(64)
        self.rules.currentRowChanged.connect(self.show_matches)
        patterns.addWidget(self.rules)
        body.addWidget(panel)
        self.matches_panel, evidence = card()
        self.jump = button('查看回放  ›',self.jump_match,'link')
        self.jump.setEnabled(False)
        row(evidence,label('断开记录',14,INK,True),None,self.jump)
        self.matches = QListWidget()
        self.matches.setMinimumHeight(64)
        self.matches.setSizePolicy(self.matches.sizePolicy().horizontalPolicy(),self.matches.sizePolicy().Policy.Ignored)
        evidence.addWidget(self.matches,1)
        self.matches.itemDoubleClicked.connect(self.jump_match)
        body.addWidget(self.matches_panel,1)
        body.addStretch()
        self.groups = []

    def show_totals(self, labels, cutoff):
        drops = [r for r in self.drops if r['ts'] >= cutoff]
        restored = [e for e in self.events if e.restored and e.restored >= cutoff]
        self.connected, offline, _ = health.daily_summary(self.rows, cutoff)
        labels[0].setText(str(len(drops)))
        labels[1].setText(str(sum(e.automatic for e in restored)))
        labels[2].setText(duration(offline) if self.samples and self.samples[-1]['ts'] >= cutoff else '—')
        return drops, restored

    def analyze(self):
        days = DAYS[self.days.currentIndex()]
        first = datetime.now().replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=days-1)
        cutoff = first.timestamp()
        drops, restored = self.show_totals(self.totals, cutoff)
        ends = {}
        self.drop_starts = {}
        for e in self.events:
            if e.kind not in health.OUTAGES or e.points[-1]['ts']<cutoff:
                continue
            last = None
            for r in e.points:
                if r.get('event')=='8003':
                    last = r['ts']
                    self.drop_starts[last] = e.start
                elif last and r.get('event')=='8001':
                    ends[last] = r['ts']
                    last = None
        self.drop_ends = ends
        mode = self.chart.currentIndex()
        self.daily_bars.setAccessibleName(self.chart.currentText())
        self.daily_bars.plot(first.date(),health.chart_data(self.rows,self.events,first.date(),days,mode),
                             ['次','秒','次','秒','秒','ms'][mode])
        times = [e.restored-e.start for e in restored]
        self.recovery.setText(f'平均恢复 {duration(sum(times)/len(times))}    ·    最长 {duration(max(times))}' if times else '')
        self.recovery.setVisible(bool(times))
        key = (self.days.currentIndex(), first, ends, len(drops))
        if getattr(self,'pattern_key',None) == key:
            return
        self.pattern_key = key
        index = self.rules.currentRow()
        title = self.groups[index][0] if index>=0 else ''
        patterns = health.patterns(drops)
        self.groups = patterns + [('全部断开', f'{len(drops)} 次', [r['ts'] for r in drops])]
        self.pattern_panel.setVisible(bool(patterns))
        self.matches_panel.setVisible(bool(drops))
        self.rules.blockSignals(True)
        self.rules.clear()
        self.rules.addItems([f'{name}      {count}' for name,count,_ in self.groups])
        self.rules.blockSignals(False)
        self.rules.setCurrentRow(next((i for i,g in enumerate(self.groups) if g[0]==title),0))
        self.pattern_note.setText(f'{len(patterns)} 组')

    def show_matches(self, index):
        if index < 0:
            return
        stamps = self.groups[index][2]
        idx = self.matches.currentRow()
        selected = self.stamps[idx] if idx>=0 else None
        self.stamps = stamps[::-1]
        self.matches.clear()
        ends = self.drop_ends
        for ts in self.stamps:
            desc = f'{ends[ts]-ts:.2f} 秒后重连' if ends.get(ts) else '未记录重连'
            self.matches.addItem(clock(ts,'%m/%d     %H:%M:%S')+'       '+desc)
        if stamps:
            self.matches.setCurrentRow(self.stamps.index(selected) if selected in stamps else 0)
        self.jump.setEnabled(bool(stamps))

    def jump_match(self):
        i = self.matches.currentRow()
        if i >= 0:
            self.open_history()
            self.select_event(self.drop_starts.get(self.stamps[i],self.stamps[i]))

    def update_stats(self):
        if self.pages.currentIndex()==2:
            [self.analyze,self.show_wireless,self.filter_history][self.stats.currentIndex()]()

    def build_wireless(self,body):
        panel,aps = card()
        self.ap_days = Picker(DAY_LABELS)
        self.ap_days.currentIndexChanged.connect(self.show_wireless)
        row(aps,label('接入点',14,INK,True),None,self.ap_days)
        self.no_aps = label('暂无接入点采样',12,MUTED)
        self.no_aps.setAlignment(Qt.AlignCenter)
        aps.addWidget(self.no_aps)
        self.ap_list = AccessPointList()
        self.ap_list.setMinimumHeight(100)
        self.ap_list.itemActivated.connect(lambda item:self.rename(item,'ap'))
        aps.addWidget(self.ap_list)
        self.ap_info = label('',12,MUTED)
        self.ap_list.currentItemChanged.connect(lambda item:self.ap_info.setText(item.data(Qt.UserRole+1) if item else ''))
        self.ap_edit = button('地点备注',lambda:self.rename(self.ap_list.currentItem(),'ap'),'link')
        row(aps,self.ap_info,None,self.ap_edit)
        body.addWidget(panel,3)
        panel,changes = card()
        self.switch_count = label('',12,MUTED)
        row(changes,label('接入点切换',14,INK,True),None,self.switch_count)
        self.switches = AccessPointList()
        self.switches.setMinimumHeight(72)
        self.switches.setMaximumHeight(150)
        changes.addWidget(self.switches)
        body.addWidget(panel)
        body.addStretch()

    def rename(self,item,group):
        if not item or not item.data(Qt.UserRole):
            return
        key = group+'/'+item.data(Qt.UserRole)
        value,ok = QInputDialog.getText(self,'地点备注' if group=='ap' else '设备备注','本机备注',text=self.prefs.value(key,''))
        if ok:
            self.prefs.setValue(key,value.strip()[:20])
            if group=='ap':
                self.show_wireless()
            else:
                self.show_devices()

    def show_wireless(self):
        cutoff = since(DAYS[self.ap_days.currentIndex()])
        groups, switches = health.access_points(r for r in self.rows if r['ts']>=cutoff)
        names = {k:self.prefs.value('ap/'+k,'') or 'AP · '+k[-5:].upper() for k in groups}
        current = self.ap_list.currentItem()
        selected = current.data(Qt.UserRole) if current else None
        self.ap_list.clear()
        self.no_aps.setVisible(not groups)
        for widget in (self.ap_list,self.ap_edit,self.ap_info):
            widget.setVisible(bool(groups))
        self.ap_list.parentWidget().setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Expanding if groups else QSizePolicy.Maximum)
        for k,records in reversed(groups.items()):
            packets = [v for r in records for v in health.packets(r)]
            good = sorted(v for v in packets if v is not None)
            delay = f'{median(good):g} ms' if good else '—'
            loss = f'{100*(1-len(good)/len(packets)):.2f} %' if packets else '—'
            p95 = f'{good[int((len(good)-1)*.95)]:g} ms' if good else '—'
            item = self.ap_list.add_record('{}      '+delay+'     丢包 '+loss,names[k])
            item.setData(Qt.UserRole,k)
            item.setData(Qt.UserRole+1,f'{len(records)} 次采样   ·   P95 {p95}   ·   信道 {records[-1].get("channel") or "—"}')
            if k == selected or not self.ap_list.currentItem():
                self.ap_list.setCurrentItem(item)
        self.switch_count.setText(f'{len(switches)} 次' if switches else '暂无记录')
        self.switches.setVisible(bool(switches))
        self.switches.clear()
        for t,a,b in switches:
            self.switches.add_record(clock(t,'%m/%d  %H:%M')+'     {}  →  {}',names[a],names[b])

    def build_account(self):
        self.account_tabs,(summary,devices,bills) = self.sections(['概览','设备','账单'])
        self.query = campus.Query()
        self.query.progress.connect(self.query_progress)
        self.query.done.connect(self.account_result)
        self.query.finished.connect(self.query_finished)
        self.device_data = {}
        self.confirmed = set()
        panel,view = card()
        self.read_account = button('登录并查询',self.query_account,'primary')
        self.account_stamp = label('',11,MUTED)
        row(view,label('校园网账户',14,INK,True),None,self.account_stamp,self.read_account)
        self.query_status = label('',12,MUTED,wrap=True)
        self.query_status.hide()
        view.addWidget(self.query_status)
        rule(view)
        self.balance,self.used = columns(view,['账户余额','已用流量'])
        self.plan = label('—',13,INK,wrap=True)
        self.plan.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row(view,label('计费方式',12,MUTED),self.plan).setStretch(1,1)
        summary.addWidget(panel)
        self.flow_panel,flow = card()
        flow.addWidget(label('账单流量 · GB',14,INK,True))
        self.flow = DailyBars()
        self.flow.setAccessibleName('月度账单流量')
        flow.addWidget(self.flow)
        summary.addWidget(self.flow_panel)
        self.flow_panel.hide()
        panel,links = card()
        self.device_summary,self.bill_summary = label('',12,MUTED),label('',12,MUTED)
        for text,idx,summary_text in [('我的设备',1,self.device_summary),('历史账单',2,self.bill_summary)]:
            row(links,label(text),None,summary_text,button('查看  ›',lambda checked=False,i=idx:self.account_tabs.setCurrentIndex(i),'link'))
            rule(links)
        row(links,label('充值与复通'),None,button('自助服务  ↗',lambda:webbrowser.open(campus.SERVICE),'link'))
        summary.addWidget(panel)
        summary.addStretch()
        self.devices,self.bills = AccountList(),AccountList()
        self.refresh_buttons = [self.read_account]
        for section,caption,listing in [(devices,'我的设备',self.devices),(bills,'历史账单',self.bills)]:
            panel,view = card()
            refresh = button('登录并查询',self.query_account,'link')
            self.refresh_buttons.append(refresh)
            stamp = label('',11,MUTED)
            row(view,label(caption,14,INK,True),None,stamp,refresh)
            if listing is self.devices:
                self.device_stamp = stamp
                self.device_counts = columns(view,['当前在线','已绑定'])
            else:
                self.bill_stamp = stamp
                self.bill_totals = columns(view,['账单合计','累计流量'])
                listing.setSelectionMode(QListWidget.NoSelection)
            rule(view)
            listing.setObjectName('accountList')
            listing.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            listing.setVerticalScrollMode(QListWidget.ScrollPerPixel)
            listing.hide()
            view.addWidget(listing,1)
            footer = box(horizontal=True)
            view.addLayout(footer)
            if listing is self.devices:
                self.device_edit = button('设备备注',lambda:self.rename(self.devices.currentItem(),'devices'),'link')
                self.device_edit.setEnabled(False)
                self.device_edit.hide()
                footer.addWidget(self.device_edit)
                listing.itemActivated.connect(lambda item:self.rename(item,'devices'))
            footer.addStretch()
            footer.addWidget(button('自助服务  ↗',lambda:webbrowser.open(campus.SERVICE),'link'))
            panel.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Maximum)
            section.addWidget(panel,1)
            section.addStretch()

    def query_finished(self):
        for b in self.refresh_buttons:
            b.setEnabled(True)

    def query_progress(self,text):
        self.query_status.setText(text)
        self.query_status.show()
        for listing in (self.devices,self.bills):
            listing.show_message(text)

    def query_account(self):
        for b in self.refresh_buttons:
            b.setEnabled(False)
        for v in self.device_counts + self.bill_totals + [self.balance, self.used, self.plan]:
            v.setText('—')
        for field in (self.account_stamp, self.device_summary, self.bill_summary, self.device_stamp, self.bill_stamp):
            field.clear()
        self.query_progress('正在连接学校…')
        self.flow_panel.hide()
        self.device_data.clear()
        self.device_edit.setEnabled(False)
        self.device_edit.hide()
        self.query.start()

    def account_result(self,data,error):
        if not data:
            self.query_progress(error)
            return
        self.query_status.hide()
        self.account_stamp.setText(clock(time.time()))
        for b in self.refresh_buttons:
            b.setText('重新查询')
        self.device_stamp.setText(self.account_stamp.text())
        self.balance.setText(health.display_units(data['balance']))
        self.used.setText(health.display_units(data['used']))
        self.plan.setText(data['method'] or '—')
        self.device_data = data['devices']
        self.confirmed = data.get('confirmed',set())
        self.show_devices()
        self.show_bills(data['bills'])

    def show_bills(self,bills):
        self.bills.clear()
        self.bill_stamp.setText(f'{len(bills)} 笔' if bills else '')
        months = {}
        fees,traffic = [],[]
        for month,plan,mb,rent,cost in sorted(bills,key=lambda bill:bill[0],reverse=True):
            base,extra,size = map(amount,(rent,cost,mb))
            fee = base+extra if base is not None and extra is not None else None
            if fee is not None:
                fees.append(fee)
            usage = '—'
            if size is not None and size>=0:
                traffic.append(size)
                usage = f'{size/1024:,.2f} GB' if size>=1024 else f'{size:,.1f} MB'
            try:
                stamp = datetime.strptime(month,'%Y-%m').date()
                if size is not None and size>=0:
                    months[stamp] = months.get(stamp,0) + float(size)/1024
                month = f'{stamp.year} 年 {stamp.month} 月'
            except ValueError:
                pass
            caption = '' if base==extra==0 else f'月租 {money(base)}   ·   用量费 {money(extra)}'
            item = account_row(self.bills,month,caption,money(fee),usage)
            item.setToolTip(escape(plan))
        self.bill_totals[0].setText(money(sum(fees)) if bills and len(fees)==len(bills) else '—')
        self.bill_totals[1].setText(f'{sum(traffic)/1024:,.2f} GB' if bills and len(traffic)==len(bills) else '—')
        self.bill_summary.setText(f'{len(bills)} 笔 · 合计 {self.bill_totals[0].text()}' if bills else '未读取到账单')
        if bills:
            self.bills.show_rows()
        else:
            self.bills.show_message('未读取到账单，请查看自助服务')
        self.flow_panel.setVisible(bool(months))
        if months:
            dates = [min(months)]
            last = max(months)
            while dates[-1] < last:
                dates.append((dates[-1]+timedelta(days=31)).replace(day=1))
            self.flow.plot(dates[0],[round(months[m],2) if m in months else None for m in dates],'GB',dates)

    def show_devices(self):
        current = self.devices.currentRow()
        self.devices.clear()
        self.device_edit.setEnabled(bool(self.device_data))
        self.device_edit.setVisible(bool(self.device_data))
        for field,source in zip(self.device_counts,campus.LISTS):
            count = sum(bool(d.get(source)) for d in self.device_data.values())
            field.setText(f'{count} 台' if source in self.confirmed else f'至少 {count} 台' if count else '未确认')
        self.device_summary.setText(f'在线 {self.device_counts[0].text()} · 绑定 {self.device_counts[1].text()}')
        for mac,device in sorted(self.device_data.items(),key=lambda pair:not pair[1].get('在线')):
            key = hashlib.sha256(mac.encode()).hexdigest()
            kind = device['kind']
            name = self.prefs.value('devices/'+key,'') or device['host'] or kind
            online = device.get('在线')
            state = '在线' if online else '离线' if '在线' in self.confirmed else '在线未确认'
            bound = '已绑定' if device.get('绑定') else '未绑定' if '绑定' in self.confirmed else '绑定未确认'
            mobile = any(s in kind.lower() for s in ('ios','iphone','android','手机','移动终端'))
            glyph = '手机' if mobile or name=='移动终端' else '设备'
            stamp = device['time']
            detail = ('上线 ' if online else '最近 ') + stamp[:16] if stamp else (kind if name!=kind else '')
            item = account_row(self.devices,name,detail,state,bound+'  ·  '+mac[-4:],GREEN if online else MUTED,glyph)
            item.setData(Qt.UserRole,key)
        if not self.device_data:
            self.devices.show_message('暂无设备' if len(self.confirmed)==2 else '设备列表未完整返回，可打开自助服务核对')
            return
        self.devices.show_rows()
        self.devices.setCurrentRow(max(0,current))

    def more_menu(self):
        menu = Popup(self.more)
        for title in ['连接详情','网络体检','网络测速']:
            menu.addAction(title,lambda checked=False,t=title:self.tool(t))
        menu.addAction('校园服务  ↗',lambda:webbrowser.open('https://nic.seu.edu.cn/'))
        menu.addSeparator()
        if auth.ENABLED.exists():
            if auth.resume_at():
                menu.addAction('恢复自动认证',lambda:self.pause_auth(0))
            else:
                pause = Popup(menu)
                pause.setTitle('暂停自动认证')
                for minutes,caption in [(15,'15 分钟'),(30,'30 分钟'),(60,'1 小时')]:
                    pause.addAction(caption,lambda checked=False,m=minutes:self.pause_auth(m))
                menu.addMenu(pause)
        menu.addAction('注销校园网  ↗',self.logout).setEnabled(self.is_connected())
        menu.open_at_button()

    def pause_auth(self,minutes):
        if auth.ENABLED.exists():
            try:
                auth.pause(minutes)
            except OSError:
                QMessageBox.warning(self,'自动认证','无法更新暂停时间')
                return False
            self.refresh()
        return True

    def current_portal(self):
        wired = self.conn_mode == 'wired'
        ip = self.wired.get('ip', '') if wired and self.wired else ''
        if wired and not ip:
            latest = self.samples[-1] if self.samples else None
            if latest and diagnose.is_wired(latest):
                ip = latest.get('ip', '')
        return diagnose.portal(wired, ip=ip)

    def auto_login_supported(self):
        return diagnose.is_https_portal(self.current_portal())

    def logout(self):
        if QMessageBox.question(self,'注销校园网','自动认证至少暂停 30 分钟，前往学校页面确认注销？',
                                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes and self.pause_auth(30):
            webbrowser.open(self.current_portal())

    def report_menu(self):
        e = self.filtered[self.list.currentRow()]
        menu = Popup(self.export)
        def save():
            name,_ = QFileDialog.getSaveFileName(self,'导出报告','SEU-WLAN-'+clock(e.start,'%Y%m%d-%H%M%S')+'.txt','文本 (*.txt)')
            if name:
                try:
                    Path(name).write_text(health.report(e),encoding='utf-8')
                except OSError:
                    QMessageBox.warning(self,'导出失败','请选择可写入的位置')
        menu.addAction('复制脱敏描述',lambda:QApplication.clipboard().setText(health.report(e)))
        menu.addAction('导出脱敏报告',save)
        menu.addAction('网络报修  ↗',lambda:webbrowser.open('https://nic.seu.edu.cn/info/1098/2014.htm'))
        menu.open_at_button()

    def tool(self,title):
        if title=='网络测速':
            dialog = QDialog(self)
            dialog.setWindowTitle(title)
            content = box(dialog,margin=16)
            content.addWidget(label('按需测速会消耗流量',12,MUTED))
            for name,url in [('校内测速  ↗','https://speed.seu.edu.cn/'),('外网测速 · Cloudflare  ↗','https://speed.cloudflare.com/')]:
                content.addWidget(button(name,lambda checked=False,u=url:webbrowser.open(u)))
            dialog.exec()
            dialog.deleteLater()
            return
        if self.check.isRunning():
            return
        self.check.title = title
        self.check.start()
        self.more.setText('检测中')
        self.more.setFixedWidth(52)
        self.more.setEnabled(False)

    def tool_result(self,items):
        self.more.setText('•••')
        self.more.setFixedWidth(30)
        self.more.setEnabled(True)
        dialog = QDialog(self)
        dialog.setWindowTitle(self.check.title)
        area = QScrollArea()
        area.setWidgetResizable(True)
        pane = QWidget()
        area.setWidget(pane)
        box(dialog).addWidget(area)
        content = box(pane,margin=16,gap=6)
        for key,value in items:
            if key in ('频段','信号','网关响应'):
                value = health.display_units(value)
            field = label(value,13,INK,True,wrap=key!='网卡')
            if key == '网卡' and field.sizeHint().width() > 280:
                field.setWordWrap(True)
            field.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            row(content,label(key,12,MUTED),field).setStretch(1,1)
        content.addStretch()
        dialog.resize(384,min(self.height()-48,62+len(items)*28))
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.open()

    def build_settings(self):
        body = self.page()
        panel, top = card()
        self.mode = label('',12,GREEN,True)
        self.edit_login = button('管理',self.toggle_login,'link')
        row(top,label('自动认证账号',14,INK,True),None,self.mode,self.edit_login)
        self.form = QWidget()
        self.form.hide()
        top.addWidget(self.form)
        login = box(self.form)
        self.user = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        for caption,w in [('校园网账号',self.user),('校园网密码',self.password)]:
            w.setPlaceholderText(caption)
            w.setAccessibleName(caption)
            login.addWidget(w)
        login.addWidget(button('保存并启用自动认证',self.save,'primary'))
        self.remove = button('停用并删除凭据',self.forget,'link')
        row(login,label(system.KEYSTORE,12,MUTED),None,self.remove)
        body.addWidget(panel)
        panel, conn = card()
        self.conn_title = label('连接方式',14,INK,True)
        conn.addWidget(self.conn_title)
        self.mode_row = QWidget()
        mode_line = box(self.mode_row, horizontal=True, gap=8)
        self.mode_picker = Picker(['无线（SEU-WLAN）','有线（以太网）'])
        self.mode_picker.setAccessibleName('连接方式')
        self.mode_picker.currentIndexChanged.connect(self.on_mode_picked)
        mode_line.addWidget(label('接入网络'))
        mode_line.addStretch()
        mode_line.addWidget(self.mode_picker)
        conn.addWidget(self.mode_row)
        self.adapter_row = QWidget()
        adapter_line = box(self.adapter_row, horizontal=True, gap=8)
        self.adapter_picker = Picker(['自动选择'])
        self.adapter_picker.setAccessibleName('有线网卡')
        self.adapter_picker.currentIndexChanged.connect(self.on_adapter_picked)
        adapter_line.addWidget(label('有线网卡'))
        adapter_line.addStretch()
        adapter_line.addWidget(self.adapter_picker)
        self.adapter_row.hide()
        conn.addWidget(self.adapter_row)
        self.portal_row = QWidget()
        portal_box = box(self.portal_row, gap=3)
        portal_line = box(horizontal=True, gap=8)
        self.portal_picker = Picker(['自动识别', '南京本部 (w.seu.edu.cn)', '无锡校区 (10.9.10.100)'])
        self.portal_picker.setAccessibleName('认证入口')
        self.portal_picker.currentIndexChanged.connect(self.on_portal_picked)
        portal_line.addWidget(label('认证入口'))
        portal_line.addStretch()
        portal_line.addWidget(self.portal_picker)
        portal_box.addLayout(portal_line)
        self.portal_note = label('仅 HTTPS 入口（w.seu.edu.cn）支持自动认证；HTTP 入口仅支持监测与手动登录', 11, MUTED, wrap=True)
        portal_box.addWidget(self.portal_note)
        self.portal_row.hide()
        conn.addWidget(self.portal_row)
        self.renew_row = QWidget()
        renew_line = box(self.renew_row, horizontal=True, gap=8)
        renew_text = box(gap=1)
        renew_text.addWidget(label('断流自动续租'))
        renew_text.addWidget(label('丢 IP 或网关持续失联时执行 DHCP 续租，5 分钟冷却', 11, MUTED, wrap=True))
        self.renew_switch = Switch('断流自动续租', self.on_renew_toggled)
        renew_line.addLayout(renew_text, 1)
        renew_line.addWidget(self.renew_switch)
        self.renew_row.hide()
        conn.addWidget(self.renew_row)
        self.mode_rule = QFrame()
        self.mode_rule.setObjectName('rule')
        self.mode_rule.setFixedHeight(1)
        conn.addWidget(self.mode_rule)
        self.interval_picker = Picker([f'{sec} 秒' for sec in runtime.INTERVALS])
        self.interval_picker.setAccessibleName('监测间隔')
        self.interval_picker.currentIndexChanged.connect(self.on_interval_picked)
        row(conn,label('监测间隔'),None,self.interval_picker)
        body.addWidget(panel)
        panel, options = card()
        options.addWidget(label('通用',14,INK,True))
        startup = Switch('登录后启动监测',self.autostart)
        try:
            startup.setChecked(system.startup_enabled())
        except (OSError, UnicodeError):
            pass
        row(options,label('登录后启动监测'),None,startup)
        rule(options)
        self.unit = Picker(['MB/s','Mbps'])
        self.unit.setCurrentText(self.prefs.value('unit','MB/s'))
        self.unit.currentTextChanged.connect(lambda u:self.prefs.setValue('unit',u))
        row(options,label('实时网速单位'),None,self.unit)
        rule(options)
        row(options,label('诊断日志'),None,button('打开  ↗',lambda: system.open_log(monitor.LOG),'link'))
        body.addWidget(panel)
        panel, about = card()
        row(about, label('NaiBox',14,INK,True), label('v'+VERSION,12,MUTED), None,
            button('快速上手',self.guide.reopen,'link'),
            button('GitHub  ↗',lambda: webbrowser.open(REPOSITORY),'link'), gap=14)
        body.addWidget(panel)
        body.addStretch()

    def toggle_login(self):
        self.form.setVisible(self.form.isHidden())
        if self.form.isHidden():
            self.guide.setting_auth = False
        self.edit_login.setText('管理' if self.form.isHidden() else '收起')
        self.password.clear()

    def autostart(self, checked):
        try:
            system.autostart(checked)
        except OSError:
            self.sender().setChecked(not checked)
            QMessageBox.warning(self,'设置未完成','无法更新登录后启动设置。')

    def save(self):
        if not self.user.text().strip() or not self.password.text():
            QMessageBox.warning(self,'还缺少信息','请输入校园网账号和密码。')
            return
        try:
            auth.save(self.user.text().strip(),self.password.text())
            start()
            self.user.clear()
            self.refresh()
            from_guide = self.guide.setting_auth
            if not self.form.isHidden():
                self.toggle_login()
            if from_guide:
                self.guide.show_home()
        except RuntimeError as error:
            QMessageBox.warning(self,'设置未完成',type(error).__name__ if WINDOWS else str(error))
        except Exception as error:
            QMessageBox.warning(self,'设置未完成',type(error).__name__)
        finally:
            self.password.clear()

    def forget(self):
        if QMessageBox.question(self,'停用自动认证','删除本程序保存的凭据？诊断仍会继续。',
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            try:
                auth.forget()
            except RuntimeError as error:
                QMessageBox.warning(self,'未能删除凭据',str(error))
            self.refresh()

    def set_auth(self, enabled):
        if enabled and not auth.ENABLED.with_suffix('.disabled').exists():
            self.auto_auth.setChecked(False)
            self.navigate(3)
            if self.form.isHidden():
                self.toggle_login()
            self.user.setFocus()
            return
        try:
            auth.set_enabled(enabled)
            if enabled:
                start()
        except OSError:
            QMessageBox.warning(self,'自动认证','无法更新自动认证设置。')
        self.refresh()

    def is_connected(self):
        if self.conn_mode == 'wired':
            return bool(self.wired and self.wired.get('wifi') == diagnose.WIRED)
        return bool(self.wifi and self.wifi[1] == diagnose.SSID)

    def active_adapter(self):
        if self.conn_mode == 'wired':
            return self.wired.get('adapter', '') if self.wired and self.wired.get('wifi') == diagnose.WIRED else ''
        return self.wifi[0] if self.wifi and self.wifi[1] == diagnose.SSID else ''

    def adapter_from_picker(self, picker, index):
        if index <= 0:
            return ''
        return picker.itemText(index)

    def populate_adapter_picker(self, picker):
        items = ['自动选择'] + list(self.wired_adapters)
        if self.conn_adapter and self.conn_adapter not in items:
            items.append(self.conn_adapter)
        picker.blockSignals(True)
        current_items = [picker.itemText(i) for i in range(picker.count())]
        if current_items != items:
            picker.clear()
            picker.addItems(items)
        target = items.index(self.conn_adapter) if self.conn_adapter and self.conn_adapter in items else 0
        picker.setCurrentIndex(target)
        picker.blockSignals(False)

    def on_mode_picked(self, index):
        if not diagnose.supports_wired():
            return
        mode = 'wired' if index == 1 else 'wifi'
        if mode != self.conn_mode:
            self.set_connection_mode(mode)

    def on_adapter_picked(self, index):
        if not diagnose.supports_wired() or self.conn_mode != 'wired' or index < 0:
            return
        adapter = self.adapter_from_picker(self.adapter_picker, index)
        if adapter != self.conn_adapter:
            self.set_connection_mode('wired', adapter)

    def on_interval_picked(self, index):
        if not 0 <= index < len(runtime.INTERVALS):
            return
        interval = runtime.INTERVALS[index]
        if interval == self.conn_interval:
            return
        try:
            saved = runtime.save_connection(self.conn_mode, self.conn_adapter, interval=interval)
        except (OSError, ValueError):
            QMessageBox.warning(self, '监测间隔', '无法保存监测间隔设置。')
            self.apply_connection_mode()
            return
        self.conn_interval = saved['interval']
        self.reader.key = None
        self.show_status()
        self.plot()

    def on_portal_picked(self, index):
        if not 0 <= index < len(runtime.PORTALS):
            return
        portal = runtime.PORTALS[index]
        if portal == self.conn_portal:
            return
        try:
            saved = runtime.save_connection(self.conn_mode, self.conn_adapter, portal=portal)
        except (OSError, ValueError):
            QMessageBox.warning(self, '认证入口', '无法保存认证入口设置。')
            self.apply_connection_mode()
            return
        self.conn_portal = saved['portal']
        self._conn_req_id += 1
        self.update_wired_auth_hint()
        self.show_status()

    def on_renew_toggled(self, checked):
        enabled = bool(checked)
        if enabled == self.conn_renew:
            return
        try:
            saved = runtime.save_connection(self.conn_mode, self.conn_adapter, wired_renew=enabled)
        except (OSError, ValueError):
            QMessageBox.warning(self, '断流自动续租', '无法保存续租设置。')
            self.apply_connection_mode()
            return
        self.conn_renew = saved['wired_renew']

    def update_wired_auth_hint(self):
        if self.conn_mode != 'wired':
            return
        if self.auto_login_supported():
            self.wired_auth_hint.setText('定时断网由自动认证重登')
            self.wired_auth_hint.setToolTip('有线以太网无需 Wi-Fi 重连；HTTPS 认证页（w.seu.edu.cn）掉线后可由「自动认证」自动重登，HTTP 入口仅支持手动认证。')
        else:
            self.wired_auth_hint.setText('HTTP 入口仅支持监测与手动认证')
            self.wired_auth_hint.setToolTip('仅 HTTPS 认证页（w.seu.edu.cn）支持自动填充凭据；当前 HTTP 入口仅支持状态监测与手动登录。')

    def apply_connection_mode(self):
        supported = diagnose.supports_wired()
        if not supported and self.conn_mode == 'wired':
            self.conn_mode = 'wifi'
            self.conn_adapter = ''
        wired = supported and self.conn_mode == 'wired'
        self.net_title.setText('有线校园网' if wired else diagnose.SSID)
        self.connect_btn.setVisible(not wired)
        for widget in (self.auto_wifi_icon, self.auto_wifi_label, self.auto_wifi):
            widget.setVisible(not wired)
        self.wired_auth_hint.setVisible(wired)
        self.update_wired_auth_hint()
        self.signal_label.setText('有线' if wired else '信号')
        self.strength.setVisible(not wired)
        self.signal.setSizePolicy(QSizePolicy.Expanding if wired else QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.conn_title.setText('连接方式' if supported else '监测设置')
        self.mode_row.setVisible(supported)
        self.mode_rule.setVisible(supported)
        self.mode_picker.blockSignals(True)
        self.mode_picker.setCurrentIndex(1 if wired else 0)
        self.mode_picker.blockSignals(False)
        self.interval_picker.blockSignals(True)
        self.interval_picker.setCurrentIndex(runtime.INTERVALS.index(self.conn_interval)
                                             if self.conn_interval in runtime.INTERVALS else 0)
        self.interval_picker.blockSignals(False)
        self.portal_picker.blockSignals(True)
        self.portal_picker.setCurrentIndex(runtime.PORTALS.index(self.conn_portal)
                                           if self.conn_portal in runtime.PORTALS else 0)
        self.portal_picker.blockSignals(False)
        self.renew_switch.blockSignals(True)
        self.renew_switch.setChecked(self.conn_renew)
        self.renew_switch.blockSignals(False)
        self.adapter_row.setVisible(wired)
        self.portal_row.setVisible(wired)
        self.renew_row.setVisible(wired)
        self.populate_adapter_picker(self.adapter_picker)
        self.guide.sync_connection_controls()

    def set_connection_mode(self, mode, adapter=None):
        if mode == 'wired' and not diagnose.supports_wired():
            self.apply_connection_mode()
            return
        new_adapter = self.conn_adapter if adapter is None else str(adapter or '').strip()
        try:
            saved = runtime.save_connection(mode, new_adapter)
        except (OSError, ValueError):
            QMessageBox.warning(self, '连接方式', '无法保存连接方式设置。')
            self.apply_connection_mode()
            return
        self._conn_req_id += 1
        self.conn_mode = saved['mode']
        self.conn_adapter = saved['adapter']
        self.changed_at = time.time()
        self.counter = None
        self.reader.checked = 0
        self.apply_connection_mode()
        if self.conn_mode == 'wired':
            self.wired = None
            self.wired_checked = False
            self.wired_check = 0
            self.notice.hide()
            self.request_wired(auto_select=adapter is None and not self.conn_adapter)
        else:
            self._auto_select_wired = False
            self.wlan_check = 0
            self.request_wifi()
        self.show_status()

    def request_wired(self, *, auto_select=False):
        if not diagnose.supports_wired() or self.conn_mode != 'wired':
            return
        if auto_select:
            self._auto_select_wired = True
        if self.wired_busy:
            return
        self.wired_busy = True
        self._wired_req_id = self._conn_req_id
        self.wired_task.req_id = self._wired_req_id
        self.wired_task.adapter = self.conn_adapter
        self.wired_check = time.time()
        self.wired_task.start()

    def wired_finished(self):
        result = getattr(self.wired_task, 'result', (None, [], ''))
        self.wired_result(*result, req_id=getattr(self.wired_task, 'req_id', None))

    def wired_result(self, data, adapters, error, *, req_id=None):
        self.wired_busy = False
        expected_req = self._wired_req_id if req_id is None else req_id
        if expected_req != self._conn_req_id or self.conn_mode != 'wired':
            retry_auto = self._auto_select_wired and self.conn_mode == 'wired'
            self._auto_select_wired = False
            if self.conn_mode == 'wired' and diagnose.supports_wired():
                self.request_wired(auto_select=retry_auto)
            return
        self.wired_checked = True
        self.wired_adapters = list(adapters or [])
        old_adapter = self.wired.get('adapter') if self.wired else None
        self.wired = data if data and data.get('wifi') == diagnose.WIRED else None
        new_adapter = self.wired.get('adapter') if self.wired else None
        if new_adapter != old_adapter:
            self.changed_at = self.wired_check
        if self._auto_select_wired:
            self._auto_select_wired = False
            if (self.conn_mode == 'wired' and expected_req == self._conn_req_id
                    and not self.conn_adapter and new_adapter):
                try:
                    saved = runtime.save_connection('wired', new_adapter)
                    self.conn_adapter = saved['adapter']
                except (OSError, ValueError):
                    pass
        self.populate_adapter_picker(self.adapter_picker)
        self.guide.sync_connection_controls()
        if self.conn_mode == 'wired':
            self.notice.setText(error)
            self.notice.setVisible(bool(error))
        self.show_status()

    def request_wifi(self, action=''):
        if action:
            self.auto_wifi.setEnabled(False)
            self.connect_btn.setEnabled(False)
            self.guide.sync_wifi()
            self.notice.setText({'connect':'正在连接…','disconnect':'正在断开…'}.get(action,'正在更新自动重连…'))
            self.notice.show()
        if self.wlan_busy:
            if action and not self.wlan.action:
                self.pending_wifi = action
            return
        self.wlan_busy = True
        self.wlan.action = action
        self.wlan.expected = self.wifi
        self.wlan_check = time.time()
        self.wlan.start()

    def wlan_finished(self):
        self.wlan_result(*self.wlan.result)

    def wlan_result(self, data, error):
        self.wlan_busy = False
        if self.pending_wifi:
            action, self.pending_wifi = self.pending_wifi, ''
            if data == self.wifi and not error:
                self.request_wifi(action)
                return
            error = error or '无线状态已变化，请重试'
        if data is None or self.wifi_unknown or (self.wifi and data[:2] != self.wifi[:2]):
            self.changed_at = self.wlan_check
            self.reader.checked = 0
        self.wifi = data
        self.wifi_unknown = data is None
        connected = bool(data and data[1]==diagnose.SSID)
        setup = not data or data[2] is None
        can_disconnect = connected and (WINDOWS or not setup)
        self.connect_btn.setText('断开' if can_disconnect else 'Wi-Fi 设置 ↗' if setup else '连接')
        self.connect_btn.setEnabled(True)
        self.auto_wifi.setChecked(bool(data and data[2]))
        self.auto_wifi.setEnabled(bool(data and data[2] is not None))
        if self.wlan.action and error:
            self.wlan_check = 0
        # Keep the failure visible during the immediate status refresh.
        if error or self.wlan.action or not self.wlan_failed:
            self.notice.setText(error)
            self.notice.setVisible(bool(error))
        self.wlan_failed = bool(self.wlan.action and error)
        self.show_status()

    def connect_wifi(self):
        expected = self.wifi
        if not expected or (expected[2] is None and (not WINDOWS or expected[1] != diagnose.SSID)):
            try:
                system.open_wifi()
            except OSError:
                self.notice.setText(system.WIFI_HINT)
                self.notice.show()
            return
        current = expected[1]
        action = 'disconnect' if current==diagnose.SSID else 'connect'
        if current:
            prompt = '断开 SEU-WLAN？当前网络会话可能中断。' if action=='disconnect' else '从当前无线网络切换到 SEU-WLAN？'
            if QMessageBox.question(self,'无线连接',prompt,QMessageBox.Yes | QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                return
        if expected != self.wifi:
            return
        self.request_wifi(action)

    def set_reconnect(self,checked):
        self.request_wifi('auto' if checked else 'manual')

    def toggle_monitor(self, *, start_only=False):
        if not start_only and monitor.running():
            monitor.running(stop=True)
        else:
            start()
        self.toggle.setEnabled(False)
        self.guide.watch.setEnabled(False)
        QTimer.singleShot(1200,self.refresh)

    def refresh(self):
        self.running = monitor.running()
        self.toggle.setChecked(self.running)
        self.toggle.setEnabled(True)
        enabled = auth.ENABLED.exists()
        saved = enabled or auth.ENABLED.with_suffix('.disabled').exists()
        self.auto_auth.setChecked(enabled)
        self.remove.setEnabled(saved)
        note = ''
        if enabled:
            if self.conn_mode == 'wired' and not self.auto_login_supported():
                note = '仅手动认证'
            elif not self.running:
                note = '监测已停'
            elif (until:=auth.resume_at()):
                note = clock(until,'%H:%M')+' 恢复'
            elif auth.PAUSED.exists():
                note = '待确认'
        self.pause.setText(note)
        self.pause.setVisible(bool(note))
        self.mode.setText(note or ('已开启' if enabled else '已保存' if saved else '未配置'))
        if not self.reader.isRunning():
            self.reader.start()
        if self.conn_mode == 'wired':
            if time.time() - self.wired_check >= 10:
                self.request_wired()
        elif time.time() - self.wlan_check >= 10:
            self.request_wifi()
        self.show_status()

    def update_data(self, rows, events, warning):
        self.rows = rows
        self.samples = [r for r in rows if 'state' in r]
        self.drops = [r for r in rows if r.get('event')=='8003']
        self.events = events
        self.warning = warning
        self.show_totals(self.today, since(1))
        self.show_status()
        self.plot()
        self.show_activity(rows)
        self.update_stats()

    def show_status(self):
        latest = self.samples[-1] if self.samples else None
        now = time.time()
        stale = runtime.stale_after()
        wired = self.conn_mode == 'wired'
        if wired:
            self.update_wired_auth_hint()
            expected_adapter = self.wired.get('adapter') if self.wired else self.conn_adapter
            if latest and (not diagnose.is_wired(latest)
                           or (expected_adapter and latest.get('adapter') and latest['adapter'] != expected_adapter)):
                latest = None
            live = self.running and latest and latest['ts'] >= self.changed_at and 0 <= now-latest['ts'] <= stale
            connected = bool(self.wired and self.wired.get('wifi') == diagnose.WIRED) or bool(
                live and latest.get('wifi') == diagnose.WIRED)
            active = bool(live and connected and latest.get('wifi') == diagnose.WIRED)
            status = '未连接有线网络' if self.wired_checked else '正在检测'
            if connected:
                status = '已连接'
                if active:
                    status = '外网可用' if health.reachable(latest) else health.problem(latest)
        else:
            if self.wifi_unknown or (latest and self.wifi and latest.get('adapter') and latest['adapter'] != self.wifi[0]):
                latest = None
            live = self.running and latest and latest['ts'] >= self.changed_at and 0 <= now-latest['ts'] <= stale
            connected = self.wifi[1]==diagnose.SSID if self.wifi else live and latest.get('wifi')==diagnose.SSID
            active = live and connected and latest.get('wifi')==diagnose.SSID
            status = '未连接' if self.wifi else '正在检测'
            if self.wifi_unknown:
                status = diagnose.UNKNOWN_WIFI
            elif connected:
                status = '已连接'
                if active:
                    status = '外网可用' if health.reachable(latest) else health.problem(latest)
                if self.connected and self.connected >= self.changed_at:
                    status += '   ·   ' + duration(now-self.connected)
        self.connection.setText(status)
        self.connection.setToolTip('备用站可达' if active and latest.get('backup')=='200' else '')
        account = latest.get('account','—').split('/')[0] if active else '—'
        if not self.guide.isHidden():
            account = self.guide.refresh(account)
        self.account.setText(account)
        if self.portal.property('online') != (account=='在线'):
            self.portal.setProperty('online',account=='在线')
            self.portal.style().polish(self.portal)
        color = GREEN if account=='在线' else '#bc641b' if account=='离线' else MUTED
        self.account.setStyleSheet(f'font-size:12px;font-weight:600;color:{color};')
        stamp = '监测已停止' if not self.running else '等待采样' if not latest or latest['ts'] < self.changed_at else '采样超时'
        color = MUTED
        if live:
            stamp = '更新于 ' + clock(latest['ts'])
            color = GREEN if health.reachable(latest) else COLORS['orange']
        self.dot.setStyleSheet(f'color:{color};font-size:11px;')
        self.stamp.setText(stamp + ('  ⚠' if self.warning else ''))
        self.stamp.setToolTip(self.warning.split('，')[0])
        for i,value in enumerate(self.numbers):
            n = latest['metrics'][i] if active else None
            value.setText('—' if n is None else f'{n:.1f}'.removesuffix('.0'))
        if wired:
            adapter_text = (self.wired.get('adapter') if self.wired else '') or (latest.get('adapter') if active else '')
            ip_text = (self.wired.get('ip') if self.wired else '') or (latest.get('ip') if active else '')
            speed = (self.wired.get('link_speed') or self.wired.get('rx') or self.wired.get('tx')) if self.wired else ''
            model = self.wired.get('model', '') if self.wired else ''
            self.signal.setText((f'{adapter_text} · {ip_text}' if adapter_text and ip_text else adapter_text) or '未连接')
            self.strength.setValue(0)
            self.channel.setText(f'{speed}  ›' if speed else '连接详情  ›')
            self.channel.setToolTip('\n'.join(part for part in (model, ip_text) if part))
        else:
            signal = latest.get('signal','') if active else ''
            self.signal.setText(health.display_units(signal or '—'))
            strength = signal.rstrip('%').strip()
            self.strength.setValue(int(strength) if strength.isdigit() else 0)
            band = latest.get('band') if active else None
            self.channel.setText(((health.display_units(band)+' · ') if band else '信道 ')+((latest.get('channel') or '—') if active else '—')+'  ›')
            self.channel.setToolTip((latest.get('bssid') or '') if active else '')

    def closeEvent(self, event):
        self.timer.stop()
        self.speed_timer.stop()
        self.query.requestInterruption()
        self.guide.probe.wait()
        self.query.wait()
        self.check.wait()
        self.reader.wait()
        self.wlan.wait()
        self.wired_task.wait()
        super().closeEvent(event)


def _smoke_auth_login(folder):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    from urllib.parse import urlsplit
    import uuid

    submitted = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/':
                body = (
                    b'<form name="f1" onsubmit="return ee(1)">'
                    b'<input type=text name=DDDDD><input type=password name=upass>'
                    b'<input type=submit name=0MKKey value="login"></form>'
                    b'<script src="/a40.js"></script>'
                )
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
            elif self.path == '/a40.js':
                body = (
                    b'function ee(){ fetch("/eportal/portal/login?smoke=1"); return false; }\n'
                    b'var jsVersion = "4.5.2";\n'
                )
                self.send_response(200)
                self.send_header('Content-Type', 'application/javascript')
            elif self.path.startswith('/eportal/portal/login'):
                submitted.append(self.path)
                body = b'ok'
                self.send_response(200)
                self.send_header('Content-Type', 'text/plain')
            else:
                self.send_response(404)
                body = b''
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f'http://127.0.0.1:{port}/'
    smoke_target = 'SEU-Smoke-' + uuid.uuid4().hex
    orig = (auth.TARGET, auth.ENABLED, auth.PAUSED, auth.supports_auto_login, auth.allowed, auth._login_request,
            diagnose.network, diagnose.portal, diagnose.account)
    states = iter(['离线', '在线'])
    enabled = Path(folder) / 'smoke.enabled'
    enabled.write_text('', encoding='ascii')
    saved_cred = False
    try:
        if WINDOWS:
            auth.credentials.save(smoke_target, 'smoke-user', 'smoke-pass')
            saved_cred = True
            auth.TARGET = smoke_target
        else:
            orig_read = auth.credentials.read
            auth.credentials.read = lambda target: ('smoke-user', 'smoke-pass')
        auth.ENABLED = enabled
        auth.PAUSED = Path(folder) / 'smoke.paused'
        auth.supports_auto_login = lambda u: u == url
        auth.allowed = lambda u, *, wired=False, portal=None: urlsplit(u).hostname == '127.0.0.1' and urlsplit(u).port == port
        auth._login_request = lambda target, wired=False, portal=None: True if target.path.rstrip('/') == '/eportal/portal/login' else None
        diagnose.network = lambda *a, **kw: {'mode': 'wired', 'wifi': diagnose.WIRED, 'adapter': 'SmokeEth', 'ip': '127.0.0.1'}
        diagnose.portal = lambda wired=None, ip='': url
        diagnose.account = lambda ip, *, wired=None: next(states, '在线')
        result = auth.login('127.0.0.1', adapter='SmokeEth')
        if result != '校方已确认在线' or submitted != ['/eportal/portal/login?smoke=1']:
            raise RuntimeError(f'auth smoke mismatch: result={result!r}, submitted={submitted!r}')
        # Also exercise Playwright timeout error path inside frozen runtime.
        with auth.sync_playwright() as pw:
            browser = pw.chromium.launch(**runtime.browser_options(pw), args=['--no-proxy-server'], timeout=15000)
            context = browser.new_context(service_workers='block', accept_downloads=False)
            page = context.new_page()
            page.set_default_timeout(150)
            try:
                page.locator('#never-exists').wait_for()
            except Exception as exc:
                if isinstance(exc, ModuleNotFoundError):
                    raise
            finally:
                browser.close()
    finally:
        if saved_cred:
            auth.credentials.forget(smoke_target)
        elif not WINDOWS:
            auth.credentials.read = orig_read
        (auth.TARGET, auth.ENABLED, auth.PAUSED, auth.supports_auto_login, auth.allowed, auth._login_request,
         diagnose.network, diagnose.portal, diagnose.account) = orig
        server.shutdown()
        server.server_close()


def main():
    smoke = '--smoke-test' in sys.argv
    if WINDOWS and not system.prepare(smoke):
        return
    app = QApplication(sys.argv)
    if not WINDOWS and not smoke:
        server = system.panel_server(app)
        if server is None:
            return
    app.setApplicationName(tray.TITLE if WINDOWS else 'NaiBox')
    if not WINDOWS:
        app.setDesktopFileName('naibox')
    app.setApplicationVersion(VERSION)
    app.setWindowIcon(QIcon(str(tray.ICON)))
    app.setStyle('Fusion')
    palette = app.palette()
    for role, color in [(QPalette.Window,'#f5f6f8'), (QPalette.Base,'white'), (QPalette.Text,INK),
                        (QPalette.WindowText,INK), (QPalette.Button,'white'), (QPalette.ButtonText,INK),
                        (QPalette.Highlight,BLUE), (QPalette.HighlightedText,'white')]:
        palette.setColor(role,QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)
    window = Dashboard()
    if WINDOWS:
        system.taskbar_icon(window)
    elif not smoke:
        system.watch_panel(server, window)
    if smoke:
        import os
        from tempfile import TemporaryDirectory
        import traceback
        window.close()
        if not window.windowIcon().availableSizes():
            sys.exit(1)
        try:
            with TemporaryDirectory() as profile:
                with campus.sync_playwright() as pw:
                    campus.PROFILE = Path(profile)
                    with campus.open_profile(pw, headless=True) as context:
                        if context.pages[0].evaluate('1 + 1') != 2:
                            sys.exit(1)
                _smoke_auth_login(profile)
        except Exception:
            detail = traceback.format_exc()
            log_file = os.environ.get('NAIBOX_SMOKE_LOG')
            if log_file:
                Path(log_file).write_text(detail, encoding='utf-8')
            sys.stderr.write(detail)
            sys.exit(1)
        return
    window.guide.initialize()
    window.show()
    app.exec()
