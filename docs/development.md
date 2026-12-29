# 开发与打包

桌面版代码位于 `desktop/src/`。`common/` 和 `ui/` 由两个平台共用，`windows/` 和 `linux/` 分别处理系统操作。Linux 的依赖、测试和打包见 [Linux 桌面测试版](linux.md)。

以下 Windows x64 命令使用 Python 3.14，均在仓库根目录执行。

## 运行源码

~~~powershell
py -3.14 -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
.venv/Scripts/python.exe -m playwright install chromium
.\NaiBox.cmd
~~~

入口为 `desktop/src/control.pyw`。根目录的 `src/` 保留旧快捷方式和登录启动项使用的入口。单次诊断用 `.venv/Scripts/python.exe src/diagnose.py`，前台监测用 `.venv/Scripts/python.exe src/monitor.py`，停止时追加 `--stop`。

源码版使用 Chromium，浏览器配置位于 `%LOCALAPPDATA%\SEU-WLAN\SelfService`，日志和开关仍保存在仓库根目录。发布版使用 Edge，数据目录见[使用手册](guide.md)。两版共用 Windows 凭据和偏好。切换前关闭登录后启动并完全退出旧版，新版需另行启用自动认证并登录自助服务。从 v1.0.0 源码升级后，请重新设置登录后启动，以使用新的脚本路径。

## 测试与构建

~~~powershell
.venv/Scripts/python.exe -m pip install -r requirements-build.txt
.venv/Scripts/python.exe -m unittest -v
.venv/Scripts/python.exe desktop/scripts/build.py
~~~

测试使用模拟页面和临时凭据。构建会重建 `dist/NaiBox`，在中文临时目录解压 ZIP 并检查面板、图标和 Edge。成功后在 `dist/` 生成 ZIP 和 SHA-256 校验文件。程序未做代码签名。[第三方组件声明](licenses/README.md)随包分发。

发布包使用标准 ZIP Deflate 最高压缩级别，保留 Playwright 自带的 Node 和驱动，调用系统 Edge。超过 64 MiB 时，构建会提醒并列出压缩后最大的 10 个文件。引入 Qt 网络、图像插件、翻译或 Playwright 开发工具时，请同步检查 `desktop/scripts/NaiBox.spec` 的排除项并验证打包后的功能。

## 发布

Windows 发布时更新 `desktop/src/runtime.py` 中的 Windows 版本号，测试后提交并推送 main。给对应提交打 `windows-v主版本.次版本.修订号` 标签并推送。原有的 `v1.0.4` 等标签仍然有效。GitHub Actions 会在 Windows 上复测、构建并创建 Release 草稿。核对说明和附件后发布为 Latest，保留 `NaiBox-windows-x64.zip` 文件名以便首页直链生效。

Linux 单独更新同一文件中的 Linux 版本号和 Linux 安装指南。Beta 3 的标签为 `linux-v1.1.0-beta.3`。手动创建 GitHub Release，勾选 **This is a pre-release**，附上 `NaiBox-linux-x64-v1.1.0-beta.3.tar.xz` 和校验文件。等真实 Linux 桌面验证校园网连接、认证、重连和账户查询后，再构建 `linux-v1.1.0` 正式版。

OpenWrt 按[发布说明](openwrt.md)使用 `openwrt-v1.0.0-beta.1` 形式的标签，主包为 `NaiBox-OpenWrt-v1.0.0-beta.1.zip`。Linux 和 OpenWrt 的版本号应与附件名一致，发布时不要设为 Latest。

先上传附件，再发布 Release。**Update download badges** 会按平台选择有主包的最高版本，自动将徽章和下载链接提交到默认分支，并将 Latest 保留给 Windows 正式版。仅推送标签或保存草稿不会更新徽章。若发布后才补传主包，或通过其他工作流的 `GITHUB_TOKEN` 发布，可在 Actions 中手动运行该工作流补同步。
