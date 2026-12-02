# epic-auto-claim

[中文说明](README.zh-CN.md)

Automatically claims **Epic Games Store's weekly free games** on a headless VPS — no human
interaction after the first login. A vanilla Firefox is driven through a local extension
bridge (no WebDriver, so `navigator.webdriver` stays false), every click is a real X11 mouse
event, so Cloudflare lets the browser through, and the hCaptcha puzzles Epic throws in are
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

## Requirements

- A small VPS (2 GB RAM is plenty) with Python 3.10+ and Pillow
  (`python3 -m pip install Pillow`).
- An OpenAI-compatible vision API key. The default model is `gpt-6.1-terra`; a whole claim
  run costs well under one cent of tokens.
- **The browser runtime is not in this repo.** `data/runtime/` (gitignored) holds a vanilla
  Firefox build and the X11 tools the bridge needs (Xvfb, x11vnc, websockify + the noVNC
  assets, xdotool, …) as an extracted package tree, so nothing is installed system-wide.
  Three ways to get it: copy `data/runtime/` from a machine that already runs this; install
  the packages system-wide (`apt install xvfb x11vnc websockify novnc xdotool` plus an
  official Firefox tarball) and point the scripts at them via the `EPIC_RUNTIME`,
  `EPIC_FIREFOX` and `EPIC_DISPLAY` environment variables (see `data/bridge/br.py`); or
  extract the .debs into the same tree layout (that is the author's tree — it needs the
  bundled `xvfb-xkb-path.so` preload, which `br.py` enables automatically when present; the
  shim's source is `data/bridge/xvfb-xkb-path.c` and `build.sh` rebuilds it when missing).
- **The Firefox profile is not in this repo either.** `data/browser-release/` (gitignored)
  holds the logged-in profile. Create it once:
  ```bash
  mkdir -p data/browser-release
  # Optional — only if your setup must go through an HTTP proxy:
  cat > data/browser-release/user.js <<'EOF'
  user_pref("network.proxy.type", 1);
  user_pref("network.proxy.http", "127.0.0.1");
  user_pref("network.proxy.http_port", 7890);
  user_pref("network.proxy.ssl", "127.0.0.1");
  user_pref("network.proxy.ssl_port", 7890);
  EOF
  ```
  (point Firefox at your local HTTP proxy, adjusting host and port; without these lines
  Firefox connects directly) — the first `manual-bridge-login` fills in the rest.

## Setup

```bash
git clone https://github.com/Carton/epic-auto-claim.git
cd epic-auto-claim

# 1. provision data/runtime (see Requirements), then register the extension:
./data/bridge/build.sh
#    writes the Firefox autoconfig (loads the extension at every start) and the
#    native-messaging-host entry for the bridge host

# 2. vision model key — gitignored, chmod 600
cat > data/config.json <<'EOF'
{"vision": {"api_key": "sk-...", "base_url": "https://api.openai.com/v1", "model": "gpt-6.1-terra"}}
EOF
chmod 600 data/config.json
python3 data/bridge/vision.py test        # round-trip check

# 3. first login (once): opens the claim browser under noVNC
ssh -o ExitOnForwardFailure=yes -L 127.0.0.1:16084:127.0.0.1:16084 <vps>
./data/run-epic manual-bridge-login
#    wait for "noVNC ready", then open http://127.0.0.1:16084/vnc.html and enter the VNC
#    password from the temporary file printed by the script (read it in a second SSH session).
#    Log in inside the browser. The script closes noVNC and runs a claim after detecting login.

# 4. schedule: every 22 h + random jitter, one claim per sale cycle
touch data/epic-claim-enabled             # delete this file to pause
crontab -e
#    * * * * *  /path/to/epic-auto-claim/data/epic-cron
```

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
