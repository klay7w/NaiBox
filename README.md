<h1 align="center">NaiBox</h1>

<p align="center">东南大学校园网工具箱 · 自动认证、断线重连、网络监测与账单查询</p>

<p align="center">
  <a href="https://github.com/klay7w/NaiBox/releases/latest/download/NaiBox-windows-x64.zip"><img src="assets/download-windows.svg" alt="下载 Windows x64 v1.0.4 免安装版"></a>
  <a href="https://github.com/klay7w/NaiBox/releases/download/linux-v1.1.0-beta.3/NaiBox-linux-x64-v1.1.0-beta.3.tar.xz"><img src="assets/download-linux.svg" alt="下载 Linux x64 v1.1.0-beta.3 测试版"></a>
  <a href="https://github.com/klay7w/NaiBox/releases/download/openwrt-v1.0.0-beta.1/NaiBox-OpenWrt-v1.0.0-beta.1.zip"><img src="assets/download-openwrt.svg" alt="下载 OpenWrt v1.0.0-beta.1 测试版"></a>
</p>

<p align="center">
  <a href="docs/guide.md">Windows 使用手册</a>　·　<a href="docs/linux.md">Linux 安装指南</a>　·　<a href="docs/openwrt.md">OpenWrt 安装指南</a>　·　<a href="https://github.com/klay7w/NaiBox/issues">反馈问题</a>
</p>

![NaiBox 的网络、账户和统计面板，均为模拟数据](assets/preview.png)

## 快速开始

- **Windows 10 / 11**　完整解压 ZIP，双击 `NaiBox.exe`。自动认证和账户查询需要 Microsoft Edge，密码保存在 Windows 凭据管理器中。
- **Linux**　在使用 NetworkManager 的桌面上解压 `.tar.xz`，进入 NaiBox 目录运行 `./NaiBox`。浏览器和密钥环配置见 [Linux 安装指南](docs/linux.md)。
- **OpenWrt**　需要使用 `apk` 的固件。先将路由器的无线客户端连接到 **SEU-WLAN**，再按 [OpenWrt 安装指南](docs/openwrt.md) 安装，在 LuCI 的「服务 → NaiBox」中完成配置。

按「快速上手」连接 **SEU-WLAN** 并完成认证，按需开启监测、自动重连和自动认证。

桌面版可在「设置 → 快速上手」重新查看引导。关闭窗口后，已开启的监测会继续运行，点击托盘图标可重新打开面板。

## 👥 Contributors

<a href="https://github.com/klay7w" title="@klay7w · 创建并维护 NaiBox，负责桌面端开发和版本发布。"><img src="https://avatars.githubusercontent.com/u/102399230?v=4&amp;s=80" width="80" alt="@klay7w"></a>
<a href="https://github.com/Supernova239" title="@Supernova239 · PR #2 — 修复 Windows 11 中文环境下的无线网卡识别和频段显示问题，让手动认证在检测失败时仍可使用。"><img src="https://avatars.githubusercontent.com/u/184941957?v=4&amp;s=80" width="80" alt="@Supernova239"></a>
<a href="https://github.com/bbbeimian" title="@bbbeimian · PR #3 — 贡献 Linux 桌面适配、实时断线监听和浏览器兼容改进，并在 Ubuntu 20.04 校园网环境中实测。"><img src="https://avatars.githubusercontent.com/u/169110582?v=4&amp;s=80" width="80" alt="@bbbeimian"></a>

---

非官方项目 · [MITNC-1.0](LICENSE)
