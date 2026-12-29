# NaiBox Linux 桌面测试版

面向使用 NetworkManager 的 x86_64 Linux 桌面。先在系统中连接一次 SEU-WLAN，保存无线配置。程序只操作已保存且能确认 SSID 的配置。多个匹配配置无法区分时，请先在系统设置中选择目标网络。

## 运行测试包

Ubuntu 20.04、22.04 和 24.04 的 x86_64 桌面共用一个 Beta 3 压缩包，无需安装 Python 或 Node.js。将压缩包和同名校验文件放在 Linux 文件系统的同一目录，校验通过后解压到新目录，避免混入旧版动态库。

~~~sh
sha256sum -c NaiBox-linux-x64-v1.1.0-beta.3.tar.xz.sha256
tar -xf NaiBox-linux-x64-v1.1.0-beta.3.tar.xz
cd NaiBox
./NaiBox
~~~

自动认证和账户查询优先使用 Playwright 对应版本的 Chromium，其次尝试系统 Chrome、Edge 或 Chromium，最后尝试 Snap 版。若缺少浏览器或系统浏览器不兼容，退出面板后运行一次 `./setup.sh`。脚本联网安装一份 Chromium 供两项功能共用，随后在临时浏览器配置中检查面板和浏览器。脚本不修改系统软件包。若浏览器仍缺少系统库，可在支持的发行版上运行 `./_internal/playwright/driver/node ./_internal/playwright/driver/package/cli.js install-deps chromium`。该命令可能请求管理员权限。

Ubuntu 桌面缺少诊断、密钥环工具或中文字体时，可运行 `sudo apt install iw curl iputils-ping libsecret-tools fonts-wqy-zenhei`。不要用 sudo 运行 NaiBox。

Ubuntu 20.04 上，Playwright 会提示该系统不在官方支持范围内。`setup.sh` 会选择 Ubuntu 22.04 使用的同一份 Linux x64 Chromium，安装后自动验证能否启动。若从源码安装，请在该系统上执行 `PLAYWRIGHT_HOST_PLATFORM_OVERRIDE=ubuntu22.04-x64 python -m playwright install --no-shell chromium`。

## 运行源码

在仓库根目录执行。以下命令以 Ubuntu 22.04 x86_64 为例。需要 Python 3.10 或更高版本。WSL 与 Windows 使用独立的虚拟环境。

~~~sh
sudo apt install python3-venv iw curl iputils-ping libsecret-tools libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxkbcommon-x11-0 libgl1 libegl1 fonts-wqy-zenhei
python3 -m venv ~/.venvs/naibox
. ~/.venvs/naibox/bin/activate
python -m pip install -r requirements.txt
python -m playwright install --with-deps --no-shell chromium
./NaiBox.sh
~~~

## 运行条件

- 两种方式都需要桌面图形会话和中文字体。测试包在 Ubuntu 20.04 x86_64 上构建，使用系统的 GLib、图形和字体库，支持 X11 和 Wayland。随包提供的 Wayland 客户端库只供 NaiBox 使用，无需替换系统库。无线功能依赖 NetworkManager 和 nmcli，诊断使用 curl 和 iputils-ping。无线设置使用 gnome-control-center 或 nm-connection-editor。
- 自动认证通过 libsecret-tools 的 secret-tool 使用桌面 Secret Service。需要可用且已解锁的密钥环，例如 GNOME Keyring。不可用时不会把密码写入文件。自助服务登录状态单独保存在 Chromium 配置目录中。
- 数据默认保存在 `~/.local/share/NaiBox/`，登录后启动项为 `~/.config/autostart/naibox.desktop`。更换程序路径后请重新设置自启动。部分桌面需要启用托盘扩展，无法显示托盘时可重新启动面板管理监测。
- 同一用户的同一图形会话只打开一个面板。再次启动或点击托盘图标会请求恢复已有窗口。Wayland 桌面可能限制应用主动抢占焦点。

## 无线诊断与历史

- 后台通过 `nmcli monitor` 监听连接变化，用配置 UUID 核实校园网。监听不可用时回退到系统日志，账户状态仍定期采样。
- 「连接详情」用 `iw dev … link` 读取当前收发链路速率，从 MCS 标志识别 802.11n、ac、ax、be。数值会随信号和驱动变化，和实际下载速度含义不同。驱动未报告或读取时接入点发生变化，未知字段显示为「—」。
- 「网络体检」显示当前 NetworkManager 配置的随机硬件地址策略。跟随系统设置时无法仅凭配置确定本次连接是否更换了地址。
- 「统计」合并助手记录和当前用户能读取的 NetworkManager 日志，最多查询近 30 天内最近 5000 条激活与状态变化记录。只纳入能通过配置 UUID 确认属于 SEU-WLAN 的连接、失败和断开事件。已删除的配置、日志轮转和权限限制可能导致历史记录不完整。没有系统日志时仍可查看助手采样。
- WSL 通常仅有虚拟网卡，无法用它验证真实的 SEU-WLAN 接入、断线重连和认证。

## 测试与打包

通用包在 Ubuntu 20.04 x86_64 上构建，使用 uv 管理的 CPython 3.11、Qt 6.9.3 和 Playwright Chromium。系统自带的 Python 3.8 版本过低。构建环境需要 `binutils`、`xz-utils`、`curl`、`dpkg` 和上述桌面运行库。脚本会从 Ubuntu 软件仓库下载并校验 Wayland 客户端和 libffi8，缓存在 `work/linux-compat/`。构建时会检查 glibc 版本要求，并解压验证窗口、图标和 Chromium。

在已安装 uv 的构建机上，从仓库根目录执行。测试使用模拟登录页面和随机命名的临时凭据，需要可用的密钥环。无图形会话时可用 `xvfb-run -a` 运行界面测试和构建。

~~~sh
uv venv --managed-python --python 3.11 ~/.venvs/naibox-build
. ~/.venvs/naibox-build/bin/activate
uv pip install -r requirements-build.txt
python -m playwright install --no-shell chromium
python desktop/src/control.pyw --diagnose
python -m unittest -v
sh desktop/scripts/build-linux.sh
~~~

前台监测使用 `python desktop/src/control.pyw --monitor`，停止时追加 `--stop`。构建输出为 `dist/NaiBox-linux-x64-v<版本号>.tar.xz` 和同名的 SHA-256 校验文件，包内不含 Chromium 和个人数据。
