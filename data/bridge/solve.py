#!/usr/bin/env python3
"""hCaptcha solver for the store's checkout challenge: screenshot -> vision model -> real mouse.

  solve.py shot                 capture the open challenge (popup + a burst of frames), archive it
  solve.py ask [--model M] [--no-frames] SHOT   ask the model about an archived shot
  solve.py run [--model M] [--dry]   solve the open challenge page by page

A shot is a directory under run/shots holding popup.png (the 520x570 popup at 2x), frames
of the popup at 1x, the same images with a percentage grid (g*.png) and images.json.
Coordinates from the model are percentages of the popup and become viewport coordinates here.
"""
import argparse
import base64
import io
import json
import math
import os
import re
import subprocess
import sys
import time
from collections import Counter

from PIL import Image, ImageDraw

import br
import vision
import hc

POPUP = (370, 118, 910, 708)  # viewport rect of the challenge popup
PICTURE = (400, 263, 880, 593)  # viewport rect of the puzzle picture inside it
SHOTS = os.path.join(br.RUN, "shots")
BIG = (1080, 1180)  # popup at 2x for the still image
SMALL = (720, 787)  # popup at 1.33x for the frames
MODEL = None  # the model comes from vision.json (set there; gpt-4o by default)
ANIMATED = re.compile(r"egg|changes|turns into|turns to|transform|moves|animated|rotate|different one", re.I)

PROMPT = """You solve hCaptcha visual puzzles. Every image shows the same challenge popup with a percentage grid: thin red lines and numbers give x and y as a PERCENTAGE of the picture width and height, from 0 at the left/top edge to 100 at the right/bottom edge.

The teal bar at the top is the instruction; transcribe it exactly. Then solve it. Known puzzle kinds:
- "Find all objects based on the number indicated": a grid of tiles plus a side panel of reference objects with counts like "1x". Click, for every reference object, exactly as many tiles in the grid that show that SAME object (ignore tile border colours).
- "Click on the N loops that are closed": click each closed loop (a curve whose two ends are joined). A loop with any gap, however small, is open: do not click it.
- "Drag ...": the piece(s) to drag sit in a tray or box marked "Move"; give a drag from the piece to the place it must go.
- "basket that gets the most eggs": click the basket that receives the most eggs.
- "item that changes / turns into a different item": click the one item that transforms.
{frames}
For every item you act on, give its bounding box as grid percentages [x1, y1, x2, y2]: the tight rectangle around the whole item or tile. All numbers must be between 0 and 100 (they are percentages, never pixels). Example: {{"what": "pineapple tile", "box": [34, 64, 47, 75]}}.

Answer with ONLY a JSON object, no markdown:
{{"instruction": "...", "target": "<what you chose and why, briefly>",
 "items": [{{"what": "<name>", "box": [x1, y1, x2, y2]}}],
 "drags": [{{"what": "<name>", "from_box": [x1, y1, x2, y2], "to_box": [x1, y1, x2, y2]}}],
 "confidence": 0.0}}
Do not include the action button (Skip/Next/Verify)."""

FRAMES_NOTE = ("Images 2 to {n} are consecutive frames of the same popup taken about 0.8s apart, so the picture is "
               "ANIMATED: use them to see what moves, appears, changes, or where things land. "
               "Give every box in the coordinate system of image 1 (the first image).")

FIX = """Your previous answer could not be used: {problem}.
Answer again with ONLY the JSON object. Remember: every coordinate is a PERCENTAGE of the picture, 0 to 100, never pixels."""


def grid(img, step=10, strong=20):
    """Draw a percentage grid: labelled lines every `strong` percent, faint lines every `step`."""
    img = img.convert("RGB")
    w, h = img.size
    pad = 34
    out = Image.new("RGB", (w + pad, h + pad), "white")
    out.paste(img, (pad, 0))
    d = ImageDraw.Draw(out, "RGBA")
    for p in range(0, 101, step):
        x, y = pad + w * p / 100, h * p / 100
        colour = (255, 0, 0, 150) if p % strong == 0 else (255, 0, 0, 70)
        d.line([(x, 0), (x, h)], fill=colour, width=1)
        d.line([(pad, y), (pad + w, y)], fill=colour, width=1)
        if p % strong == 0:
            d.text((x - 8, h + 8), str(p), fill=(200, 0, 0, 255))
            d.text((4, y - 5), str(p), fill=(200, 0, 0, 255))
    return out


def screenshot():
    data = br.call("shot")
    return Image.open(io.BytesIO(base64.b64decode(data.split(",", 1)[1]))).convert("RGB")


def loaded(img):
    """False while the picture area still shows only the loading spinner on a flat background."""
    area = img.crop(PICTURE).resize((160, 110))
    px = list(area.getdata())
    top, _ = Counter(px).most_common(1)[0]
    varied = sum(1 for p in px if max(abs(p[i] - top[i]) for i in range(3)) > 40)
    dark = sum(1 for p in px if p[0] < 90 and p[1] < 90 and p[2] < 110)
    return dark < 60 and varied > len(px) * 0.02


def wait_loaded(sec=12):
    end = time.time() + sec
    img = screenshot()
    while time.time() < end and not loaded(img):
        time.sleep(0.4)
        img = screenshot()
    return img


def popup_views(img, name):
    os.makedirs(name, mode=0o700, exist_ok=True)
    small = img.crop(POPUP)
    small.resize(BIG, Image.LANCZOS).save(os.path.join(name, "popup.png"))
    small.save(os.path.join(name, "frame0.png"))
    grid(small.resize(BIG, Image.LANCZOS)).save(os.path.join(name, "g0.png"))
    return small


def shoot(burst=6):
    """Capture the open challenge once its picture is loaded; returns the shot directory."""
    os.makedirs(SHOTS, mode=0o700, exist_ok=True)
    img = wait_loaded()
    path = os.path.join(SHOTS, time.strftime("%H%M%S") + "-%d" % int(time.time() % 1000))
    popup_views(img, path)
    for i in range(1, burst):
        if i > 1:
            time.sleep(0.5)
        frame = screenshot().crop(POPUP)
        frame.save(os.path.join(path, "frame%d.png" % i))
        grid(frame.resize(SMALL, Image.LANCZOS)).save(os.path.join(path, "g%d.png" % i))
    return path


def add_frames(path, burst=6):
    """Add a burst of frames to a shot that was taken without them."""
    for i in range(1, burst):
        if i > 1:
            time.sleep(0.5)
        frame = screenshot().crop(POPUP)
        frame.save(os.path.join(path, "frame%d.png" % i))
        grid(frame.resize(SMALL, Image.LANCZOS)).save(os.path.join(path, "g%d.png" % i))


def to_viewport(p):
    """Grid percentages -> viewport coordinates."""
    x0, y0, x1, y1 = POPUP
    return (x0 + (x1 - x0) * float(p[0]) / 100.0, y0 + (y1 - y0) * float(p[1]) / 100.0)


def centre(b):
    return [(b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0]


def parse(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise RuntimeError("no JSON object in the answer")

    def reject(const):
        raise ValueError("JSON constant %s is not allowed" % const)

    return json.loads(m.group(0), parse_constant=reject)


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def check(answer):
    """Return a problem description, or None when the answer can be executed."""
    if not isinstance(answer, dict):
        return "the answer is not a JSON object"
    if not isinstance(answer.get("instruction") or "", str):
        return "instruction is not a string"
    lists = answer.get("items"), answer.get("drags")
    if any(v is not None and not isinstance(v, list) for v in lists):
        return "items and drags must be lists when present"
    entries = [("item", i) for i in answer.get("items") or []] + \
              [("drag", d) for d in answer.get("drags") or []]
    boxes = []
    for kind, e in entries:
        if not isinstance(e, dict):
            return "an %s entry is not an object" % kind
        keys = ("box",) if kind == "item" else ("from_box", "to_box")
        for k in keys:
            b = e.get(k)
            if not (isinstance(b, list) and len(b) == 4 and all(finite(v) for v in b)):
                return "a %s %s is missing or not [x1, y1, x2, y2] of finite numbers" % (kind, k)
            if max(b) > 100 or min(b) < 0:
                return "a coordinate is outside 0..100, so it is not a percentage"
            if b[2] <= b[0] or b[3] <= b[1]:
                return "a box is empty (x1 must be smaller than x2 and y1 smaller than y2)"
            boxes.append(b)
    conf = answer.get("confidence")
    if conf is not None and not (finite(conf) and 0 <= conf <= 1):
        return "confidence is not a number between 0 and 1"
    if not boxes:
        return "items and drags are both empty"
    return None


def ask(shot, model=None, with_frames=False, tries=3, deadline=None):
    model = model or MODEL
    files = [os.path.join(shot, "g0.png")]
    note = ""
    if with_frames:
        frames = sorted(f for f in os.listdir(shot) if re.match(r"g[1-9]", f))
        files += [os.path.join(shot, f) for f in frames]
        note = FRAMES_NOTE.format(n=len(files))
    messages = [{"role": "user", "content": [{"type": "text", "text": PROMPT.format(frames=note)}]}]
    last = None
    for _ in range(tries):
        remaining = None if deadline is None else deadline - time.time()
        if remaining is not None and remaining < 10:
            raise RuntimeError("no time left for another model request (%.0fs left)" % remaining)
        # The images ride along on every call: a fix retry without them would be answered blind.
        text, dt = vision.chat(model, files, messages,
                               timeout=60 if remaining is None else max(7, min(90, remaining - 3)))
        try:
            answer = parse(text)
            problem = check(answer)
        except (RuntimeError, ValueError) as e:
            answer, problem = None, str(e)[:120]
        if problem is None:
            return answer, dt
        last = problem
        messages += [{"role": "assistant", "content": text}, {"role": "user", "content": FIX.format(problem=problem)}]
    raise RuntimeError("model answer unusable: %s" % last)


def act(answer, dry=False, deadline=None):
    """Run the actions; returns False when it had to stop early (an incomplete answer must not
    be submitted)."""
    for d in answer.get("drags") or []:
        if deadline is not None and time.time() > deadline - 1:
            print("out of time before acting; stopping mid-answer")
            return False
        a, b = to_viewport(centre(d["from_box"])), to_viewport(centre(d["to_box"]))
        print("drag %s -> %s  (%s)" % (fmt(a), fmt(b), d.get("what")))
        if not dry:
            subprocess.run([sys.executable, br.BRIDGE + "/xdrag.py", *(str(round(v)) for v in a + b)], check=True, timeout=60)
            time.sleep(1.0)
    for item in answer.get("items") or []:
        if deadline is not None and time.time() > deadline - 1:
            print("out of time before acting; stopping mid-answer")
            return False
        c = to_viewport(centre(item["box"]))
        print("click %s  (%s)" % (fmt(c), item.get("what")))
        if not dry:
            hc.click([c[0], c[1]])
    return True


def fmt(p):
    return "(%d,%d)" % (round(p[0]), round(p[1]))


def solve_page(model=None, dry=False, min_conf=0.6, deadline=None, key0=None):
    model = model or MODEL
    """One page: capture, ask (adding frames for animated or doubtful cases), act, return the
    answer - or None when the challenge disappeared before the answer could be used."""
    shot = shoot(burst=1)
    answer, dt = ask(shot, model, deadline=deadline)
    print("still %.1fs | %s | conf=%s | %s" % (dt, answer.get("instruction"), answer.get("confidence"), json.dumps(answer.get("items") or answer.get("drags"), ensure_ascii=False)))
    if ANIMATED.search(answer.get("instruction") or "") or float(answer.get("confidence") or 0) < min_conf:
        add_frames(shot)
        answer2, dt = ask(shot, model, with_frames=True, deadline=deadline)
        print("frames %.1fs | conf=%s | %s | %s" % (dt, answer2.get("confidence"), answer2.get("target"), json.dumps(answer2.get("items") or answer2.get("drags"), ensure_ascii=False)))
        answer = answer2
    else:
        print("target:", answer.get("target"))
    st = hc.state()
    if not dry and not (st and st["open"] and st["left"] > 2 and (key0 is None or st.get("key") == key0)):
        print("challenge replaced or gone before the answer could be used (%s); not clicking" % (st and st["why"]))
        return None
    if not act(answer, dry, deadline):
        return None
    return answer


def run(model=None, dry=False, pages=5, deadline=None):
    model = model or MODEL
    """Solve the open challenge page by page."""
    for _ in range(pages):
        st = hc.state()
        if not (st and st["open"] and st["left"] > 8):
            print("popup not open:", st)
            return
        if deadline is not None and deadline - time.time() < 25:
            print("out of time before another page can be solved (%.0fs left)" % (deadline - time.time()))
            return
        key0 = st.get("key")
        answer = solve_page(model, dry, deadline=deadline, key0=key0)
        if dry:
            return
        if answer is None:
            return
        st = hc.state()
        if deadline is not None and time.time() > deadline - 1:
            print("out of time before submitting; not pressing the action button")
            return
        if not (st and st["open"] and (key0 is None or st.get("key") == key0)):
            print("challenge no longer the same; not submitting")
            return
        time.sleep(0.4)
        hc.click(list(hc.BUTTON))
        end = time.time() + 5
        while time.time() < end and hc.visible():
            time.sleep(0.3)
        st = hc.state()
        if st and not st["open"]:
            print("popup closed (%s)" % st["why"])
            return
    print("page limit reached")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["shot", "ask", "run"])
    ap.add_argument("shot", nargs="?")
    ap.add_argument("--model", default=None, help="override the model from vision.json")
    ap.add_argument("--frames", action="store_true")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    if a.cmd == "shot":
        print(shoot())
    elif a.cmd == "ask":
        answer, dt = ask(a.shot, a.model, a.frames)
        print("%.1fs" % dt, json.dumps(answer, ensure_ascii=False, indent=1))
    else:
        run(a.model, a.dry)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, KeyError) as e:
        print("error: %s" % e, file=sys.stderr)
        sys.exit(1)
