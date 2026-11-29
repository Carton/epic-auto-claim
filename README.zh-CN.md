# epic-auto-claim

[English](README.md)

在无头 VPS 上自动领取 Epic Games Store 每周免费游戏：原生 Firefox 由本地扩展桥接驱动、真实
X11 鼠标输入、hCaptcha 截图交给视觉模型作答——以此通过 Cloudflare 和验证码，全程无人值守。

在无头 VPS 上自动领取 Epic Games Store 每周免费游戏：原生 Firefox 由本地扩展桥接驱动、真实
X11 鼠标输入、hCaptcha 截图交给视觉模型作答——以此通过 Cloudflare 和验证码，全程无人值守。

Fork 自 [vogler/free-games-claimer](https://github.com/vogler/free-games-claimer)（AGPL-3.0）。相对上游的改进：

- 原方案的 Playwright 驱动始终过不了 Cloudflare，换成**本地扩展桥接的原生 Firefox**（无 WebDriver 痕迹）+ 真实鼠标事件；
- 上游依赖整个 Node/Playwright/Docker 工具链，这里只剩**零依赖的 Python（仅标准库）+ 一个 Firefox 扩展 + 两个调度脚本**；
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
| `data/runtime/linux`、`data/runtime/firefox-release` | 浏览器运行时；autoconfig 由 `data/bridge/build.sh` 生成 |
| `data/config.json` | 视觉模型 API key（0600，gitignored） |
| `data/bridge/claim.log`、`data/bridge/state.json`、`data/bridge/run/` | 日志、结果、运行产物 |

运维细节（文件说明、已知约束、退出码、题集评测）见 `data/bridge/README.md`。

## 部署（新 VPS）

1. 运行时随仓库走：`data/runtime/linux`（Xvfb、x11vnc、websockify、xdotool 等自带）与
   `data/runtime/firefox-release`。
2. `./data/bridge/build.sh` —— 生成 Firefox autoconfig 与 native-messaging-hosts 注册。
3. `data/config.json` 填视觉模型 key，`python3 data/bridge/vision.py test` 验证连通。
4. profile（`data/browser-release/`）的 `user.js` 指向本机代理 `127.0.0.1:7890`（Mihomo）。
5. 首次登录：`ssh -L 16084:127.0.0.1:16084 <vps>`，跑 `./data/run-epic manual-bridge-login`，
   在 noVNC 里登录一次，脚本检测到后自动开始领取。
6. 启用调度：`touch data/epic-claim-enabled`，crontab 加
   `* * * * * <repo>/data/epic-cron`。

迁移时通过私有渠道传输浏览器会话（`data/browser-release/`）。
