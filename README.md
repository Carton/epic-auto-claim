# epic-auto-claim

[中文说明](README.zh-CN.md)

Automatically claims **Epic Games Store's weekly free games** on a local Linux machine
or a headless VPS after the initial manual login. A vanilla Firefox is driven through a local
extension bridge (no WebDriver, so `navigator.webdriver` stays false), every click is a real
X11 mouse event, so Cloudflare lets the browser through, and the hCaptcha puzzles Epic throws in are
solved by sending grid-overlaid screenshots to a vision model and clicking the boxes it
returns.

Forked from [vogler/free-games-claimer](https://github.com/vogler/free-games-claimer)
(AGPL-3.0). This fork keeps only the Epic flow: upstream's Playwright-based claimer had
stopped getting past Cloudflare, so it was replaced by the bridge approach above. The other
platform claimers, the Docker/CI setup and the whole Node dependency stack are gone — what
remains is a handful of Python files (their only third-party dependency is Pillow), a small
Firefox extension and two scheduler scripts.

**Status:** in daily use on its author's VPS since 2026-11-27; the first fully unattended
claims succeeded that day. Expect hCaptcha to rotate its puzzle types now and then — the
solver is scored against a regression set of recorded challenges
(`data/bridge/eval_models.py`) and the model is one config line.

## How it works

```
cron (every minute) ──▶ data/epic-cron ──▶ data/run-epic bridge ──▶ data/bridge/claim.py
                                                                     │
   Xvfb ◀────────────────── data/bridge/br.py ────────────────────────┘
     │ real X11 mouse events                │ Unix socket (no WebDriver)
     ▼                                      ▼
 Firefox 161 (real profile) ◀── extension ──▶ native messaging host
     │
     └─ hCaptcha screenshots ──▶ vision model (any OpenAI-compatible API)
```

- `claim.py` walks the store: free-games page → product page → **Get** → (solve captcha) →
  verify the checkout is **0** → **Add to library** → (solve captcha) → confirm **In
  Library**. Free-to-play titles are claimed by Get directly, no checkout.
- Login self-heals from long-lived cookies whenever a page loads; if the session is truly
  dead the run exits and asks for the one-time `manual-bridge-login`.
- Every hCaptcha challenge has a hard 120-second limit, so solving is automated and
  time-budgeted end to end.

## Local setup (recommended)

These steps target x86-64 Debian or Ubuntu with Python 3.10 or later. The project uses its own
Xvfb display (default `:84`) and a separate Firefox profile. On Windows, the same steps
can be tried inside a WSL 2 Linux distribution. The scripts require Linux `/proc` and
X11 utilities. Native Windows and macOS setup is currently undocumented.

### 1. Install the runtime

```bash
sudo apt update
sudo apt install git python3 python3-pil util-linux xauth xvfb xdotool x11vnc websockify novnc
git clone https://github.com/Carton/epic-auto-claim.git
cd epic-auto-claim
```

Download official 64-bit Linux Firefox and install the libraries described in
[Mozilla's Linux install guide](https://support.mozilla.org/en-US/kb/install-firefox-linux).
Extract the tarball to a directory your user can write to, such as `~/.local/opt/firefox/`.
From the repository root, run the following as the same user who will run the project.
`build.sh` registers the bridge in the Firefox install and in that user's home directory.

```bash
export EPIC_RUNTIME=/
export EPIC_FIREFOX="$HOME/.local/opt/firefox/firefox"
test -x "$EPIC_FIREFOX" && ./data/bridge/build.sh
```

Adjust `EPIC_FIREFOX` to the extracted binary. Use `EPIC_RUNTIME=/` with system packages
because the scripts append `usr/bin/Xvfb` and `usr/bin/xdotool`. If manual login reports an
unsupported Unix socket option, check that `x11vnc -opts` lists `-unixsock` and
`websockify --help` lists `--unix-target`.

### 2. Prepare a dedicated Firefox profile

```bash
install -d -m 700 data/browser-release
```

Store the vision model configuration in `data/config.json` with mode `0600`.
[Configuration notes (Chinese)](data/bridge/README.md#必须知道的几件事)

Firefox connects directly by default. If your environment requires an HTTP proxy, set
`data/browser-release/user.js` to a proxy address reachable from the Linux environment
where Firefox runs.

```js
user_pref("network.proxy.type", 1);
user_pref("network.proxy.http", "127.0.0.1");
user_pref("network.proxy.http_port", 7890);
user_pref("network.proxy.ssl", "127.0.0.1");
user_pref("network.proxy.ssl_port", 7890);
```

### 3. Log in locally

With those environment variables still set, run `./data/run-epic manual-bridge-login`.
When it reports `noVNC ready`, open `http://127.0.0.1:16084/vnc.html` in your local
browser. Read the temporary VNC password from the printed file path in a second terminal.
Sign in to Epic in the browser window. The script waits up to 60 minutes and closes noVNC
before starting one claim run when it detects a successful login.

### 4. Enable scheduling if needed

With cron installed and running, create `data/epic-claim-enabled` and add the following
lines using `crontab -e`. Replace the example paths with your own absolute paths. Cron
checks once a minute whether a run is due. Delete the enable file to pause scheduling.

```cron
EPIC_RUNTIME=/
EPIC_FIREFOX=/home/YOUR_USER/.local/opt/firefox/firefox
* * * * * /home/YOUR_USER/epic-auto-claim/data/epic-cron
```

Scheduled runs require the machine and cron to stay up. A stopped WSL instance or a
powered-off PC will miss runs.

## Headless VPS setup (advanced)

Install the runtime and prepare the configuration on the VPS using the same local setup
steps. Connect from your own computer with SSH port forwarding, then run the same manual
login command in the SSH session.

```bash
ssh -o ExitOnForwardFailure=yes -L 127.0.0.1:16084:127.0.0.1:16084 your-user@your-vps
# Set the same environment variables on the VPS, then run from the repository root.
./data/run-epic manual-bridge-login
```

Open `http://127.0.0.1:16084/vnc.html` on your computer and read the temporary password
in a second SSH session. If you set `EPIC_NOVNC_PORT` on the VPS, match the SSH
forwarding destination to it. Keep both endpoints on loopback. Scheduling follows the
same local steps.

For the extracted Debian runtime layout, copy `data/runtime/` from a machine of the same
architecture or extract the necessary .deb packages into `data/runtime/linux/usr/`. The
default paths, when `EPIC_RUNTIME` and `EPIC_FIREFOX` are unset, are
`data/runtime/linux/` and `data/runtime/firefox-release/current/firefox`. The extracted
Xvfb can use `data/runtime/xvfb-xkb-path.so` to locate its XKB data. When the shim is
missing and GCC is available, `build.sh` can compile it from
`data/bridge/xvfb-xkb-path.c`.

## Operations

- **Run now / list / single game**
  `./data/run-epic bridge` · `python3 data/bridge/claim.py --list` ·
  `python3 data/bridge/claim.py <slug>`
- **Logs & results** `data/epic-cron.log` (scheduler), `data/bridge/claim.log` (claim run),
  `data/bridge/state.json` (per-game status, order ids)
- **Exit codes** `0` everything in the library · `1` some claim failed · `2` could not start
  (browser/proxy/login). The cron wrapper retries after 6 h (1, timeout) or 3 h (2) instead
  of waiting the full cycle.
- **Captcha model** change `data/config.json → vision.model`;
  `python3 data/bridge/eval_models.py <model> …` scores candidates against recorded real
  challenges (ground truth adjudicated by hand).
- **Deep-dive docs** (file reference, hard constraints, debugging tricks):
  [data/bridge/README.md](data/bridge/README.md) — Chinese.

## Known constraints

The noVNC port defaults to 16084. If needed, set `EPIC_NOVNC_PORT` on the VPS and match the
SSH forwarding destination to that port. Keep both tunnel endpoints on loopback.

The solver reads screenshots of a fixed Xvfb layout (1280×900, display `:84`,
`EPIC_DISPLAY` overridable). The popup coordinates in
`data/bridge/solve.py` are tied to Epic's current popup design and may need updating when
Epic redesigns. hCaptcha rotates puzzle types — when a new type shows up repeatedly, extend
the prompt and the regression set instead of trusting a single model.

## License

AGPL-3.0, inherited from the upstream project — see [LICENSE](LICENSE). This fork is
modified relative to upstream (by Carton, 2026); the changes are the git history of this
repository.
