# 开发与打包

在 Windows x64 上使用 Python 3.14，以下命令均在仓库根目录执行。

## 运行源码

~~~powershell
py -3.14 -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
.venv/Scripts/python.exe -m playwright install chromium
.\NaiBox.cmd
~~~

入口为 `src/control.pyw`。单次诊断用 `.venv/Scripts/python.exe src/diagnose.py`，前台监测用 `.venv/Scripts/python.exe src/monitor.py`，停止时追加 `--stop`。

源码版使用 Chromium，浏览器配置位于 `%LOCALAPPDATA%\SEU-WLAN\SelfService`，日志和开关仍保存在仓库根目录。发布版使用 Edge，数据目录见[使用手册](guide.md)。两版共用 Windows 凭据和偏好。切换前关闭登录后启动并完全退出旧版，新版需另行启用自动认证并登录自助服务。从 v1.0.0 源码升级后，请重新设置登录后启动，以使用新的脚本路径。

## 测试与构建

~~~powershell
.venv/Scripts/python.exe -m pip install -r requirements-build.txt
.venv/Scripts/python.exe -m unittest -v
.venv/Scripts/python.exe scripts/build.py
~~~

测试使用模拟页面和临时凭据。构建会重建 `dist/NaiBox`，在中文临时目录解压 ZIP 并检查面板、图标和 Edge。成功后在 `dist/` 生成 ZIP 和 SHA-256 校验文件。程序未做代码签名。[第三方组件声明](licenses/README.md)随包分发。

发布包使用标准 ZIP Deflate 最高压缩级别，保留 Playwright 自带的 Node 和驱动，调用系统 Edge。超过 64 MiB 时，构建会提醒并列出压缩后最大的 10 个文件。引入 Qt 网络、图像插件、翻译或 Playwright 开发工具时，请同步检查 `scripts/NaiBox.spec` 的排除项并验证打包后的功能。

## 发布

更新 `src/runtime.py` 中的 `VERSION`，测试后提交并推送 main。给对应提交打同版本的 `v主版本.次版本.修订号` 标签并推送。GitHub Actions 会在 Windows 上复测、构建并创建 Release 草稿。核对说明和附件后发布，保留 `NaiBox-windows-x64.zip` 文件名以便首页直链生效。

## Linux / Ubuntu 运行源码

需要 Python 3.10+ 以及系统工具 `network-manager`（`nmcli`）、`curl`、`iputils-ping`；可选安装 `iw`（获取速率与频段详情）和 `gir1.2-appindicator3-0.1` 或 `gir1.2-ayatanaappindicator3-0.1`（轻量化系统托盘，未安装时自动降级为纯后台监测）。

~~~bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-linux.txt
.venv/bin/python -m playwright install chromium
./NaiBox.sh
~~~

- **依赖隔离**：`requirements.txt` 保持仅服务于 Windows 构建；Ubuntu/Linux 请使用 `requirements-linux.txt`。
- **凭据存储**：自动认证通过 `keyring` 严格使用系统密钥环（GNOME Keyring / KWallet），不落盘明文密码。
- **低资源监测**：后台 `src/monitor.py` 不加载 Qt 或 Playwright；实时网速直接读取 `/sys/class/net`，Wi-Fi 状态查询始终使用 `--rescan no`，断开/重连事件通过阻塞式 `nmcli monitor` 监听，不扫描 `journalctl` 日志。
- **浏览器回退**：优先使用 Playwright 自带 Chromium；未安装时会自动回退到系统中非 Snap 安装的 Chrome 或 Edge。
- **测试命令**：`QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest -v`。
