# epic-auto-claim

[English](README.md)

在本地 Linux 机器上自动领取 Epic Games Store 每周免费游戏，也可部署到无头 VPS。
原生 Firefox 由本地扩展桥接驱动（无 WebDriver 痕迹）、真实 X11 鼠标输入、hCaptcha 截图
交给视觉模型作答——以此通过 Cloudflare 和验证码，全程无人值守。

Fork 自 [vogler/free-games-claimer](https://github.com/vogler/free-games-claimer)（AGPL-3.0）。相对上游的改进：

- 原方案的 Playwright 驱动始终过不了 Cloudflare，换成**本地扩展桥接的原生 Firefox**（无 WebDriver 痕迹）+ 真实鼠标事件；
- 上游依赖整个 Node/Playwright/Docker 工具链，这里只剩 **Python 脚本（唯一第三方依赖是 Pillow）+ 一个 Firefox 扩展 + 两个调度脚本**；
- 上游的登录/领取需要人工介入验证码，这里用**视觉模型 API 自动解题**（模型一行配置可换，带真实验证码回归题集评测）；
- 领取结果有明确校验（结账必须 0 元、订单回执、In Library 复核），调度有按退出码区分的重试策略，登录失效提供 noVNC 人工登录→自动接管的闭环。

其它平台的 claimer 未被使用，均已移除；现方案见 `data/bridge/`（2026-11 首次自动领取成功并持续运行）。

## 工作方式

- **调度**：cron 每分钟调 `data/epic-cron`，按 `data/epic-next-run` 每 **22 小时 + 随机抖动**
  执行一次 `data/run-epic bridge`（超时 50 分钟）。退出码 2（浏览器/代理/登录被阻塞）3 小时
  重试，1（领取失败）与超时 6 小时重试。开关文件 `data/epic-claim-enabled`，删除即暂停。
- **领取**：`data/bridge/claim.py` —— 周免列表 → 商品页 → Get →（有验证码则解题）→ 结账校验
  0 元 → Add to library →（有验证码则解题）→ 核实 In Library；本体免费游戏点 Get 直接领取。
- **验证码**：`solve.py` 给弹窗叠百分比网格 → `vision.py`（OpenAI 兼容接口，key 在
  `data/config.json`，永不入库）返回目标外接框 → 真实鼠标点击。
- **登录**：长效 cookie 页面加载时自愈；彻底失效时 `data/run-epic manual-bridge-login` 打开
  noVNC 人工登录一次，脚本检测到登录后自动收尾并立即领取，之后恢复全自动。

## 布局

| 路径 | 内容 |
| --- | --- |
| `data/bridge/` | 全部实现：`br.py`（桥接客户端）、`claim.py`、`solve.py`+`vision.py`、`mon.py`、`ext/`+`host.py`（扩展与宿主）、`manual_login.py`、`eval_models.py`（模型评测） |
| `data/epic-cron`、`data/run-epic` | 调度脚本（两个模式：bridge / manual-bridge-login） |
| `data/runtime/linux`、`data/runtime/firefox-release` | 浏览器运行时（**不入库**，获取方式见部署）；autoconfig 由 `data/bridge/build.sh` 生成 |
| `data/config.json` | 视觉模型 API key（0600，gitignored） |
| `data/browser-release/` | 已登录的 Firefox profile（gitignored，含代理 user.js） |
| `data/bridge/claim.log`、`data/bridge/state.json`、`data/bridge/run/` | 日志、结果、运行产物 |

运维细节（文件说明、已知约束、退出码、题集评测）见 [`data/bridge/README.md`](data/bridge/README.md)。

## 本地部署（推荐）

以下以本机 x86-64 Debian 或 Ubuntu 为例，需要 Python 3.10 或更新版本。项目会启动独立的
Xvfb（默认 `:84`）和 Firefox profile，因此本机的 GNOME、KDE 或浏览器日常配置都无需改动。Windows 也可尝试在
WSL 2 的 Linux 发行版中运行这些命令。脚本依赖 Linux 的 `/proc` 和 X11 工具，原生
Windows 和 macOS 尚无部署步骤。

### 1. 安装运行时

```bash
sudo apt update
sudo apt install git python3 python3-pil util-linux xauth xvfb xdotool x11vnc websockify novnc
git clone https://github.com/Carton/epic-auto-claim.git
cd epic-auto-claim
```

按 [Mozilla 的 Linux 安装说明](https://support.mozilla.org/en-US/kb/install-firefox-linux)下载
官方 Linux 64 位 Firefox 并安装所需系统库。将 tarball 解压到自己的可写目录，例如
`~/.local/opt/firefox/`。然后在仓库根目录执行下面的命令。使用安装和运行项目的同一个
普通用户执行 `build.sh`，它会在 Firefox 安装目录和当前用户的主目录中注册桥接组件。

```bash
export EPIC_RUNTIME=/
export EPIC_FIREFOX="$HOME/.local/opt/firefox/firefox"
test -x "$EPIC_FIREFOX" && ./data/bridge/build.sh
```

路径与示例不同时修改 `EPIC_FIREFOX`。系统包布局需要 `EPIC_RUNTIME=/`，因为脚本会向
这个目录追加 `usr/bin/Xvfb` 和 `usr/bin/xdotool`。如果人工登录报错不认识 Unix Socket
参数，检查 `x11vnc -opts` 是否列出 `-unixsock`，以及 `websockify --help` 是否列出
`--unix-target`。

### 2. 准备独立 profile

```bash
install -d -m 700 data/browser-release
```

将视觉模型配置保存在 `data/config.json` 中，文件权限设为 `0600`。
[配置说明](data/bridge/README.md#必须知道的几件事)

Firefox 默认直连。若环境需要 HTTP 代理，可按下例创建 `data/browser-release/user.js`。

```bash
cat > data/browser-release/user.js <<'EOF'
user_pref("network.proxy.type", 1);
user_pref("network.proxy.http", "127.0.0.1");
user_pref("network.proxy.http_port", 7890);
user_pref("network.proxy.ssl", "127.0.0.1");
user_pref("network.proxy.ssl_port", 7890);
EOF
```

将地址和端口改为运行 Firefox 的 Linux 环境能访问的代理。

### 3. 从本机完成首次登录

在保留上述环境变量的终端运行 `./data/run-epic manual-bridge-login`。看到
`noVNC ready` 后直接用本机浏览器打开 `http://127.0.0.1:16084/vnc.html`。在另一个本机
终端读取脚本打印路径中的临时 VNC 密码。在 noVNC 的 Firefox 窗口中手动登录 Epic。脚本最多
等待 60 分钟，检测到登录后会关闭 noVNC 并启动一次领取任务。

### 4. 按需启用调度

安装并启动系统 cron 后，执行 `touch data/epic-claim-enabled`，用 `crontab -e` 添加下面
三行。把示例路径替换成自己的绝对路径。cron 每分钟检查一次是否到达下次执行时间。删除开关
文件即可暂停。

```cron
EPIC_RUNTIME=/
EPIC_FIREFOX=/home/YOUR_USER/.local/opt/firefox/firefox
* * * * * /home/YOUR_USER/epic-auto-claim/data/epic-cron
```

定时任务依赖宿主开机且 cron 在运行。Windows 关机或 WSL 实例停止时，本地任务不会执行。

## 无头 VPS 部署（进阶）

先在 VPS 上按本地步骤安装运行时并准备配置。登录时从自己的电脑建立 SSH 隧道，然后在
SSH 会话里运行同一个 `manual-bridge-login` 入口。

```bash
ssh -o ExitOnForwardFailure=yes -L 127.0.0.1:16084:127.0.0.1:16084 your-user@your-vps
# 在 VPS 上设置与本地步骤相同的环境变量，再从仓库根目录运行
./data/run-epic manual-bridge-login
```

在自己的电脑上打开 `http://127.0.0.1:16084/vnc.html`，通过第二个 SSH 会话读取临时密码。
需要调整 VPS 监听端口时，设置 `EPIC_NOVNC_PORT`，并同步更新隧道的远端目标端口。
两端都绑定回环地址。VPS 调度步骤与本地相同。

如果环境使用解包的 Debian 运行时，可在同架构机器之间复制 `data/runtime/`，或按
`data/runtime/linux/usr/` 的结构解包相应的 .deb。该布局通常配合
`data/runtime/firefox-release/current/firefox` 使用；未设置 `EPIC_RUNTIME` 和
`EPIC_FIREFOX` 时，脚本即采用这两条默认路径。解包版 Xvfb 依赖的 XKB 路径由
`data/runtime/xvfb-xkb-path.so` 适配。文件缺失且已安装 GCC 时，`build.sh` 会从
`data/bridge/xvfb-xkb-path.c` 编译它。

## 已知约束

noVNC 默认端口为 16084。VPS 上可用 `EPIC_NOVNC_PORT` 改端口，同时调整 SSH 隧道的远端端口。
隧道两端均使用回环地址。

解题读的是固定 Xvfb 布局（1280×900，显示号 `:84`，可用 `EPIC_DISPLAY` 覆盖）的截图。
`solve.py` 里的弹窗坐标与 Epic 当前弹窗设计绑定，改版时需要更新。
hCaptcha 会轮换题型——新题型反复出现时，优先扩展提示词与回归题集，而不是迷信单一模型。

## 许可

AGPL-3.0（继承自上游），见 [LICENSE](LICENSE)。本 fork 相对上游有修改，修改内容即本仓库的
git 历史（2026-11，Carton）。
