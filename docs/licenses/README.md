# Third-party components in the desktop packages

NaiBox uses the unmodified Qt 6.12.1 and Qt for Python 6.12.1 shared libraries (PySide6 Essentials and Shiboken) under LGPL v3. The accompanying GPL v3 and LGPL v3 texts apply to these components. The shared libraries are separate files under `_internal` and can be replaced with compatible builds.

- [Qt source archives](https://download.qt.io/archive/qt/6.12/6.12.1/)
- [Qt for Python source](https://code.qt.io/cgit/pyside/pyside-setup.git/tree/?h=v6.12.1)
- [Qt for Python third-party notices](https://doc.qt.io/qtforpython-6/licenses.html)

The build copies the Python license and the license files shipped by the Python runtime dependencies into this folder. Node.js and Playwright driver notices are in `_internal/playwright/driver` and its `package` subfolder.
