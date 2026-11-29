#!/usr/bin/env python3
"""Fast helper for hCaptcha challenges shown by the store (520x570 popup at viewport 380,128).

Needs the in-page monitor: run `mon.py install` once per page load. The popup state is read
from the captcha's postMessages, which also give the time left before the 120s expiry.

  hc.py wait [SEC]        wait for a fresh challenge, then capture it
  hc.py cap               capture: run/cap.png (popup, 2x) and run/zoom.png (puzzle image, 3x)
  hc.py left              seconds left before the challenge expires
  hc.py click X Y [X Y …] real mouse clicks, 0.5s apart
  hc.py next              click the action button (Skip/Next/Verify), wait 1.5s, capture if still open
  hc.py drag X1 Y1 X2 Y2  real mouse drag
  hc.py report            popup state, checkout text, last monitor entries

Every command prints its age in seconds so slow rounds are visible.
"""
import base64
import io
import subprocess
import sys
import time

from PIL import Image

import br

T0 = time.time()
BUTTON = (848, 664)
STATE = """const all = (window.__epicMon && window.__epicMon.msg || []);
const r = all.filter(m => /"label":"challenge-(ready|closed)"/.test(m.d));
if (!r.length) return null; const l = r[r.length - 1];
const k = all.filter(m => /"label":"challenge-key"/.test(m.d));
return { open: !/closed/.test(l.d), left: 120 - (Date.now() - l.t) / 1000,
         why: (l.d.match(/"event":"[^"]+"|"message":"[^"]+"/) || [""])[0],
         key: k.length ? (k[k.length - 1].d.match(/"key":"[^"]{0,26}/) || [""])[0] : null };"""


def age(tag):
    print("[%s %+.0fs]" % (tag, time.time() - T0))


def state():
    """None when no challenge was ever seen, else {open, left (seconds before expiry), why}."""
    try:
        return br.main_js(STATE, timeout=10)
    except RuntimeError:
        return None


def visible():
    st = state()
    return bool(st and st["open"] and st["left"] > 0)


def cap():
    """One screenshot, two views: the whole popup (prompt, layout, page dots, action button)
    and the puzzle image enlarged for small details."""
    data = br.call("shot")
    img = Image.open(io.BytesIO(base64.b64decode(data.split(",", 1)[1]))).convert("RGB")
    img.crop((370, 118, 910, 708)).resize((1080, 1180), Image.LANCZOS).save("%s/cap.png" % br.RUN)
    img.crop((400, 263, 880, 593)).resize((1440, 990), Image.LANCZOS).save("%s/zoom.png" % br.RUN)
    st = state()
    age("captured, %.0fs left" % st["left"] if st and st["open"] else "captured, popup closed")


def wait(sec=40):
    deadline = time.time() + sec
    while time.time() < deadline and not visible():
        time.sleep(0.25)
    st = state()
    age("open, %.0fs left (%s)" % (st["left"], st["why"]) if st and st["open"] else "timeout/closed: %s" % (st and st["why"]))
    cap()


def click(points):
    for i in range(0, len(points), 2):
        subprocess.run([sys.executable, br.BRIDGE + "/xclick2.py", str(points[i]), str(points[i + 1])], check=True,
                       stdout=subprocess.DEVNULL, timeout=60)
        time.sleep(0.5)
    age("clicked")


def report():
    doc = 'const f=document.querySelector(\'iframe[src*="/checkout"]\'); const d=f&&f.contentDocument;'
    print("popup:", state())
    print("checkout:", br.eval_js(doc + " return d ? (d.body.innerText||'').replace(/\\s+/g,' ').slice(0,220) : null"))
    subprocess.run([sys.executable, br.BRIDGE + "/mon.py", "read", "6", "6", "8"], check=True)


def main():
    c, a = sys.argv[1], [float(v) for v in sys.argv[2:]]
    if c == "wait":
        wait(a[0] if a else 40)
    elif c == "cap":
        cap()
    elif c == "left":
        print(state())
    elif c == "click":
        click(a)
    elif c == "next":
        click(list(BUTTON))
        time.sleep(1.5)
        if visible():
            cap()
        else:
            age("popup closed (%s)" % (state() or {}).get("why"))
    elif c == "drag":
        subprocess.run([sys.executable, br.BRIDGE + "/xdrag.py", *(str(v) for v in a[:4])], check=True, timeout=60)
        age("dragged")
    elif c == "report":
        report()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError) as e:
        print("error: %s" % e, file=sys.stderr)
        sys.exit(1)
