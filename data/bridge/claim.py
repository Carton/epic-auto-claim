#!/usr/bin/env python3
"""Claim the week's free Epic games with the bridge-driven Firefox (br.py) and the vision solver.

  claim.py                    claim every "FREE NOW" game of the week
  claim.py SLUG|URL ...       only these games
  claim.py --list             show the week's free games and their library status; change nothing
  claim.py --keep             leave the browser and display running afterwards (to look via VNC)

Per game: product page -> skip if already "In Library" -> "Get" -> captcha if any -> check the
checkout says CN¥0.00 -> "Add to library" -> captcha if any -> confirm "In Library".
Exit code 0 when every target game is in the library, 1 when some claim failed, 2 when the run
could not even start (browser, proxy, Cloudflare, login). Progress goes to stdout and claim.log;
results are kept in state.json.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from urllib.parse import urljoin, urlsplit

import br
import hc
import mon
import solve

STORE = "https://store.epicgames.com"
FREE_GAMES = STORE + "/free-games?lang=en-US"
LOG = os.path.join(br.BRIDGE, "claim.log")
STATE = os.path.join(br.BRIDGE, "state.json")
NOTIFY = os.path.join(br.BRIDGE, "notify.sh")
CHALLENGED = ("return /just a moment|attention required/i.test(document.title) "
              "|| /one more step|verify you are human/i.test((document.body && document.body.innerText || '').slice(0, 400))")
NAV = "const n = document.querySelector('egs-navigation'); return {logged: n && n.getAttribute('isloggedin'), name: n && n.getAttribute('displayname')}"
CHECKOUT = "const f = document.querySelector('iframe[src*=\"/checkout\"]'); const d = f && f.contentDocument; if (!d || !d.body) return null; "
SIDE = "const s = document.querySelector('section[class*=sidebar]'); return s ? (s.innerText || '').replace(/\\s+/g, ' ') : ''"


class LoginNeeded(RuntimeError):
    """The store shows a logged-out page and the automatic sign-in did not work."""


def log(msg):
    line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, flush=True)
    try:
        with open(LOG, "a") as f:
            f.write(line + "\n")
    except OSError:
        pass


def wait_until(fn, timeout, interval=0.5):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = fn()
        except RuntimeError:
            v = None  # the page is mid-navigation
        if v:
            return v
        time.sleep(interval)
    return None


def load_state():
    try:
        return json.load(open(STATE))
    except (OSError, ValueError):
        return {"games": {}, "runs": []}


def save_state(state):
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, STATE)


# --- pages ----------------------------------------------------------------------------------

def challenged():
    try:
        return bool(br.eval_js(CHALLENGED, timeout=15))
    except RuntimeError:
        return False  # the page is mid-navigation


def pass_cloudflare(timeout=120):
    """Wait out Cloudflare's check; click its checkbox (fixed spot) if it asks for one."""
    end, clicks = time.time() + timeout, 0
    while time.time() < end:
        if not challenged():
            return True
        time.sleep(4)
        if challenged() and clicks < 3:
            log("Cloudflare asks for interaction: clicking the checkbox")
            o = br.eval_js("return {sx: mozInnerScreenX, sy: mozInnerScreenY, dpr: devicePixelRatio}")
            br.click_at(dict(o, x=510, y=449))
            clicks += 1
            time.sleep(6)
    return not challenged()


def nav(url, timeout=60):
    if not br.nav(url, timeout, wait_for_complete=False):
        raise RuntimeError("page did not finish loading: %s" % url)
    mon.install()
    if not pass_cloudflare():
        raise RuntimeError("Cloudflare challenge did not clear on %s" % url)
    time.sleep(1.5)
    mon.install()


def on_store():
    try:
        return br.eval_js("return location.host", timeout=5) == "store.epicgames.com"
    except RuntimeError:
        return True  # mid-navigation; give it time


def login_state():
    """{} until the store's navigation bar has rendered its login state."""
    try:
        st = br.eval_js(NAV) or {}
    except RuntimeError:
        return {}
    return st if st.get("logged") else {}


def here(contains):
    try:
        return contains in (br.eval_js("return location.href", timeout=5) or "")
    except RuntimeError:
        return False


def sign_in_link():
    """The innermost element whose whole text is "Sign in" (it lives in a shadow root)."""
    code = """const all = [];
      const walk = root => { all.push(...root.querySelectorAll('*')); root.querySelectorAll('*').forEach(el => { if (el.shadowRoot) walk(el.shadowRoot); }); };
      walk(document);
      const area = e => { const r = e.getBoundingClientRect(); return r.width * r.height; };
      const c = all.filter(e => (e.innerText || e.textContent || '').trim() === 'Sign in' && area(e) > 0).sort((a, b) => area(a) - area(b))[0];
      if (!c) return null; const r = c.getBoundingClientRect();
      return {x: r.left + r.width / 2, y: r.top + r.height / 2, sx: mozInnerScreenX, sy: mozInnerScreenY, dpr: devicePixelRatio, w: r.width, h: r.height};"""
    try:
        return br.eval_js(code)
    except RuntimeError:
        return None


def account_tile(name):
    """The account card on the "Confirm Your Account" page: the one showing the display name,
    else the only card there; None when the page has none (e.g. a full login form)."""
    code = """const name = args[0]; const tiles = [];
      const walk = root => { tiles.push(...root.querySelectorAll('[id^="account-"]')); root.querySelectorAll('*').forEach(el => { if (el.shadowRoot) walk(el.shadowRoot); }); };
      walk(document);
      const vis = tiles.filter(e => e.getBoundingClientRect().width > 0);
      const c = (name && vis.find(e => (e.innerText || '').includes(name))) || (vis.length === 1 ? vis[0] : null);
      if (!c) return null; const r = c.getBoundingClientRect();
      return {x: r.left + r.width / 2, y: r.top + r.height / 2, sx: mozInnerScreenX, sy: mozInnerScreenY, dpr: devicePixelRatio, w: r.width, h: r.height, id: c.id};"""
    try:
        return br.eval_js(code, [name])
    except RuntimeError:
        return None


def password_form():
    try:
        return bool(br.eval_js("return [...document.querySelectorAll('input[type=password]')].some(i => i.getBoundingClientRect().height > 0)", timeout=5))
    except RuntimeError:
        return False


def silent_sign_in(state):
    """Sign in without a password: "Sign in" leads to a Confirm Your Account page for the
    account remembered by the SSO cookie; clicking its card returns to the store logged in.
    When the page asks for the password instead, only a manual login can help."""
    for round in range(2):
        link = wait_until(sign_in_link, 15)
        if not link:
            log("no Sign in button found")
            return (wait_until(login_state, 15) or {}).get("logged") == "true"
        log("clicking Sign in")
        br.click_at(link)
        if not wait_until(lambda: here("/id/"), 20):
            log("the Sign in click did not navigate to the login page")
            continue
        pass_cloudflare()
        tile = wait_until(lambda: account_tile(state.get("display_name")), 25)
        if not tile:
            if password_form():
                log("the login page asks for a password; manual login needed (run-epic manual-bridge-login)")
                return False
            log("no account card on the login page (%s)" % safe(lambda: br.eval_js("return location.pathname", timeout=5)))
            continue
        log("confirming account card %s" % tile["id"])
        br.click_at(tile)
        wait_until(lambda: on_store() and not here("/id/"), 40)
        pass_cloudflare()
        time.sleep(3)
        if (wait_until(login_state, 45) or {}).get("logged") == "true":
            st = login_state()
            if st.get("name"):
                state["display_name"] = st["name"]
            log("signed in through the account confirmation page")
            return True
        log("the account confirmation click did not restore the session (round %d)" % (round + 1))
    return False


def store_ready(url, state):
    """Open a store page and make sure it shows the logged-in view.

    Some page loads do not run the silent SSO restore and show the anonymous view; a reload
    usually fixes that, and only a persistently logged-out page needs the sign-in dance.
    """
    nav(url)
    if (wait_until(login_state, 30) or {}).get("logged") == "true":
        return True
    time.sleep(5)  # the silent sign-in on load may still be running
    if login_state().get("logged") == "true":
        return True
    log("the store shows a logged-out page; reloading once")
    nav(url)
    if (wait_until(login_state, 30) or {}).get("logged") == "true":
        return True
    log("still logged out; trying the account confirmation sign-in")
    return silent_sign_in(state)


def current_offer_slugs():
    # The holiday layout also uses labels such as "Free Now - Dec 17 at 11:00 AM".
    labels = br.find_text(r"^Free\s+Now(?:\s*[-–—]\s*.+)?$", "i")
    slugs = []
    for label in labels:
        link = urlsplit(urljoin(FREE_GAMES, label["href"]))
        if link.scheme == "https" and link.netloc == "store.epicgames.com":
            product_path = re.fullmatch(r"/(?:[a-z]{2}(?:-[a-z]{2})?/)?p/([a-z0-9-]+)/?", link.path, re.I)
            if product_path:
                slugs.append(product_path[1])
    return list(dict.fromkeys(slugs))


def free_games(state):
    if not store_ready(FREE_GAMES, state):
        raise LoginNeeded("not logged in and the account confirmation sign-in did not work; a manual login is needed (run-epic manual-bridge-login)")
    slugs = wait_until(current_offer_slugs, 40)
    if not slugs:
        raise RuntimeError("the free games page shows no active Free Now offer linked to a product")
    return slugs


def product(slug):
    return "%s/p/%s?lang=en-US" % (STORE, slug)


def side_text():
    """Sidebar text once it shows a purchase button (price and rating lines come first)."""
    s = br.eval_js(SIDE) or ""
    return s if re.search(r"in library|\bGet\b|Buy Now|Coming Soon|Not Available", s, re.I) else None


def sidebar_state():
    """Wait for the sidebar's purchase button: True (In Library), False (offered for free) or
    'other' (no free offer); None when nothing shows up."""
    end, offered = time.time() + 30, None
    while time.time() < end:
        side = side_text()
        if side:
            if re.search(r"in library", side, re.I):
                return True
            if not re.search(r"\bFree\b", side, re.I):
                return "other"
            # In Library replaces Get a moment after the price loads: believe Get only once it stays.
            offered = offered or time.time()
            if time.time() - offered >= 4:
                return False
        time.sleep(0.5)
    return None


def library_status(slug, state):
    """Open the product page logged in: True when it shows In Library, False when it offers the
    game for free.

    The first product page of a session now and then shows Get for a game that is owned, so a
    Get is confirmed on a second load before anything is clicked.
    """
    for load in range(2):
        if not store_ready(product(slug), state):
            raise LoginNeeded("%s: not logged in; a manual login is needed (run-epic manual-bridge-login)" % slug)
        result = sidebar_state()
        if result is None:
            raise RuntimeError("%s: the product page never showed a purchase button" % slug)
        if result is True:
            return True
        if result == "other":
            raise RuntimeError("%s is not free at the moment (%s)" % (slug, (side_text() or "")[:60]))
        if not load:
            log("%s: Get is shown; loading the page once more before trusting it" % slug)
    return False


def checkout(code, arg=None):
    """Evaluate `code` in the top page with f (the checkout iframe) and d (its document) defined."""
    return br.eval_js(CHECKOUT + code) if arg is None else br.eval_js(CHECKOUT + code, [arg])


def checkout_exists():
    return bool(checkout("return true"))


def checkout_text():
    return checkout("return (d.body.innerText || '').replace(/\\s+/g, ' ')") or ""


def free_checkout(text):
    """True when the checkout body really is a free order: the free phrase is there and every
    currency amount on the page parses to zero ("CN¥0.00"). Guard rails for the order click."""
    if not re.search(r"this is free|add it to your library", text, re.I):
        return False
    # currency symbol may lead ("CN¥0.00") or trail ("9,99 €"); any non-zero amount anywhere
    # on the page refuses the order (fail-safe: a wrongly refused free order only retries later)
    amounts = re.findall(r"[¥$€£]\s*([0-9][\d.,]*)", text) + re.findall(r"([0-9][\d.,]*)\s*[¥$€£]", text)
    for a in amounts:
        a = a.rstrip(".,")
        if a.count(",") and a.count("."):  # "1,234.56" or "1.234,56"
            a = a.replace(",", "") if a.rindex(".") > a.rindex(",") else a.replace(".", "").replace(",", ".")
        else:
            a = a.replace(",", ".")
        try:
            if float(a) != 0.0:
                return False
        except ValueError:
            return False
    return bool(amounts)


def checkout_button(pattern):
    code = ("const b = [...d.querySelectorAll('button')].find(b => new RegExp(args[0], 'i').test(b.innerText) && b.getBoundingClientRect().width > 0);"
            " if (!b) return null; const r = b.getBoundingClientRect(), fr = f.getBoundingClientRect();"
            " return {x: fr.left + r.left + r.width / 2, y: fr.top + r.top + r.height / 2, sx: mozInnerScreenX, sy: mozInnerScreenY,"
            " dpr: devicePixelRatio, w: r.width, h: r.height, text: b.innerText.trim()};")
    return checkout(code, pattern)


def close_checkout():
    for _ in range(3):
        if not checkout_exists():
            return True
        br.xdo("key", "Escape")
        time.sleep(1.5)
    return not checkout_exists()


def message_count():
    return br.main_js("return window.__epicMon ? window.__epicMon.msg.length : 0") or 0


def purchase_messages(since):
    """What the checkout told the page about the purchase since message `since`."""
    return br.main_js("const M = window.__epicMon; return M ? M.msg.slice(%d).filter(m => /epicPurchase/.test(m.d)).map(m => m.d) : []" % since) or []


# --- the two captcha stages ------------------------------------------------------------------

def safe(fn):
    try:
        return fn()
    except RuntimeError:
        return None  # the tab is between two documents


def pass_challenge(trigger, done, failed=None, timeout=600, idle=25):
    """Run `trigger` and solve whatever captcha comes up until done() holds.

    A challenge that expires needs trigger() again; a failed one is re-opened by the page itself.
    Returns 'done', 'failed' or 'timeout'.
    """
    end, last = time.time() + timeout, None
    while time.time() < end:
        if not on_store():
            raise RuntimeError("the tab left the store (now on %s)" % (safe(lambda: br.eval_js("return location.host", timeout=5)) or "?"))
        if failed and safe(failed):
            return "failed"
        if safe(done):
            return "done"
        st = hc.state()
        if st and st["open"] and st["left"] > 8:
            try:
                solve.run(deadline=time.time() + st["left"])
            except RuntimeError as e:
                log("solver: %s" % e)
            time.sleep(3)
            continue
        if last is None or time.time() - last > idle:
            trigger()
            last = time.time()
        time.sleep(1)
    return "done" if safe(done) else "timeout"


def page_in_library():
    return bool(re.search(r"in library", br.eval_js(SIDE) or "", re.I))


def click_get():
    """Real click on the sidebar's Get button (other offers on the page may have one too)."""
    if page_in_library():
        return False
    # A tall product sidebar can place Get below Firefox's content viewport.
    # Re-read geometry after scrolling and reject clicks intercepted by overlays.
    button = """
        const side = document.querySelector('section[class*=sidebar]');
        const b = side && [...side.querySelectorAll('button, [role=button], a')]
            .find(el => el.innerText.trim() === 'Get' && el.getBoundingClientRect().width > 0);
        if (!b || b.disabled || b.getAttribute('aria-disabled') === 'true') return null;
    """
    if not br.eval_js(button + """
        b.scrollIntoView({block:'center', behavior:'instant'});
        return true;
    """):
        log("no enabled Get button in the sidebar")
        return False
    time.sleep(0.3)
    r = br.eval_js(button + """
        const rect = b.getBoundingClientRect();
        const x = rect.left + rect.width / 2, y = rect.top + rect.height / 2;
        if (!b.contains(document.elementFromPoint(x, y))) return null;
        return {x, y, sx:mozInnerScreenX, sy:mozInnerScreenY, dpr:devicePixelRatio};
    """)
    if not r:
        log("Get is obscured or outside the viewport after scrolling")
        return False
    br.click_at(r)
    return True


def record(state, slug, status, order=None):
    state["games"][slug] = {"status": status, "order": order, "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    save_state(state)


def claim_game(slug, state, deadline):
    """Returns 'claimed', 'already', 'not-free', 'failed' or 'skipped' (out of time)."""
    if library_status(slug, state):
        log("%s: already in library" % slug)
        state["games"].setdefault(slug, {"status": "already"})
        return "already"
    for attempt in range(3):
        if time.time() > deadline:
            log("%s: out of time" % slug)
            return "skipped"
        log("%s: attempt %d" % (slug, attempt + 1))
        base = message_count()

        # Free-to-play base games are claimed by "Get" itself (a quick purchase); the others open
        # the checkout, after a captcha when the store asks for one.
        reached = pass_challenge(click_get, lambda: bool(checkout_button("^Add to library$|^Place Order$")) or page_in_library(), timeout=240)
        if page_in_library() and not checkout_exists():
            if library_status(slug, state):
                log("%s: claimed by Get directly (quick purchase, no checkout)" % slug)
                record(state, slug, "claimed")
                return "claimed"
        if reached != "done":
            close_checkout()
            continue
        mon.install()  # listen to the new checkout iframe before its captcha can start
        text = checkout_text()
        log("%s: checkout: %s" % (slug, text[:150]))
        if not free_checkout(text):
            log("%s: checkout is not free, stopping here" % slug)
            close_checkout()
            return "not-free"

        def click_add():
            r = checkout_button("^Add to library$|^Place Order$")
            if r:
                br.click_at(r)
            else:
                log("no Add to library button: %s" % checkout_text()[:120])

        def outcome():
            for m in purchase_messages(base):
                if '"name":"epicPurchase.close"' in m:
                    return ("ok" if '"reason":"success"' in m else "error", m)
                if "epicPurchase.Snackbar" in m:
                    return ("error", m)
            return None

        result = pass_challenge(click_add, lambda: outcome() and outcome()[0] == "ok",
                                lambda: outcome() and outcome()[0] == "error",
                                timeout=max(30, deadline - time.time()), idle=45)
        if result != "done":
            close_checkout()
            log("%s: checkout did not complete (%s): %s" % (slug, result, (outcome() or ("", "no result"))[1][:160]))
            continue
        order = re.search(r'"orderId":"([^"]+)"', outcome()[1])
        order = order.group(1) if order else None
        wait_until(lambda: not checkout_exists(), 30)
        time.sleep(5)
        if library_status(slug, state):
            log("%s: claimed (order %s)" % (slug, order))
            record(state, slug, "claimed", order)
            return "claimed"
        log("%s: purchase reported success (order %s) but the page does not show In Library" % (slug, order))
        record(state, slug, "claimed-unverified", order)
        return "failed"
    record(state, slug, "failed")
    return "failed"


def browser_ready():
    """The extension answers AND a page evaluation comes back quickly (a hung content process
    would otherwise make every later eval block for minutes)."""
    try:
        if not br.call("ping", timeout=5):
            return False
        return br.eval_js("return 1", timeout=10) == 1
    except (RuntimeError, OSError):
        return False


def start_browser():
    """Start the browser, clearing what an interrupted run may have left (its browser would keep
    the profile locked). One retry: the extension occasionally does not connect in time."""
    for attempt in range(2):
        br.quit_browser()
        br.stop_display()
        log("starting browser" if not attempt else "starting browser again")
        try:
            br.launch()
            return
        except RuntimeError as e:
            log("browser start failed: %s" % e)
            time.sleep(3)
    raise RuntimeError("the browser did not start")


def run(slugs, keep, model, minutes):
    state = load_state()
    started = time.time()
    deadline = started + minutes * 60
    hc.T0 = started
    solve.MODEL = model
    code, summary = 2, ""
    try:
        if br.firefox_pid() is not None and not browser_ready():
            log("the browser left over from an earlier run does not answer; restarting it")
            br.quit_browser()
        if br.firefox_pid() is None:
            start_browser()
        targets = slugs or free_games(state)
        targets = [s.split("/p/", 1)[1].split("?")[0] if "/p/" in s else s for s in targets]
        log("free games this week: %s" % ", ".join(targets))
        results = {}
        for slug in targets:
            try:
                results[slug] = claim_game(slug, state, deadline)
            except LoginNeeded as e:
                log("%s: %s" % (slug, e))
                results[slug] = "blocked"
            except RuntimeError as e:
                log("%s: %s" % (slug, e))
                results[slug] = "failed"
        ok = all(v in ("claimed", "already") for v in results.values())
        settled = any(v in ("claimed", "already") for v in results.values())
        summary = ", ".join("%s=%s" % kv for kv in results.items())
        log("run finished in %d min: %s" % ((time.time() - started) // 60, summary))
        state["runs"] = (state.get("runs") + [{"time": time.strftime("%Y-%m-%d %H:%M:%S"), "ok": ok, "results": results}])[-20:]
        # everything settled -> 0; nothing settled and a login block -> 2 (environment);
        # otherwise 1 (some claim failed)
        blocked = any(v == "blocked" for v in results.values())
        code = 0 if ok else (2 if (not settled and blocked) else 1)
    except Exception as e:
        log("run aborted: %s" % e)
        state["runs"] = (state.get("runs") + [{"time": time.strftime("%Y-%m-%d %H:%M:%S"), "ok": False, "error": str(e)}])[-20:]
        summary = str(e)
    finally:
        save_state(state)
        if not keep:
            br.quit_browser()
            br.stop_display()
    if os.access(NOTIFY, os.X_OK):
        subprocess.call([NOTIFY, "Epic free games", "exit %s: %s" % (code, summary)])
    return code


def show_list():
    started_here = br.firefox_pid() is None
    if started_here:
        start_browser()
    state_name = load_state().get("display_name")
    try:
        for slug in free_games({"display_name": load_state().get("display_name")}):
            try:
                status = "in library" if library_status(slug, {"display_name": state_name}) else "NOT claimed"
            except RuntimeError as e:
                status = str(e)
            print("%-42s %s" % (slug, status))
    finally:
        if started_here:
            br.quit_browser()
            br.stop_display()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("games", nargs="*")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--model", default=solve.MODEL)
    ap.add_argument("--max-minutes", type=int, default=40, help="give up on the remaining games after this long")
    a = ap.parse_args()
    if a.list:
        show_list()
    else:
        sys.exit(run(a.games, a.keep, a.model, a.max_minutes))


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError) as e:
        print("error: %s" % e, file=sys.stderr)
        sys.exit(2)
