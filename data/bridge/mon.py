#!/usr/bin/env python3
"""In-page monitor for the store's captcha and purchase flow (page MAIN world, idempotent).

  install()          only the message listener: what claim.py needs to follow a challenge
  install(full=True) also hook fetch/XHR, the hCaptcha API and the checkout's text (debugging)
  mon.py install     install the full monitor from the command line
  mon.py read [N]    print the logs, timestamps relative to now
  mon.py clear       drop the logs

The captcha tells its host window through postMessages when a challenge is ready, passed,
expired or failed, and the store announces the purchase result the same way. Responses are
not recorded beyond URL, status and a short text snippet; long tokens are masked.
"""
import json
import sys

import br

INSTALL = r'''
const FULL = __FULL__;
const M = window.__epicMon = window.__epicMon || {};
for (const k of ['log', 'net', 'msg', 'hc']) if (!Array.isArray(M[k])) M[k] = [];
const mask = s => String(s).replace(/\s+/g, ' ').replace(/[A-Za-z0-9_-]{40,}/g, x => x.slice(0, 6) + '…(' + x.length + ')');
const now = () => Date.now();
const fr = document.querySelector('iframe[src*="/checkout"]');
const doc = fr && fr.contentDocument;

const listen = (win, tag) => {
  if (!win || win.__epicListen) return;
  win.__epicListen = true;
  win.addEventListener('message', e => {
    let d; try { d = typeof e.data === 'string' ? e.data : JSON.stringify(e.data); } catch (x) { d = String(e.data); }
    M.msg.push({ t: now(), tag, o: e.origin, d: mask(d || '').slice(0, 240) });
  });
};
listen(window, 'top');
if (doc) listen(doc.defaultView, 'chk');

if (FULL) {
  if (doc && doc.body && !doc.defaultView.__epicTextLog) {
    const L = doc.defaultView.__epicTextLog = [];
    const snap = () => ({
      t: now(),
      txt: (doc.body.innerText || '').replace(/\s+/g, ' ').slice(0, 260),
      btn: [...doc.querySelectorAll('button')].map(b => b.innerText.replace(/\s+/g, ' ').trim() + ':' + Math.round(b.getBoundingClientRect().width)).join('|'),
      ifr: [...document.querySelectorAll('iframe')].map(x => x.clientWidth + 'x' + x.clientHeight).join(','),
    });
    L.push(Object.assign(snap(), { init: true }));
    new MutationObserver(() => {
      const s = snap(), p = L[L.length - 1];
      if (p.txt !== s.txt || p.btn !== s.btn || p.ifr !== s.ifr) L.push(s);
    }).observe(doc.body, { subtree: true, childList: true, characterData: true, attributes: true });
  }

  const patch = (win, tag) => {
    if (!win || win.__epicPatched) return;
    win.__epicPatched = true;
    const interesting = u => /purchase|graphql|checkout|order|captcha/i.test(u);
    const of = win.fetch;
    win.fetch = async function (input, init) {
      const url = typeof input === 'string' ? input : (input && input.url);
      const body = init && init.body;
      const r = { t: now(), tag, m: (init && init.method) || 'GET', u: String(url).slice(0, 140) };
      if (typeof body === 'string') {
        try { const j = JSON.parse(body); r.op = j.operationName || null; } catch (e) {}
      }
      const watch = interesting(r.u);
      try {
        const res = await of.apply(this, arguments);
        r.s = res.status; r.d = now() - r.t;
        if (watch) res.clone().text().then(x => { r.b = mask(x).slice(0, 500); }).catch(() => {});
        M.net.push(r); return res;
      } catch (e) { r.e = String(e).slice(0, 80); r.d = now() - r.t; M.net.push(r); throw e; }
    };
    const oo = win.XMLHttpRequest.prototype.open;
    win.XMLHttpRequest.prototype.open = function (method, url) {
      const r = { t: now(), tag, m: method, u: String(url).slice(0, 140) };
      this.addEventListener('loadend', () => { r.s = this.status; r.d = now() - r.t; M.net.push(r); });
      return oo.apply(this, arguments);
    };
  };
  patch(window, 'top');
  if (doc) patch(doc.defaultView, 'chk');

  const hook = h => {
    if (!h || h.__epicHooked) return;
    h.__epicHooked = true;
    for (const name of ['execute', 'close', 'reset', 'setData', 'getResponse']) {
      const orig = h[name];
      if (typeof orig !== 'function') continue;
      h[name] = function () {
        const r = { t: now(), f: (h === window.hcaptcha ? 'top.' : 'chk.') + name, a: [...arguments].map(x => { try { return typeof x === 'string' ? x.slice(0, 60) : JSON.stringify(x).slice(0, 120); } catch (e) { return String(x); } }) };
        M.hc.push(r);
        let res;
        try { res = orig.apply(this, arguments); } catch (e) { r.err = String(e).slice(0, 100); throw e; }
        if (res && typeof res.then === 'function') {
          res.then(v => { r.ok = true; r.len = ((v && v.response) || '').length; }, e => { r.rej = mask(e && (e.error || e.message) || e).slice(0, 100); });
        } else r.sync = true;
        return res;
      };
    }
  };
  hook(window.hcaptcha);
  if (doc) hook(doc.defaultView.hcaptcha);
  for (const d of [document, doc]) {
    if (!d) continue;
    for (const w of d.querySelectorAll('iframe[data-hcaptcha-widget-id]')) {
      if (w.__epicObs) continue;
      w.__epicObs = true;
      new MutationObserver(() => M.hc.push({ t: now(), f: (d === document ? 'top' : 'chk') + '.response', len: (w.getAttribute('data-hcaptcha-response') || '').length })).observe(w, { attributes: true, attributeFilter: ['data-hcaptcha-response'] });
    }
  }
}
return { ok: true, frame: !!doc };
'''

READ = r'''
const M = window.__epicMon || { log: [], net: [], msg: [], hc: [] };
const fr = document.querySelector('iframe[src*="/checkout"]');
const L = fr && fr.contentDocument && fr.contentDocument.defaultView.__epicTextLog || [];
return { now: Date.now(), net: M.net.slice(-%d), text: L, msg: M.msg.slice(-%d), hc: M.hc.slice(-%d) };
'''


def install(full=False):
    return br.main_js(INSTALL.replace("__FULL__", "true" if full else "false"))


def read(n=60, nm=80, nh=60):
    v = br.main_js(READ % (n, nm, nh))
    now = v["now"]
    out = []
    for e in v["text"]:
        out.append(((e["t"] - now) / 1000.0, "text %s | btn=%s | ifr=%s" % (e["txt"][:200], e["btn"], e["ifr"])))
    for e in v["net"]:
        out.append(((e["t"] - now) / 1000.0, "net  [%s] %s %s %s op=%s %s%s" % (
            e["tag"], e["m"], e.get("s", e.get("e", "-")), e["u"][:110], e.get("op"),
            ("%dms" % e["d"]) if "d" in e else "", (" :: " + e["b"][:300]) if "b" in e else "")))
    for e in v["msg"]:
        out.append(((e["t"] - now) / 1000.0, "msg  [%s] %s %s" % (e["tag"], e["o"], e["d"][:230])))
    for e in v["hc"]:
        rest = {k: v2 for k, v2 in e.items() if k not in ("t", "f")}
        out.append(((e["t"] - now) / 1000.0, "hc   %s %s" % (e["f"], json.dumps(rest, ensure_ascii=False)[:230])))
    out.sort(key=lambda x: x[0])
    return "\n".join("%+8.1fs %s" % e for e in out)


def main():
    c = sys.argv[1] if len(sys.argv) > 1 else "read"
    if c == "install":
        print(json.dumps(install(full=True)))
    elif c == "read":
        print(read(*[int(a) for a in sys.argv[2:5]]))
    elif c == "clear":
        print(br.main_js("const M = window.__epicMon; if (M) { for (const k of ['log', 'net', 'msg', 'hc']) M[k].length = 0; } return true"))


if __name__ == "__main__":
    main()
