# NaiBox for OpenWrt v1.0.0-beta.1 测试版

路由器负责自动认证、断线重连和网络监测。电脑关机后服务仍可运行。管理页面在 LuCI 的「服务 → NaiBox」。

**仅在 OpenWrt 25.12.7 x86/64 虚拟机验证，尚待实际路由器和校园网测试。** 请遵守校园网接入规定。欢迎在 [Issues](https://github.com/klay7w/NaiBox/issues) 反馈型号、固件、上联方式和复现步骤。请勿提交账号、密码或配置备份。

## 安装

1. 确认固件使用 `apk`，LuCI 已开启 HTTPS。仅有 `opkg` 的固件无法安装。请先保留可用的有线管理通道。
2. 在 OpenWrt 中将无线客户端（STA）连接到 **SEU-WLAN**，绑定到独立、自动启动的 IPv4 接口（默认 `wwan`）。需要 wpa_supplicant 提供 ubus control。插件不接管普通有线 WAN，也不修改 LAN、防火墙或无线配置。
3. 下载并解压 `NaiBox-OpenWrt-v1.0.0-beta.1.zip`。把两个 APK、`naibox-test.pem` 和 `SHA256SUMS` 放在路由器的同一临时目录。在该目录通过 SSH 执行以下命令。安装依赖需要联网，测试公钥仅用于本次本地安装。

~~~sh
sha256sum -c SHA256SUMS || exit 1
apk update && apk add curl ca-bundle ucode ucode-mod-fs ucode-mod-ubus ucode-mod-uci luci-base rpcd-mod-ucode rpcd-mod-iwinfo || exit 1
apk --no-network --repositories-file /dev/null --keys-dir "$PWD" add ./naibox-1.0.0_beta1-r1.apk ./luci-app-naibox-1.0.0_beta1-r1.apk || exit 1
rm -f /tmp/luci-indexcache*
/etc/init.d/rpcd reload
~~~

## 首次使用

重新登录 LuCI，打开「服务 → NaiBox」。在「设置」核对上联接口，按「网络 → 快速上手」操作。

1. 确认路由器已连接 SEU-WLAN。
2. 需要手动认证时，请让浏览器所在设备通过这条上联访问学校门户。引导可在监测关闭时只读查询认证状态，登录后稍等约 15 秒即可刷新。
3. 开启底栏「后台监测」。需要开机运行时，在「设置」中开启「开机启动监测」。
4. 按需开启「自动重连」和「自动认证」。首次启用自动认证时输入一卡通号和校园网密码。保存也会开启后台监测并恢复自动认证。

**仅在可信路由器的 HTTPS 管理页保存密码。** 路由器将凭据明文保存在 `/etc/naibox.credentials`，仅 root 可读写（0600）。关闭自动认证会保留凭据，删除请到「设置 → 自动认证账号 → 管理」。

- 只想监测时关闭自动重连和自动认证。OpenWrt 自身的 Wi-Fi 行为仍由系统控制。
- 「断开」会影响使用这条上联的全部设备，手动连接或重启前插件暂停重连。「••• → 注销校园网」会先暂停自动认证至少 30 分钟，再由你到学校页面确认。
- 「统计」使用路由器内存日志，每份约 512 KiB，保留两份，重启清空。页面最多分析 4000 条记录，7、14、30 天是筛选范围，实际可能只保留数小时。短时断线可能被漏记。日志含 IP 和接入点标识，反馈时请使用「记录 → 报修」导出的脱敏报告。

## 账户查询（可选）

自动认证和重连无需电脑工具。要查询余额、流量、账单和设备，在电脑的私人目录解压 `NaiBox-OpenWrt-Account-v1.0.0-beta.1.zip`。保留目录结构，关闭其他 NaiBox 查询窗口，在 Python 3.10 或更新版本的虚拟环境中执行以下命令。

~~~sh
python -m pip install -r requirements.txt
python -m playwright install chromium
python openwrt/account.py
~~~

在学校页面完成统一认证，将当前目录生成的 `NaiBox-account-*.json` 导入 LuCI「账户」。数据仅在当前浏览器页面读取，刷新后清空。文件包含账单和设备摘要，不含密码、Cookie、主机名和完整 MAC。请勿分享，用后删除。重新查询时再次运行脚本。浏览器登录状态使用本机桌面源码版的自助服务配置。

## 兼容性预检（可选）

解压 `NaiBox-OpenWrt-Check.zip`，或使用仓库中的 [compat.sh](../openwrt/tests/compat.sh)。把脚本放在自己的路由器 `/tmp` 目录，用已有的局域网 SSH 连接执行 `sh /tmp/compat.sh`。无需安装插件或开放远程管理。

脚本只查询固件、架构、工具、驱动和本地控制接口，不主动联网、修改配置或输出账号、IP、MAC 和 SSID。若 `STA control objects` 为 0，请先启用无线客户端并检查 wpad 和驱动。预检结果不能代替校园网实测。

## 恢复策略

一般每轮完成后等待 10 秒，确认账号离线且外网不可用时等待 4 秒。网关、学校认证状态和 Microsoft Connect Test 使用目标无线 IPv4，主站异常时另查百度和学校首页。

- 持续两轮无线断开时，仅请求该 STA 重关联。关联后持续 60 秒没有 IPv4 时请求续租。网关无响应且校内外持续至少 60 秒无法连接时尝试重关联。自动恢复操作在同一服务进程内间隔至少 5 分钟。高延迟、TLS 错误本身不会触发重连。接口被停用、SSID 不匹配、存在多个候选时不接管。
- 同一接口和 IP 连续两轮被学校确认为离线，且外网探测均失败，提交前再核对账号状态、网卡和 IP。只向 w.seu.edu.cn 的 HTTPS 门户提交，密码通过标准输入交给 curl。两次认证至少间隔 5 分钟，服务重启后仍保留冷却。上次提交未确认成功时暂停，待手动登录并确认在线或更新凭据。
- 状态不明时检查路由器时间、证书、DNS、上联名和无线模式，运行 `logread -e naibox` 查看日志。

## 只使用命令行

在 SSH 中用编辑器写入两行，第一行是纯数字一卡通号，第二行是密码，使用 LF 换行。只做监测时，跳过凭据文件，将下方 auth 和 reconnect 两项设为 0。

~~~sh
umask 077
touch /etc/naibox.credentials
chmod 600 /etc/naibox.credentials
vi /etc/naibox.credentials
uci set naibox.main.network='wwan'
uci set naibox.main.enabled='1'
uci set naibox.main.auth='1'
uci set naibox.main.reconnect='1'
uci commit naibox
/etc/init.d/naibox enable
/etc/init.d/naibox restart
logread -e naibox
~~~

## 停用与卸载

在设置中先删除凭据，再关闭监测。命令行可执行下面的操作，只有确定不再使用时才删除文件。

~~~sh
/etc/init.d/naibox stop
/etc/init.d/naibox disable
apk del luci-app-naibox naibox
rm -f /etc/naibox.credentials /etc/naibox.paused /etc/naibox.last /var/run/naibox.hold /var/run/naibox.log /var/run/naibox.log.1
/etc/init.d/rpcd reload
~~~

## 从仓库构建和复测

将 openwrt 复制到对应 OpenWrt SDK 的 package/naibox，在配置中选中 naibox 与 luci-app-naibox。以下命令从仓库根目录运行，SDK 指向本地 SDK 路径。构建机使用 esbuild 0.28.2 压缩 JS 和 CSS，省略 NAIBOX_ESBUILD 仍能构建未压缩版本。换压缩选项时先清理旧编译结果。

~~~sh
make -C "$SDK" defconfig
make -C "$SDK" package/naibox/clean
make -C "$SDK" package/naibox/compile NAIBOX_ESBUILD=esbuild V=s
python3 -m pip install zopfli==0.4.1
python3 openwrt/package.py "$SDK"
~~~

打包脚本使用 SDK 目录内已准备好的 private-key.pem 和 public-key.pem，签名后重新压缩并校验两个 APK，生成主包、可选账户工具包、只读预检包及各自的 SHA-256 校验文件。自行构建请使用自己的密钥。私钥不得上传。构建工具不需要安装到路由器。发布前核对 Makefile、本文安装命令和 LuCI 回归测试中的版本，并使用最终 APK 复测。

openwrt/tests/lab.sh、smoke.sh 和 portal.cgi 仅适用于全新、无外网、带 mac80211_hwsim 的隔离 QEMU 实验环境，会改写测试机网络、证书及测试凭据。测试盘提供离线源、两个签名包、公钥和临时证书。模拟门户与网关使用虚拟 STA 本机地址，延迟不代表校园网。将虚拟机 LAN 的 HTTPS 仅转发至本机 18443，完成脚本测试后，在仓库根目录运行 python openwrt/tests/dashboard.py --first-run --controls --screenshots。该测试使用空密码的临时测试机，忽略本机测试证书错误并修改测试凭据。不得对真实路由器执行。

### 开发机预览

已配置下述实验环境的 Windows 开发机可双击 [OpenWrt.cmd](../openwrt/tests/OpenWrt.cmd)。等待约一分钟，启动器会自动打开临时 Chromium 窗口，进入 OpenWrt 的 LuCI 面板并载入虚构的账户、设备和账单。可以试用四个页面，在「网络」里断开、连接、暂停认证，或在「统计」里查看记录。关闭体验窗口后自动丢弃虚拟机快照。

请勿输入真实凭据。演示中的 SEU-WLAN、认证门户和网关都在本机，浏览器仅允许访问本机测试服务，测速、报修等外链不开放。路由器界面中的「外网可用」只表示模拟探测成功。虚拟机没有桥接电脑的无线网卡。测试 LuCI 使用空密码，管理端口仅监听本机 127.0.0.1:18443，运行期间其他本机进程也能访问。不要在共享电脑上运行。

要自动验证掉线恢复、认证冷却、错密保护及页面操作，在仓库根目录的 PowerShell 执行下面的命令，约需 5 分钟。体验和回归一次只能运行一个。

~~~powershell
.\openwrt\tests\OpenWrt.cmd test
~~~

这个入口复用本机 WSL Ubuntu 的 ~/.local/share/naibox-openwrt/ 下的 openwrt.img、tools/ 与 payload/ 离线软件源，以及本仓库 Windows .venv 中的 Playwright、Chromium 和 PySide6。启动时按 dist/openwrt/SHA256SUMS 校验和选择两个 APK 与公钥，临时生成测试证书。修改插件后先重新构建和更新清单。单独复制启动器或安装包到其他电脑无法还原实验环境。

### 发布约定

OpenWrt 独立使用 `openwrt-v1.0.0-beta.1` 标签，GitHub Release 标为 Pre-release，保留 Windows 的 Latest。测试更新使用 beta.2 等新标签。请等真实路由器通过校园网认证、意外掉线恢复、主动断开、重启和持续运行验证后再发布 1.0.0 正式版。
