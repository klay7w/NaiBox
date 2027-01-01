"""Compact controls and charts for the SEU-WLAN panel."""
from datetime import datetime, timedelta
import math

from PySide6.QtCore import Qt, QRectF, QPoint, QPointF, QSize, QVariantAnimation, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import QColor, QPainter, QPen, QLinearGradient, QPainterPath, QFont, QPixmap, QIcon
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QTabBar, QMenu, QComboBox,
                               QVBoxLayout, QWidget, QToolButton, QToolTip, QSizePolicy)

from common import health
import runtime
from runtime import WINDOWS

TEXT_FONTS = "'Microsoft YaHei UI'" if WINDOWS else "'WenQuanYi Zen Hei', 'Noto Sans CJK SC', 'Source Han Sans SC', 'sans-serif'"
NUMBER_FONT = 'Segoe UI' if WINDOWS else 'Ubuntu'

INK = '#20252d'
MUTED = '#697382'
GREEN = '#098461'
BLUE = '#236be3'
COLORS = {'green': '#10a577', 'orange': '#db8a23', 'blue': BLUE, 'red': '#df534e'}
SERIES = [BLUE, '#8b60db', '#dc8520', GREEN, BLUE]
STYLE = f'QWidget {{ color:#20252d; font:13px {TEXT_FONTS}; }}' + '''
QWidget#base { background:#f5f6f8; }
QFrame#top {background:#fafbfc; border-bottom:1px solid #e6e8ed;}
QFrame#card {background:white; border:1px solid #e5e8ee; border-radius:13px;}
QFrame#rule {background:#edf0f3;}
QMenu {background:#fff; border:1px solid #dde1e7; border-radius:12px; padding:5px;}
QMenu::item {padding:7px 21px 7px 10px; border-radius:7px; color:#282d36;}
QMenu::item:selected {background:#ecf2fb;color:#1855af;}
QMenu::item:disabled {color:#a1a8b3;}
QMenu::icon {padding-left:7px;}
QMenu::separator {height:1px;background:#edf0f3;margin:4px 7px;}
QLabel {background:transparent;}
QPushButton, QComboBox, QLineEdit {background:#fff; border:1px solid #e0e4eb; border-radius:7px; padding:5px 10px;}
QLineEdit {padding:8px 10px;}
QComboBox {font-size:12px; color:#414955; background:#f2f4f7; border:1px solid transparent; padding:4px 6px 4px 9px;}
QComboBox:focus {border-color:#c4d8f5;}
QComboBox::drop-down {border:0; width:22px;}
QComboBox::down-arrow {width:0px;height:0px;}
QToolButton {color:#707886; border:0; border-radius:9px; padding:3px; font-size:12px;}
QToolButton:hover, QPushButton:enabled:hover, QComboBox:hover {background:#f2f5fa;}
QToolButton:checked {color:#236be3; background:#e9f1ff; font-weight:600;}
QPushButton#link, QPushButton#activity, QPushButton#metric {border:0; background:transparent; padding:3px 0;}
QPushButton#link {color:#236be3; font-size:12px;}
QPushButton#link[online="true"]:enabled:!hover:!focus {color:#697382;}
QPushButton#link:enabled:hover, QPushButton#activity:enabled:hover, QPushButton#metric:hover {background:#f2f6fd;}
QPushButton#metric:checked {background:#f2f6fd;}
QPushButton#primary {background:#246de6; color:white; border:1px solid #246de6;}
QPushButton#primary:hover {background:#1759cc;}
QPushButton:disabled, QPushButton#link:disabled {color:#939ba7;}
QLineEdit:focus {border:1px solid #80acff;}
QScrollArea, QScrollArea > QWidget > QWidget {border:0; background:transparent;}
QScrollBar:vertical {width:5px; background:transparent;}
QScrollBar::handle:vertical {background:#c9ced6; border-radius:2px; min-height:24px;}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height:0px;}
QListWidget {border:none; background:white; outline:0;}
QListWidget::item {padding:7px; border-radius:6px;}
QListWidget::item:hover {background:#f6f8fb;}
QListWidget::item:selected {background:#eaf2ff; color:#205bc1;}
QListWidget#accountList::item {padding:9px 7px; border-bottom:1px solid #eef0f4; border-radius:0;}
QListWidget#accountList::item:selected {background:#eff5ff; border-radius:8px; border:0;}
QToolTip {background:#20252d; color:white; padding:5px; border:0;}
'''

PATHS = {
    '选中': 'M4 12l5 5L20 6',
    '下拉': 'M5 9l7 7 7-7',
    '设备': 'M3 4h18v12H3z M8 20h8 M12 16v4',
    '手机': 'M7 2h10q1 0 1 2v16q0 2-1 2H7q-1 0-1-2V4q0-2 1-2 M11 19h2',
    '网络': 'M2 8Q12 0 22 8 M5.5 12Q12 6.7 18.5 12 M9 16Q12 13.6 15 16 M12 19h.01',
    '统计': 'M4 20V11h3v9z M10.5 20V4h3v16z M17 20V8h3v12z',
    '账户': 'M12 3a4 4 0 1 1 0 8a4 4 0 1 1 0-8 M4 21v-2q0-5 8-5t8 5v2z',
    '设置': 'M4 6h6m4 0h6 M4 12h10m4 0h2 M4 18h3m4 0h9 M10 6a2 2 0 1 0 4 0a2 2 0 1 0 -4 0 M14 12a2 2 0 1 0 4 0a2 2 0 1 0 -4 0 M7 18a2 2 0 1 0 4 0a2 2 0 1 0 -4 0',
    '认证': 'M12 2l8 3v6q0 7-8 11-8-4-8-11V5z M8.8 11.5l2.2 2.2 4.5-4.5',
    '重连': 'M3 5v5h5 M21 19v-5h-5 M3 10a9 9 0 0 1 17-2 M21 14a9 9 0 0 1-17 2',
    '信号': 'M4 19v-2 M9 19v-6 M14 19V9 M19 19V5',
}


def icon(key, color=MUTED):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{PATHS[key]}" '
           f'fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>')
    pix = QPixmap(64,64)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    return QIcon(pix)


class Segments(QTabBar):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(34)
        self.setExpanding(True)
        self.setMouseTracking(True)
        self.slide = QVariantAnimation(self)
        self.slide.setDuration(220)
        self.slide.setEasingCurve(QEasingCurve.OutCubic)
        self.slide.valueChanged.connect(lambda _:self.update())
        self.previous = 0
        self.currentChanged.connect(self.move_thumb)

    def tabSizeHint(self,index):
        return QSize(80,34)

    def move_thumb(self,index):
        QToolTip.hideText()
        start = self.slide.currentValue() if self.slide.state()==self.slide.State.Running else float(self.previous)
        self.previous = index
        self.slide.stop()
        if self.isVisible():
            self.slide.setStartValue(start)
            self.slide.setEndValue(float(index))
            self.slide.start()

    def paintEvent(self,event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#e6e8ed'))
        p.drawRoundedRect(QRectF(self.rect()),9,9)
        thumb = QRectF(self.tabRect(self.currentIndex())).adjusted(2,2,-2,-2)
        if self.slide.state()==self.slide.State.Running:
            thumb.moveLeft(2+self.slide.currentValue()*self.width()/self.count())
        p.setBrush(QColor(30,42,63,24))
        p.drawRoundedRect(thumb.translated(0,1),7,7)
        p.setBrush(Qt.white)
        p.setPen(QColor('#8ab6fa' if self.hasFocus() else '#d9dce3'))
        p.drawRoundedRect(thumb,7,7)
        hovered = self.tabAt(self.mapFromGlobal(self.cursor().pos())) if self.underMouse() else -1
        font = self.font()
        for i in range(self.count()):
            active = i==self.currentIndex()
            font.setWeight(QFont.DemiBold if active else QFont.Normal)
            p.setFont(font)
            p.setPen(QColor(INK if active or i==hovered else MUTED))
            p.drawText(self.tabRect(i),Qt.AlignCenter,self.tabText(i))


class Popup(QMenu):
    def __init__(self,anchor):
        super().__init__(anchor)
        self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(120 if isinstance(anchor,QMenu) else max(148,anchor.width()))
        self.offset = QPoint()

    def open_at_button(self):
        QToolTip.hideText()
        anchor = self.parentWidget()
        screen = anchor.screen().availableGeometry().adjusted(6,6,-6,-6)
        corner = anchor.mapToGlobal(QPoint(0,0))
        size = self.sizeHint()
        x = max(screen.left(),min(corner.x()+anchor.width()-size.width(),screen.right()-size.width()))
        y = corner.y()+anchor.height()+5
        above = y+size.height()>screen.bottom() and corner.y()-size.height()>screen.top()
        if above:
            y = corner.y()-size.height()-5
        self.offset = QPoint(0,6 if above else -6)
        self.popup(QPoint(x,y))
        self.aboutToHide.connect(self.deleteLater)

    def showEvent(self,event):
        super().showEvent(event)
        parent = self.parentWidget()
        if isinstance(parent,QMenu):
            self.offset = QPoint(6 if self.x()<parent.x() else -6,0)
        self.setWindowOpacity(0)
        for prop,initial,final,ms in [(b'windowOpacity',0.,1.,140),
                                      (b'pos',self.pos()+self.offset,self.pos(),220)]:
            animation = QPropertyAnimation(self,prop,self)
            animation.setStartValue(initial)
            animation.setEndValue(final)
            animation.setDuration(ms)
            animation.setEasingCurve(QEasingCurve.OutCubic)
            animation.start(QPropertyAnimation.DeleteWhenStopped)


class Picker(QComboBox):
    def __init__(self, items, index=0):
        super().__init__()
        self.addItems(items)
        self.setCurrentIndex(index)
        self.setCursor(Qt.PointingHandCursor)
        self.chevron = icon('下拉')

    def paintEvent(self,event):
        super().paintEvent(event)
        p = QPainter(self)
        self.chevron.paint(p,self.width()-20,(self.height()-14)//2,14,14)

    def showPopup(self):
        menu = Popup(self)
        for i in range(self.count()):
            action = menu.addAction(self.itemText(i))
            if i==self.currentIndex():
                action.setIcon(icon('选中',BLUE))
                menu.setActiveAction(action)
            action.triggered.connect(lambda checked=False,i=i:self.setCurrentIndex(i))
        menu.aboutToHide.connect(self.hidePopup)
        menu.open_at_button()


def nav_button(name, callback):
    b = QToolButton()
    b.setText(name)
    glyph = icon(name)
    glyph.addPixmap(icon(name,BLUE).pixmap(64,64), QIcon.Normal, QIcon.On)
    b.setIcon(glyph)
    b.setIconSize(QSize(21,21))
    b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
    b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    b.setCheckable(True)
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(callback)
    return b


def symbol(name):
    w = QLabel()
    w.setPixmap(icon(name).pixmap(16,16))
    return w


def rule(layout):
    line = QFrame()
    line.setObjectName('rule')
    line.setFixedHeight(1)
    layout.addWidget(line)


class Switch(QPushButton):
    def __init__(self, name, callback):
        super().__init__()
        self.setAccessibleName(name)
        self.setCursor(Qt.PointingHandCursor)
        self.setCheckable(True)
        self.setFixedSize(34,22)
        self.clicked.connect(callback)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(1 if self.isEnabled() else .5)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(BLUE if self.isChecked() else '#c8ced8'))
        p.drawRoundedRect(QRectF(1,2,32,18),9,9)
        p.setBrush(QColor('white'))
        p.drawEllipse(QPointF(24 if self.isChecked() else 10,11),7,7)
        if self.hasFocus():
            p.setPen(QPen(QColor('#95b8f8'), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(.5,.5,33,21),10,10)
        p.end()


def clock(t, fmt='%H:%M:%S'):
    return datetime.fromtimestamp(t).strftime(fmt)


def label(text='', size=13, color=INK, bold=False, wrap=False):
    result = QLabel(text)
    result.setTextFormat(Qt.PlainText)
    result.setWordWrap(wrap)
    result.setStyleSheet(f'color:{color};font-size:{size}px;font-weight:{600 if bold else 400};')
    return result


def button(text, callback, style=''):
    b = QPushButton(text)
    b.setObjectName(style)
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(callback)
    return b


def box(parent=None, horizontal=False, margin=0, gap=8):
    layout = (QHBoxLayout if horizontal else QVBoxLayout)(parent)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(gap)
    return layout


def card(margin=14):
    panel = QFrame()
    panel.setObjectName('card')
    return panel, box(panel, margin=margin, gap=8)


def row(parent, *items, gap=10):
    layout = box(horizontal=True, gap=gap)
    for item in items:
        if item is None:
            layout.addStretch()
        else:
            layout.addWidget(item)
    parent.addLayout(layout)
    return layout


class Trend(QWidget):
    def __init__(self, mini=False):
        super().__init__()
        self.mini = mini
        if mini:
            self.setFixedHeight(34)
            self.setAttribute(Qt.WA_TransparentForMouseEvents)
        else:
            self.setFixedHeight(147)
        self.setMouseTracking(True)
        self.points = []
        self.hover = None
        self.index = 0
        self.span = 3600
        self.end = datetime.now().timestamp()

    def plot(self, samples, end, span, index, unit=None):
        self.index, self.end, self.span = index, end, span
        self.unit = unit or ['ms','ms','%'][index]
        factor = 8 if unit == 'Mbps' else 1
        self.points = [(r['ts'], None if (n:=r['metrics'][index]) is None else n*factor)
                       for r in samples if end-span <= r['ts'] <= end]
        self.hover = None
        self.update()

    def mouseMoveEvent(self, e):
        if not self.points:
            return
        t = self.end - self.span + (e.position().x()-40) * self.span / (self.width()-62)
        self.hover = min(self.points, key=lambda v: abs(v[0]-t))
        stamp, num = self.hover
        value = '无数据' if num is None else f'{num:.4g} {self.unit}'
        names = ('延迟','抖动','丢包','下载','上传')
        QToolTip.showText(e.globalPosition().toPoint(),f'{clock(stamp)}  {names[self.index]} {value}',self)
        self.update()

    def leaveEvent(self, event):
        self.hover = None
        QToolTip.hideText()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        font = QFont(NUMBER_FONT)
        font.setPixelSize(11)
        p.setFont(font)
        left, top = (3, 4) if self.mini else (40, 13)
        w, h = (self.width()-6, 26) if self.mini else (self.width()-62, self.height()-46)
        vals = [v for _,v in self.points if v is not None]
        peak = max(vals, default=0)
        scale = 100 if self.index == 2 else max(20, math.ceil(peak / (100 if peak > 100 else 20)) * (100 if peak > 100 else 20))
        if self.index >= 3:
            scale = max(.04,math.ceil(peak*25)*.04)
        for i in range(0 if self.mini else 5):
            y = 13+h*i/4
            p.setPen(QPen(QColor('#dce6e3'), 1, Qt.DashLine))
            p.drawLine(QPointF(40,y), QPointF(40+w,y))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(0,y-9,32,18), Qt.AlignRight | Qt.AlignVCenter, f'{scale*(4-i)/4:g}')
            tick = clock(self.end-self.span+i*self.span/4, '%M:%S' if self.span<=60 else '%H:%M')
            p.drawText(QRectF(18+i*w/4,h+21,44,22), Qt.AlignCenter, tick)
        if not vals and not self.mini:
            p.setFont(self.font())
            p.drawText(self.rect(), Qt.AlignCenter, '此时段暂无有效数据')
        color = QColor(SERIES[self.index])
        fill = QLinearGradient(0,top,0,h+top)
        for pos, alpha in [(0,75),(1,4)]:
            tint = QColor(color)
            tint.setAlpha(alpha)
            fill.setColorAt(pos, tint)
        def draw(points):
            if not points:
                return
            path = QPainterPath(points[0])
            for point in points[1:]:
                path.lineTo(point)
            p.setPen(QPen(color, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPath(path)
            path.lineTo(points[-1].x(),h+top)
            path.lineTo(points[0].x(),h+top)
            p.fillPath(path,fill)
            p.setBrush(color)
            p.drawEllipse(points[-1],1.7,1.7)
            p.setBrush(Qt.NoBrush)
        points = []
        prev = 0
        gap = runtime.stale_after() if self.index < 3 else 45
        for ts,v in self.points:
            if v is None or ts-prev > gap:
                draw(points)
                points = []
            if v is not None:
                points.append(QPointF(left + w*(1+(ts-self.end)/self.span),top+h*(1-v/scale)))
            prev = ts
        draw(points)
        if self.hover:
            x = 40 + w*(1+(self.hover[0]-self.end)/self.span)
            p.setPen(QPen(QColor('#819f99'),1,Qt.DashLine))
            p.drawLine(QPointF(x,13),QPointF(x,h+13))
        p.end()


class DailyBars(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(65)
        self.setMouseTracking(True)
        self.setAccessibleName('每日无线断开次数')
        self.counts = []

    def plot(self, first, counts, unit='次', months=None):
        self.first = first
        self.months = months
        self.counts = counts
        self.unit = unit
        self.heat = bool(counts and isinstance(counts[0],list))
        self.setFixedHeight(26+max(84,len(counts)*5) if self.heat else 65)
        self.update()

    def mouseMoveEvent(self,event):
        if self.counts:
            i = min(len(self.counts)-1,int(event.position().x()*len(self.counts)/self.width()))
            suffix = ''
            if self.heat:
                i = min(len(self.counts)-1,int(event.position().y()*len(self.counts)/(self.height()-22)))
                hour = min(23,int(event.position().x()*24/self.width()))
                suffix = f' {hour:02}:00'
                value = self.counts[i][hour]
            else:
                value = self.counts[i]
            day = self.months[i].strftime('%Y/%m') if self.months else (self.first+timedelta(days=i)).strftime('%m/%d')
            info = '无采样' if value is None else f'{value:g} {self.unit}'
            QToolTip.showText(event.globalPosition().toPoint(),f'{day}{suffix}   {info}',self)

    def paintEvent(self,event):
        if not self.counts:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        if self.heat:
            w,h = self.width()/24,(self.height()-22)/len(self.counts)
            for y,values in enumerate(self.counts):
                for x,n in enumerate(values):
                    color = '#edf0f5' if n is None else '#bfddff' if n < 30 else '#669ff7' if n < 120 else '#f2b253' if n < 300 else '#da6159'
                    p.fillRect(QRectF(x*w,y*h,w-1,h-1),QColor(color))
            p.setPen(QColor(MUTED))
            for x in range(0,24,4):
                p.drawText(int(x*w),self.height()-4,f'{x:02}:00')
            return
        step = self.width()/len(self.counts)
        peak = max((n or 0 for n in self.counts)) or 1
        for i,n in enumerate(self.counts):
            if n is None:
                continue
            height = max(2,42*n/peak)
            p.setBrush(QColor(BLUE if n==peak else '#9ac0fc' if n else '#e3e9f1'))
            p.drawRoundedRect(QRectF((i+.13)*step,45-height,.74*step,height),2,2)
        p.setPen(QColor(MUTED))
        font = QFont(NUMBER_FONT)
        font.setPixelSize(11)
        p.setFont(font)
        fmt = '%Y/%m' if self.months else '%m/%d'
        p.drawText(0,61,self.first.strftime(fmt))
        last = self.months[-1] if self.months else self.first+timedelta(days=len(self.counts)-1)
        if last!=self.first:
            p.drawText(QRectF(0,46,self.width(),19), Qt.AlignRight | Qt.AlignVCenter,last.strftime(fmt))
        p.end()


class Node(QWidget):
    def __init__(self, color, first, last):
        super().__init__()
        self.setFixedWidth(18)
        self.color, self.first, self.last = color, first, last

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor('#d8e5e1'), 1.5))
        p.drawLine(9, 11 if self.first else 0, 9, 11 if self.last else self.height())
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(COLORS[self.color]))
        p.drawEllipse(QPointF(9,11), 5,5)
        p.end()


class Replay(QWidget):
    def __init__(self):
        super().__init__()
        layout = box(self, gap=9)
        self.hint = label(wrap=True)
        self.hint.setStyleSheet('background:#f4f7fb; color:#45556e; padding:8px; border-radius:7px;')
        layout.addWidget(self.hint)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(self.scroll, 1)
        self.key = None

    def show_event(self, incident):
        key = (incident.start, incident.kind, len(incident.points)) if incident else ()
        if self.key == key:
            return
        keep = self.key and key and self.key[:2] == key[:2]
        self.key = key
        old = self.scroll.verticalScrollBar().value()
        pane = QWidget()
        layout = box(pane, gap=0)
        if not incident:
            self.hint.setText('此范围内没有相关记录。')
        else:
            hint = health.HINTS[incident.kind]
            if incident.restored:
                steps = []
                if incident.kind == '无线断开' and incident.end:
                    steps.append(f'无线重连 {incident.end-incident.start:.1f} 秒')
                steps.append(f'外网恢复 {incident.restored-incident.start:.1f} 秒')
                if incident.automatic:
                    steps.append('助手已介入')
                hint = '   ·   '.join(steps)
            elif incident.kind == '无线断开' and incident.end:
                hint = '无线已重连，外网恢复未确认'
            if incident.kind == '网关波动':
                delays = [r['metrics'][0] for r in incident.points if r['ts'] >= incident.start
                          and 'metrics' in r and r['metrics'][0] is not None and r['ts'] != incident.end]
                hint = f'60 秒中位数峰值  {max(delays):g} ms' if delays else '无有效回复'
            self.hint.setText(hint)
            self.add_points(layout, health.transitions(incident), incident.restored, 0)
        layout.addStretch()
        self.scroll.setWidget(pane)
        if keep:
            self.scroll.verticalScrollBar().setValue(old)

    def add_points(self, layout, data, restored, offset):
        for i, (r,count) in enumerate(data[offset:offset+60], offset):
            title, detail, color = health.describe(r)
            if count > 1:
                title += f'   ·   {count} 次采样'
                detail = '首次  ' + detail
            if r['ts'] == restored and health.reachable(r):
                title, color = '首次确认外网恢复', 'green'
            line = box(horizontal=True, gap=7)
            when = label(clock(r['ts']), 12, MUTED)
            when.setFixedWidth(61)
            line.addWidget(when, 0, Qt.AlignTop)
            line.addWidget(Node(color, i==0, i==len(data)-1))
            words = box(gap=4)
            words.addWidget(label(title, 13, INK, True, True))
            words.addWidget(label(detail, 12, MUTED, wrap=True))
            words.addSpacing(9)
            line.addLayout(words, 1)
            layout.addLayout(line)
        if len(data) > offset + 60:
            def more():
                b.deleteLater()
                layout.takeAt(layout.count()-1)
                self.add_points(layout, data, restored, offset+60)
                layout.addStretch()
            b = button('显示更多采样', more)
            layout.addWidget(b)
