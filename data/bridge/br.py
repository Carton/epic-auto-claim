#!/usr/bin/env python3
"""Client for the Epic Bridge: drive the vanilla Firefox profile through the local extension.

  br.py launch [--url URL]        start Xvfb + vanilla Firefox on the logged-in profile
  br.py ping | tabs | quit
  br.py open URL | nav URL [--tab N] | close [--tab N]
  br.py eval JS [--args JSON] [--tab N] [--world MAIN]
  br.py shot NAME [--tab N]
  br.py cookies                   Epic cookie names and expiry only, never values
  br.py cookies-remove NAME…       delete cookies of the store by name
  br.py rect SELECTOR [--tab N]   element centre in page and screen coordinates
  br.py click SELECTOR [--tab N] [--js]   real mouse click (default) or element.click()

`import br; br.call("eval", code=...)` is the library form used by the automation script.
"""
import argparse
import base64
import json
import os
import signal
import socket
import subprocess
import sys
import time

BRIDGE = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(os.path.dirname(BRIDGE))
RUNTIME = os.path.join(REPO, "data", "runtime")
LINUX = os.environ.get("EPIC_RUNTIME") or os.path.join(RUNTIME, "linux")
FIREFOX = os.environ.get("EPIC_FIREFOX") or os.path.join(RUNTIME, "firefox-release", "current", "firefox")
PROFILE = os.path.join(REPO, "data", "browser-release")
RUN = os.environ.get("EPIC_BRIDGE_RUN") or os.path.join(BRIDGE, "run")
SOCK = os.path.join(RUN, "bridge.sock")
DISPLAY = os.environ.get("EPIC_DISPLAY", ":84")
XAUTHORITY = os.environ.get("EPIC_XAUTHORITY") or os.path.join(RUN, "Xauthority")  # run-epic brings its own display
PIDFILE = os.path.join(RUN, "firefox.pid")
XVFB_PIDFILE = os.path.join(RUN, "xvfb.pid")
STORE = "https://store.epicgames.com"


def call(cmd, timeout=180, **kw):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout + 5)
        s.connect(SOCK)
        s.sendall(json.dumps(dict(kw, cmd=cmd, timeout=timeout)).encode() + b"\n")
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(1 << 20)
            if not chunk:
                break
            buf += chunk
    reply = json.loads(buf)
    if "error" in reply:
        raise RuntimeError(reply["error"])
    return reply.get("result")


def eval_js(code, args=None, tab=None, timeout=180):
    """Evaluate `code` in the page's isolated world; it must `return` JSON-serialisable data."""
    kw = {"code": code, "args": args}
    if tab is not None:
        kw["tabId"] = tab
    try:
        (res,) = call("eval", timeout=timeout, **kw)
    except RuntimeError as e:
        # Errors thrown by the page script arrive as "Error: <message>" from the scripting API.
        raise RuntimeError(str(e).replace("Error: ", "", 1)) from None
    if not res.get("ok"):
        raise RuntimeError(res.get("error"))
    return res.get("value")


def main_js(code, args=None, tab=None, timeout=180):
    """Evaluate `code` in the page's main world and return its value.

    The scripting API swallows exceptions of main-world scripts, so the code is wrapped to
    return them as a value, which is raised here.
    """
    wrapped = ("try {\n" + code + "\n} catch (e) { return { __epicError: String((e && e.message) || e),"
               " stack: String((e && e.stack) || '').slice(0, 400) }; }")
    (res,) = call("eval", code=wrapped, args=args, tabId=tab, world="MAIN", timeout=timeout)
    value = res.get("value")
    if isinstance(value, dict) and "__epicError" in value:
        raise RuntimeError("main-world script failed: %s\n%s" % (value["__epicError"], value.get("stack")))
    return value


def firefox_pids():
    """PIDs of the main processes of Firefox on the profile, found through /proc rather than a
    pid file that an interrupted run can leave behind."""
    pids = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            exe = os.path.realpath("/proc/%s/exe" % name)
            with open("/proc/%s/cmdline" % name, "rb") as f:
                cmd = f.read().split(b"\0")
        except OSError:
            continue
        if exe.endswith("firefox-bin") and PROFILE.encode() in cmd:
            pids.append(int(name))
    return pids


def firefox_pid():
    pids = firefox_pids()
    return pids[0] if pids else None


def firefox_env():
    env = dict(os.environ, DISPLAY=DISPLAY, XAUTHORITY=XAUTHORITY, EPIC_BRIDGE_RUN=RUN,
               PATH="%s/usr/bin:%s" % (LINUX, os.environ["PATH"]))
    env.pop("DEBUG", None)  # makes xdotool chatty on stderr
    libs = "%s/usr/lib/x86_64-linux-gnu" % LINUX
    env["LD_LIBRARY_PATH"] = (libs + ":" + env["LD_LIBRARY_PATH"]) if env.get("LD_LIBRARY_PATH") else libs
    return env


def start_display():
    if os.path.exists("/tmp/.X11-unix/X%s" % DISPLAY[1:]):
        return
    os.makedirs(RUN, mode=0o700, exist_ok=True)
    open(XAUTHORITY, "w").close()
    cookie = subprocess.check_output(["mcookie"]).decode().strip()
    subprocess.run(["xauth", "-q", "-f", XAUTHORITY], input=("add %s . %s\n" % (DISPLAY, cookie)).encode(),
                   check=True, env=firefox_env())
    env = firefox_env()
    env["FGC_XKB_BIN"] = "%s/usr/bin" % LINUX
    # The extracted package tree needs this preload because its Xvfb looks for XKB data in a
    # path that does not exist there; a system-wide Xvfb does not.
    preload = os.path.join(RUNTIME, "xvfb-xkb-path.so")
    if os.path.exists(preload):
        env["LD_PRELOAD"] = preload
    proc = subprocess.Popen(["%s/usr/bin/Xvfb" % LINUX, DISPLAY, "-auth", XAUTHORITY, "-screen", "0", "1280x900x24",
                             "-nolisten", "tcp", "-noreset"], env=env, stdin=subprocess.DEVNULL,
                            stdout=open(os.path.join(RUN, "xvfb.log"), "w"), stderr=subprocess.STDOUT, start_new_session=True)
    open(XVFB_PIDFILE, "w").write(str(proc.pid))
    for _ in range(50):
        if os.path.exists("/tmp/.X11-unix/X%s" % DISPLAY[1:]):
            return
        time.sleep(0.1)
    raise RuntimeError("Xvfb did not start")


def launch(url=None, profile=PROFILE, wait=True):
    """Start the browser detached. The caller holds the profile lock."""
    if not os.path.exists(FIREFOX):
        raise RuntimeError("Firefox binary not found at %s - provision "
                           "data/runtime/firefox-release or set EPIC_FIREFOX" % FIREFOX)
    os.makedirs(RUN, mode=0o700, exist_ok=True)
    if firefox_pids():
        raise RuntimeError("Firefox is already running on this profile")
    start_display()
    env = firefox_env()
    args = [FIREFOX, "-no-remote", "-profile", profile]
    if url:
        args.append(url)
    proc = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, cwd=REPO,
                            stdout=open(os.path.join(RUN, "firefox.log"), "ab"), stderr=subprocess.STDOUT,
                            start_new_session=True)
    open(PIDFILE, "w").write(str(proc.pid))
    deadline = time.time() + 60
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("Firefox exited during startup; see firefox.log")
        try:
            return call("ping", timeout=2)
        except (OSError, RuntimeError, ValueError):
            time.sleep(0.5)
    if not wait:
        return None
    raise RuntimeError("bridge extension did not connect")


def quit_browser():
    pids = firefox_pids()
    for pid in pids:
        os.kill(pid, signal.SIGTERM)
    for _ in range(150):
        if not firefox_pids():
            return bool(pids)
        time.sleep(0.1)
    for pid in firefox_pids():
        os.kill(pid, signal.SIGKILL)
    return bool(pids)


def set_cookies(items):
    """Create or overwrite cookies: items are {name, value, url?, extra?} (extra: domain, secure, ...)."""
    return [n for n in call("cookie-set", items=items) if n]


def remove_cookies(names, url=STORE):
    """Delete cookies by name for a URL; returns the names that existed."""
    return [n for n in call("cookie-remove", items=[{"name": n, "url": url} for n in names]) if n]


def stop_display():
    """Stop the Xvfb started by start_display and wait until its socket is gone (ignored when it
    was not started by us)."""
    try:
        pid = int(open(XVFB_PIDFILE).read())
        if os.path.realpath("/proc/%d/exe" % pid).endswith("Xvfb"):
            os.kill(pid, signal.SIGTERM)
            os.remove(XVFB_PIDFILE)
            for _ in range(100):
                if not os.path.exists("/proc/%d" % pid):
                    return True
                time.sleep(0.1)
    except (OSError, ValueError):
        pass
    return False


def xdo(*args):
    return subprocess.run(["%s/usr/bin/xdotool" % LINUX, *args], env=firefox_env(), check=True,
                          stdout=subprocess.PIPE, timeout=20).stdout.decode()


def rect(selector, tab=None, index=0):
    code = """const sel = args[0], i = args[1];
      const all = [];  // pierce open shadow roots, which the store's web components use
      const walk = root => {
        all.push(...root.querySelectorAll(sel));
        root.querySelectorAll('*').forEach(el => { if (el.shadowRoot) walk(el.shadowRoot); });
      };
      walk(document);
      const e = all[i];
      if (!e) return null;
      e.scrollIntoView({block: 'center', inline: 'center'});
      const r = e.getBoundingClientRect();
      return {x: r.left + r.width / 2, y: r.top + r.height / 2, sx: mozInnerScreenX, sy: mozInnerScreenY,
              dpr: devicePixelRatio, w: r.width, h: r.height, text: String(e.innerText || '').slice(0, 80)};"""
    return eval_js(code, [selector, index], tab)


def click(selector, tab=None, index=0, js=False, settle=0.4):
    """Click an element. By default through X11, so the page receives trusted, human-like input."""
    if js:
        return eval_js("const e = document.querySelectorAll(args[0])[args[1]]; if (!e) return false; e.click(); return true;",
                       [selector, index], tab)
    r = rect(selector, tab, index)
    if not r:
        raise RuntimeError("no element for %r[%d]" % (selector, index))
    return click_at(r, settle)


def shot(name, tab=None):
    kw = {"tabId": tab} if tab is not None else {}
    data = call("shot", **kw)
    path = os.path.join(RUN, name if name.endswith(".png") else name + ".png")
    with open(path, "wb") as f:
        f.write(base64.b64decode(data.split(",", 1)[1]))
    return path


def wait_for(code, timeout=60, interval=1.0, tab=None):
    """Poll `code` until it returns a truthy value or the timeout passes."""
    deadline = time.time() + timeout
    value = None
    while time.time() < deadline:
        try:
            value = eval_js(code, tab=tab, timeout=interval * 10 + 10)
            if value:
                return value
        except RuntimeError:
            pass
        time.sleep(interval)
    return value


# Leaf elements whose own text matches a pattern, across open shadow roots (the store's web
# components keep their buttons in shadow DOM).
FIND_TEXT = """const re = new RegExp(args[0], args[2] || ''); const all = [];
  const walk = root => { all.push(...root.querySelectorAll('*')); root.querySelectorAll('*').forEach(el => { if (el.shadowRoot) walk(el.shadowRoot); }); };
  walk(document);
  return all.filter(e => e.childElementCount === 0 && re.test((e.innerText || e.textContent || '').trim()) && e.getBoundingClientRect().width > 0)
            .map(e => { const r = e.getBoundingClientRect(), a = e.closest('a'); return {x: r.left + r.width / 2, y: r.top + r.height / 2, sx: mozInnerScreenX, sy: mozInnerScreenY,
                     dpr: devicePixelRatio, w: r.width, h: r.height, text: (e.innerText || '').trim().slice(0, 60), href: a ? a.getAttribute('href') || '' : ''}; });"""


def find_text(pattern, flags=""):
    return eval_js(FIND_TEXT, [pattern, None, flags]) or []


def click_at(r, settle=0.4):
    """Real mouse click at the centre of a rect as returned by rect() or find_text()."""
    tx = r["sx"] + r["x"] * r["dpr"]
    ty = r["sy"] + r["y"] * r["dpr"]
    loc = dict(part.split(":", 1) for part in xdo("getmouselocation").split()[0:2])
    cx, cy = int(loc["x"]), int(loc["y"])
    for step in (35, 65, 85, 100):
        xdo("mousemove", str(int(cx + (tx - cx) * step / 100)), str(int(cy + (ty - cy) * step / 100)))
        time.sleep(0.04)
    time.sleep(0.25)
    xdo("mousedown", "1")
    time.sleep(0.09)
    xdo("mouseup", "1")
    time.sleep(settle)
    return r


def nav(url, timeout=60, settle=2.0, *, wait_for_complete=True):
    """Navigate the active tab and wait for a new document to become ready.

    The old document also reports readyState "complete", so a mark is left in it first and the
    wait is for a document without the mark. Callers that wait for specific
    page elements can continue once the new document is interactive.
    """
    try:
        eval_js("window.__epicNavMark = Date.now(); return true", timeout=5)
    except RuntimeError:
        pass
    call("nav", url=url)
    ready = "document.readyState === 'complete'" if wait_for_complete else "document.readyState !== 'loading'"
    ok = wait_for(f"return {ready} && !window.__epicNavMark", timeout)
    time.sleep(settle)
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("args", nargs="*")
    ap.add_argument("--tab", type=int)
    ap.add_argument("--json", default=None, help="JSON arguments for eval")
    ap.add_argument("--index", type=int, default=0)
    ap.add_argument("--js", action="store_true")
    ap.add_argument("--world", choices=["ISOLATED", "MAIN"], help="eval in the page's main world to see its globals")
    ap.add_argument("--url")
    ap.add_argument("--no-wait", action="store_true")
    a = ap.parse_args()
    c, tab = a.cmd, a.tab
    if c == "launch":
        print("bridge ready", launch(a.args[0] if a.args else a.url, wait=not a.no_wait))
    elif c == "ping":
        print("pong", call("ping", timeout=5))
    elif c == "quit":
        print("stopped" if quit_browser() else "not running")
    elif c == "tabs":
        print(json.dumps(call("tabs"), indent=1))
    elif c == "open":
        print(call("open", url=a.args[0])["id"])
    elif c == "nav":
        print(call("nav", url=a.args[0], tabId=tab)); time.sleep(1)
    elif c == "close":
        print(call("close", tabId=tab))
    elif c == "eval":
        js, kw = a.args[0], {"args": json.loads(a.json) if a.json else None, "tab": tab}
        print(json.dumps(main_js(js, **kw) if a.world == "MAIN" else eval_js(js, **kw), ensure_ascii=False))
    elif c == "shot":
        print(shot(a.args[0], tab))
    elif c == "cookies":
        for k in call("cookies", filter={"url": STORE}):
            exp = k.get("expirationDate")
            print("%-24s %-34s %s len=%d" % (k["domain"], k["name"], time.strftime("%Y-%m-%d %H:%M", time.gmtime(exp)) if exp else "session", len(k["value"])))
    elif c == "cookies-set":
        print("set:", ", ".join(set_cookies([{"name": a.args[0], "value": a.args[1]}])))
    elif c == "cookies-remove":
        print("removed:", ", ".join(remove_cookies(a.args)))
    elif c == "rect":
        print(json.dumps(rect(a.args[0], tab, a.index)))
    elif c == "click":
        print(json.dumps(click(a.args[0], tab, a.index, a.js)))
    else:
        ap.error("unknown command")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError) as e:
        print("error: %s" % e, file=sys.stderr)
        sys.exit(1)
