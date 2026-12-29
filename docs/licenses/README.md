# Third-party components in the desktop packages

NaiBox uses the unmodified Qt and Qt for Python shared libraries (PySide6 Essentials and Shiboken) under LGPL v3. Windows uses version 6.12.1 and Linux uses version 6.9.3. The accompanying GPL v3 and LGPL v3 texts apply to these components. The shared libraries are separate files under `_internal` and can be replaced with compatible builds.

- Windows [Qt source archives](https://download.qt.io/archive/qt/6.12/6.12.1/) and [Qt for Python source](https://code.qt.io/cgit/pyside/pyside-setup.git/tree/?h=v6.12.1)
- Linux [Qt source archives](https://download.qt.io/archive/qt/6.9/6.9.3/) and [Qt for Python source](https://code.qt.io/cgit/pyside/pyside-setup.git/tree/?h=v6.9.3)
- [Qt for Python third-party notices](https://doc.qt.io/qtforpython-6/licenses.html)

The build copies the Python license and the license files shipped by the Python runtime dependencies into this folder. Node.js and Playwright driver notices are in `_internal/playwright/driver` and its `package` subfolder.

The Linux build includes the Wayland 1.20 client and libffi 3.4.2 from Ubuntu 22.04. See `libwayland-client0.txt` and `libffi8.txt` in the package's licenses directory.
