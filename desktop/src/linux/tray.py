"""Qt requires the tray event loop on the process's main thread."""
import subprocess
from datetime import datetime

from common.tooltip import TITLE, describe
from linux.system import open_log
from runtime import ICON, PANEL


def run(worker, log, latest):
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

    app = QApplication([])
    app.setApplicationName('NaiBox')
    app.setDesktopFileName('naibox')
    app.setQuitOnLastWindowClosed(False)
    icon = QSystemTrayIcon(QIcon(str(ICON)))
    menu = QMenu()

    def open_panel():
        subprocess.Popen(PANEL, start_new_session=True)

    menu.addAction('打开 NaiBox', open_panel)
    menu.addAction('查看诊断日志', lambda: open_log(log))
    icon.setContextMenu(menu)
    icon.activated.connect(lambda reason: open_panel() if reason == QSystemTrayIcon.Trigger else None)
    icon.show()

    def update():
        if not worker.is_alive():
            app.quit()
        icon.setToolTip(describe(latest(), datetime.now(), details=True))

    timer = QTimer()
    timer.timeout.connect(update)
    timer.start(500)
    app.exec()
    icon.hide()
