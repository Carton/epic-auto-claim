# Epic 免费游戏领取（bridge 方案）

不用 WebDriver 驱动原生 Firefox 161，过 Cloudflare 后在商店里走真实购买流程；遇到 hCaptcha 时截图交给视觉模型 API（OpenAI 兼容接口，`data/config.json` 的 `vision` 段配置），用 X11 真实鼠标作答。2026-11-27 用它首次领取成功（Bread and Fred：结账 + hCaptcha；Firestone：点 Get 直接领取）。

## 文件

| 文件 | 作用 |
| --- | --- |
| `claim.py` | 领取脚本，定时任务的入口（`data/run-epic bridge`）。流程：启动浏览器 → 确认登录 → 取本周 `FREE NOW` 列表 → 逐个打开商品页 → 已在库则跳过 → 点 Get → 有验证码就解 → 核对结账为 0 元 → Add to library → 有验证码就解 → 核实 In Library。 |
| `solve.py`、`vision.py` | hCaptcha 解题：弹窗截图叠百分比网格，发给视觉模型，返回目标外接框，换算成页面坐标后真实点击/拖拽。模型和 key 在 `data/config.json` 的 `vision` 段。 |
| `mon.py` | 页面内监视：监听 hCaptcha 和结账发给页面的 postMessage，判断验证码是打开、通过、过期还是失败。 |
| `br.py` | 桥接客户端：启动/关闭 Xvfb(`:84`) 和 Firefox、导航、求值、按文字找元素、真实点击、截图。 |
| `ext/`、`host.py`、`build.sh` | Firefox 扩展 "Epic Bridge" 及其原生消息宿主。扩展由 Firefox 安装目录里的 autoconfig（`defaults/pref/autoconfig.js`、`epic-bridge.cfg`）在每次启动时以临时扩展加载；`build.sh` 写 `~/.mozilla/native-messaging-hosts/epic_bridge.json`。 |
| `hc.py`、`cap.py`、`burst.py`、`xclick2.py`、`xdrag.py` | 手动调试验证码时用的辅助命令。 |
| `check.py` | 静态检查：语法，以及函数用到的全局名是否都存在。改完脚本后跑一次 `./check.py`。 |
| `run/` | 运行期产物：`firefox.log`、`bridge.log`、socket、Xauthority 等。`claim.log` 和 `state.json`（每个游戏的结果和订单号）在本目录根部。 |

## 必须知道的几件事

- **只能这样启动浏览器。** 这个 profile（`data/browser-release`）能过 Cloudflare 的组合是：原生 Firefox 161 + 真实 profile + 本机代理（写在 profile 的 `user.js` 里；作者环境走低延迟地区节点，是否需要取决于出口 IP 与
  账号区域）。用 Playwright、geckodriver 或别的浏览器打开它会触发挑战并失败。
- **输入必须是真实鼠标事件**（xdotool）。页面里的 `element.click()` 过不了 hCaptcha 和 Turnstile。
- **hCaptcha 每个挑战只有 120 秒**，从 `challenge-ready` 起算，分页也算在内。答错会报 `Challenge Retry Failed`，随后页面自动重开一个新挑战；超时（`challenge-expired`）不会自动重开，要重新点触发按钮。
- **结账单会过期。** `confirm-order` 返回 404 就是 `purchaseToken` 旧了，关掉弹窗重新点 Get 即可。
- 本体免费的游戏（如 Firestone）点 Get 走 `quick-purchase`，不弹结账也不弹验证码。
- **登录会自愈。** 只要一年期的 `REFRESH_EPIC_EG1` 或 "记住登录" 的 `EPIC_SSO_RM` 还有效，页面加载时会自动续出会话。万一页面停在未登录视图，`claim.py` 会走 "Sign in → Confirm Your Account → 点账户卡片"（不需要密码）。两者都失败才需要人工登录。
- 解题用 `data/config.json`（0600，已被 `data/*` 规则整体忽略）里 `vision` 段配置的视觉模型 API（OpenAI 兼容格式；`./vision.py test` 验证连通）。只在真的出现验证码时才会调用，key 永不入库。
- **模型选型**：默认 `gpt-6.1-terra`（`data/config.json` 的 `vision.model`）。真实历史挑战图上的严格逐对评分（`./eval_models.py [MODEL…]`，题集在 `run/captcha-testset/`，从 Firefox 缓存恢复、逐项人工裁定基准，**不入库**，多余动作/拖错起点都会 FAIL）：gpt-4o 1/7，gpt-6.1-terra 7/7（3.1–5.5 秒）；gpt-6-luna、gpt-6.2-sol（$2/M，terra 的两倍）、gpt-6.2-astra（$8/M）在宽松评分下全对但更慢或更贵；没有 gpt-6.2-terra 这个型号，terra 是 6.1 代。terra 最便宜且最快，对 120 秒挑战时限余量最大。

## 运维

- **定时任务**：cron 每分钟调 `data/epic-cron`，开关是文件 `data/epic-claim-enabled`（创建即启用，删除即暂停），间隔 22 小时 + 0–30 分钟随机。调度日志在 `data/epic-cron.log`，领取日志在 `data/bridge/claim.log`。
- **手动跑一次**：`./data/run-epic bridge`。只看状态不领取：`python3 data/bridge/claim.py --list`。只领指定游戏：`python3 data/bridge/claim.py <slug>`。
- **人工登录或旁观**：`./data/run-epic manual-bridge-login` 会在同一个 profile 上开浏览器并提供 noVNC（`127.0.0.1:16084`，密码在 `data/epic-vnc-bridge-password`），最长等 60 分钟，检测到登录成功后自动收尾并立即领取一次。本地执行 `ssh -L 16084:127.0.0.1:16084 <vps>` 后访问 `http://127.0.0.1:16084/vnc.html`。它和自动领取共用锁 `data/epic-release.lock`，不会同时运行。
- **通知**：如果存在可执行的 `data/bridge/notify.sh`，每次运行结束会用两个参数调用它（标题、正文）。
- 退出码：`0` 全部目标游戏都已在库；`1` 有游戏没领到（或整体超时）；`2` 没能开始（浏览器、代理、Cloudflare、登录被阻塞）。`epic-cron` 对 `2` 在 3 小时后重试，`1` 和超时（50 分钟被杀）在 6 小时后重试，其余情况按 22 小时排期。
- 扩展的加载依赖 Firefox 安装目录里的 autoconfig 两个文件，`./build.sh` 会（重新）生成它们，新环境装完 runtime 后执行一次即可。
