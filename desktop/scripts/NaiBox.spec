# PyInstaller configuration for the Windows desktop application.
from pathlib import Path

root = Path(SPECPATH).parent
icon = str(root.parent / 'assets' / 'NaiBox.ico')
a = Analysis([str(root / 'src' / 'control.pyw')], datas=[(icon, '.')],
             hiddenimports=['win32timezone'],
             excludes=['PySide6.QtNetwork', 'win32ui', 'linux'])
# Windows, Fusion style, raster widgets and ICO files. SVGs use QtSvg directly.
plugins = {'qwindows.dll', 'qico.dll'}
a.binaries = [item for item in a.binaries
              if Path(item[0]).name not in {'opengl32sw.dll', 'Qt6Network.dll'}
              and ('plugins' not in Path(item[0]).parts or Path(item[0]).name in plugins)]
# No QTranslator, browser downloads, trace viewer, recorder or TypeScript tooling.
unused = ('PySide6/translations/', 'playwright/driver/package/.local-browsers/',
          'playwright/driver/package/bin/', 'playwright/driver/package/lib/tools/',
          'playwright/driver/package/lib/vite/', 'playwright/driver/package/types/')
a.datas = [item for item in a.datas if not Path(item[0]).as_posix().startswith(unused)]
exe = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name='NaiBox',
          console=False, icon=icon, upx=False)
app = COLLECT(exe, a.binaries, a.datas, name='NaiBox', upx=False)
