"""Linux desktops provide the standard system libraries. Keep Qt's XCB extras."""
from pathlib import Path

root = Path(SPECPATH).parent
a = Analysis([str(root / 'src' / 'control.pyw')], excludes=['windows'],
             datas=[(str(root.parent / 'assets' / 'NaiBox.ico'), '.')])
a.exclude_system_libraries(['libxcb-*', 'libxkbcommon*', 'libX11-xcb*', 'libmpdec*', 'libffi*'])

# Fusion widgets use ICO and SVG. Keep both desktop backends, input methods and tray support.
unused = ('PySide6/Qt/plugins/generic/', 'PySide6/Qt/plugins/egldeviceintegrations/',
          'PySide6/Qt/plugins/networkinformation/', 'PySide6/Qt/plugins/tls/',
          'PySide6/Qt/lib/libQt6EglF')
a.binaries = [item for item in a.binaries if not item[0].startswith(unused)
              and ('/platforms/' not in item[0] or item[0].endswith(('libqxcb.so', 'libqwayland-generic.so', 'libqwayland-egl.so')))
              and ('/imageformats/' not in item[0] or item[0].endswith(('libqico.so', 'libqsvg.so')))]
# PyInstaller stores the symlinks for the EGLFS libraries in the data list.
unused = ('libQt6EglF', 'PySide6/Qt/translations/', 'playwright/driver/package/.local-browsers/',
          'playwright/driver/package/bin/',
          'playwright/driver/package/types/', 'playwright/driver/package/lib/tools/',
          'playwright/driver/package/lib/vite/')
a.datas = [item for item in a.datas if not item[0].startswith(unused)]
exe = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name='NaiBox', upx=False)
app = COLLECT(exe, a.binaries, a.datas, name='NaiBox', upx=False)
