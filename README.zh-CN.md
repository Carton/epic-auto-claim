# epic-auto-claim

[English](README.md)

在无头 VPS 上自动领取 Epic Games Store 每周免费游戏：原生 Firefox 由本地扩展桥接驱动（无
WebDriver 痕迹）、真实 X11 鼠标输入、hCaptcha 截图交给视觉模型作答——以此通过 Cloudflare
和验证码，全程无人值守。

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

## 部署（新 VPS）

1. **运行时不在仓库里**：`data/runtime/`（gitignored）是解包的 Debian 包树（Xvfb、x11vnc、
   websockify 及 noVNC 静态资源、xdotool 等）+ 官方 Firefox tarball，全部不装进系统。三种获取方式：
   从现有机器整目录复制；或系统安装
   `apt install xvfb x11vnc websockify novnc xdotool` + 官方 Firefox tarball，用
   `EPIC_RUNTIME`、`EPIC_FIREFOX`、`EPIC_DISPLAY` 环境变量指路（见 `data/bridge/br.py`）；
   或按相同目录布局解包 .deb（作者即此方式，需要 `data/runtime/xvfb-xkb-path.so` 这个
   preload，`br.py` 在文件存在时自动启用；shim 源码在 `data/bridge/xvfb-xkb-path.c`，缺失
   时 `build.sh` 会自动重编）。
2. `python3 -m pip install Pillow`（唯一第三方依赖）。
3. `./data/bridge/build.sh` —— 生成 Firefox autoconfig 与 native-messaging-hosts 注册。
4. `data/config.json` 填视觉模型 key，`python3 data/bridge/vision.py test` 验证连通。
5. 准备 profile（`data/browser-release/`，gitignored）。如果需要走代理，把 user.js 指向
   你的本地 HTTP 代理；不需要代理就跳过这段，Firefox 直连：
   ```bash
   mkdir -p data/browser-release
   cat > data/browser-release/user.js <<'EOF'
   user_pref("network.proxy.type", 1);
   user_pref("network.proxy.http", "127.0.0.1");
   user_pref("network.proxy.http_port", 7890);
   user_pref("network.proxy.ssl", "127.0.0.1");
   user_pref("network.proxy.ssl_port", 7890);
   EOF
   ```
   （按你的代理地址和端口调整；不用代理就整段跳过）其余文件首次运行时自动生成。
6. 首次登录时，用 `ssh -o ExitOnForwardFailure=yes -L 127.0.0.1:16084:127.0.0.1:16084 <vps>`
   连接 VPS，运行 `./data/run-epic manual-bridge-login`。看到 `noVNC ready` 后打开
   `http://127.0.0.1:16084/vnc.html`，在另一个 SSH 会话读取脚本打印路径中的临时 VNC 密码。
   进入远程浏览器后登录。脚本最多等待 60 分钟，检测到登录后自动收尾并开始领取。
7. 启用调度：`touch data/epic-claim-enabled`，crontab 加 `* * * * * <repo>/data/epic-cron`。

## 已知约束

noVNC 默认端口为 16084。VPS 上可用 `EPIC_NOVNC_PORT` 改端口，同时调整 SSH 隧道的远端端口。
隧道两端均使用回环地址。

解题读的是固定 Xvfb 布局（1280×900，显示号 `:84`，可用 `EPIC_DISPLAY` 覆盖）的截图。
`solve.py` 里的弹窗坐标与 Epic 当前弹窗设计绑定，改版时需要更新。
hCaptcha 会轮换题型——新题型反复出现时，优先扩展提示词与回归题集，而不是迷信单一模型。

## 许可

AGPL-3.0（继承自上游），见 [LICENSE](LICENSE)。本 fork 相对上游有修改，修改内容即本仓库的
git 历史（2026-11，Carton）。
