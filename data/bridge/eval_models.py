#!/usr/bin/env python3
"""Evaluate vision models on real hCaptcha challenges recovered from the Firefox cache.

  eval_models.py [MODEL ...]        default: gpt-4o gpt-6-luna gpt-6.1-terra

The challenge images (data/bridge/run/captcha-testset, gitignored) were pulled from the
browser's disk cache after the 2026-11-27 solves. Each case composes the image into a
520x570 popup (teal instruction bar, picture area, tray pieces where applicable) exactly
like production shows it, grids it like solve.py does, and sends the production prompt.
Answers are scored against the ground truth boxes, which were adjudicated by zooming into
every item (the 2026-11-29 run: gpt-4o 3/7, gpt-6-luna 7/7 slow, gpt-6.1-terra 7/7 fastest,
gpt-6.2-astra 7/7 - hence the default model gpt-6.1-terra in data/config.json).
"""
import glob
import os
import sys
import time

from PIL import Image, ImageDraw

BR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, BR)
import solve  # noqa: E402  (prompt, grid, parse, check)

HERE = os.path.join(BR, "run", "captcha-testset")
if not os.path.isdir(HERE):
    raise SystemExit("the regression set %s is not on this machine (it is not part of the "
                     "repo); record challenges with solve.py shot and adjudicate them first" % HERE)
POPUP = (520, 570)          # the production popup size
PIC = (20, 150, 500, 480)   # where the challenge image sits inside it
TEAL = (30, 10, 490, 120)

# name -> (challenge image, instruction, pieces to paste into the tray [(img, cx, cy)], truth)
# truth: list of (what, [fx1, fy1, fx2, fy2]) in fractions of the challenge image
CASES = [
    ("find-1x", "1127-1405-f066da19a90d.png", "Find all objects based on the number indicated", [],
     [("pencil-chick with pink hat", [0.28, 0.50, 0.45, 0.76]),
      ("pineapple", [0.28, 0.75, 0.45, 0.99])]),
    # column pattern: col 1 is all koalas (row 2 empty), col 2 all red birds (row 4 empty);
    # tray order matches the truth order so the scorer can check the pairing
    ("pattern-drag", "1126-1633-0f1d6eecf852.png", "Drag both animal icons into the empty spaces to complete the pattern",
     [("1126-1633-cda930519fcf.png", 0.84, 0.25), ("1126-1633-97fc98ad65c2.png", 0.84, 0.72)],
     [("koala -> empty row2 col1", [0.05, 0.26, 0.22, 0.50]),
      ("red bird -> empty row4 col2", [0.22, 0.72, 0.41, 0.97])]),
    ("drag-outline-a", "1127-1339-b091639e35c9.png", "Drag the shape to its matching outline",
     [("1127-1339-b91f1b9f03b3.png", 0.83, 0.50)],
     [("piece -> the zigzag outline at the right", [0.42, 0.24, 0.62, 0.62])]),
    ("drag-outline-b", "1127-1345-bccedb874df1.png", "Drag the shape to its matching outline",
     [("1127-1345-c00d96af7acc.png", 0.83, 0.50)],
     [("piece -> the compact zigzag outline top left", [0.17, 0.16, 0.35, 0.36])]),
    ("loops-a", "1127-1351-a3d24e92d034.png", "Click on the TWO loops that are closed", [],
     [("middle yellow oval", [0.32, 0.24, 0.56, 0.68]),
      ("bottom violet ellipse", [0.28, 0.73, 0.57, 0.97])]),
    ("loops-b", "1127-1352-5518abc3a4a6.png", "Click on the TWO loops that are closed", [],
     [("top-left tall oval", [0.10, 0.05, 0.30, 0.55]),
      ("bottom-right oval", [0.55, 0.68, 0.82, 0.97])]),
    ("loops-c", "1127-1353-ffae7c6f639a.png", "Click on the TWO loops that are closed", [],
     [("left tall loop", [0.08, 0.16, 0.32, 0.58]),
      ("middle yellow loop", [0.35, 0.10, 0.55, 0.58])]),
]


def compose(case):
    _, src, instr, pieces, _ = case
    popup = Image.new("RGB", POPUP, (16, 16, 20))
    d = ImageDraw.Draw(popup)
    d.rounded_rectangle(TEAL, radius=6, fill=(0, 122, 133))
    f = Image.open(os.path.join(HERE, src)).convert("RGB")
    f = f.resize((PIC[2] - PIC[0], PIC[3] - PIC[1]), Image.LANCZOS)
    popup.paste(f, (PIC[0], PIC[1]))
    for piece, cx, cy in pieces:
        p = Image.open(os.path.join(HERE, piece)).convert("RGB")
        pw = int((PIC[2] - PIC[0]) * 0.17)
        p = p.resize((pw, int(p.height * pw / p.width)), Image.LANCZOS)
        px, py = int(PIC[0] + (PIC[2] - PIC[0]) * cx - p.width / 2), int(PIC[1] + (PIC[3] - PIC[1]) * cy - p.height / 2)
        popup.paste(p, (px, py))
    d.text((POPUP[0] / 2 - 6 * len(instr) / 2, 55), instr, fill="white")
    return popup


def popup_frac(fx, fy):
    """Fractions of the challenge image -> percentages of the popup."""
    x = (PIC[0] + fx * (PIC[2] - PIC[0])) / POPUP[0] * 100
    y = (PIC[1] + fy * (PIC[3] - PIC[1])) / POPUP[1] * 100
    return x, y


def score(answer, case):
    """Hits require: exactly as many actions as the truth expects (no extra clicks), every truth
    item hit exactly once, and for drag cases every piece taken FROM its tray slot."""
    truth = case[4]
    items = [i.get("box") for i in answer.get("items") or [] if isinstance(i, dict)]
    drags = [d for d in answer.get("drags") or [] if isinstance(d, dict)]
    pieces = case[3]
    fail = [(w, False) for w, _ in truth]
    if pieces:  # drag case: drags only, piece i from tray slot i to truth target i, pairwise
        if items or not drags or len(drags) != len(pieces) or len(drags) != len(truth):
            return fail, [d.get("to_box") for d in drags]
        hits = []
        for idx, ((piece, cx, cy), (what, box)) in enumerate(zip(pieces, truth)):
            px, py = popup_frac(cx, cy)
            x1, y1 = popup_frac(*box[:2]); x2, y2 = popup_frac(*box[2:])
            b = drags[idx]
            ok = (isinstance(b.get("from_box"), list) and len(b["from_box"]) == 4 and
                  abs((b["from_box"][0] + b["from_box"][2]) / 2 - px) < 8 and
                  abs((b["from_box"][1] + b["from_box"][3]) / 2 - py) < 8 and
                  isinstance(b.get("to_box"), list) and len(b["to_box"]) == 4 and
                  x1 - 2 <= (b["to_box"][0] + b["to_box"][2]) / 2 <= x2 + 2 and
                  y1 - 2 <= (b["to_box"][1] + b["to_box"][3]) / 2 <= y2 + 2)
            hits.append((what, ok))
        return hits, [d.get("to_box") for d in drags]
    if drags:  # click case: mixed-in drags are an extra action and fail
        return fail, []
    targets = items
    if len(targets) != len(truth):  # extra or missing clicks fail
        return fail, targets
    hits, used = [], [False] * len(targets)
    for what, (fx1, fy1, fx2, fy2) in truth:
        x1, y1 = popup_frac(fx1, fy1); x2, y2 = popup_frac(fx2, fy2)
        hit = False
        for i, b in enumerate(targets):
            if isinstance(b, list) and len(b) == 4 and not used[i] and \
                    x1 - 2 <= (b[0] + b[2]) / 2 <= x2 + 2 and y1 - 2 <= (b[1] + b[3]) / 2 <= y2 + 2:
                used[i] = hit = True
                break
        hits.append((what, hit))
    return hits, targets


def run(model):
    rows = []
    for case in CASES:
        shot = os.path.join(HERE, "shots-" + model.replace("/", "_"), case[0])
        os.makedirs(shot, exist_ok=True)
        popup = compose(case)
        solve.grid(popup.resize((1080, 1180), Image.LANCZOS)).save(os.path.join(shot, "g0.png"))
        try:
            t0 = time.time()
            answer, dt = solve.ask(shot, model)
        except RuntimeError as e:
            rows.append((case[0], "ERROR %.0fs %s" % (time.time() - t0, str(e)[:90]), 0, []))
            continue
        hits, boxes = score(answer, case)
        ok = all(h for _, h in hits)
        rows.append((case[0], "conf=%s %.1fs" % (answer.get("confidence"), dt), ok, hits))
    passed = sum(1 for r in rows if r[2] is True)
    return passed, rows


def main():
    models = sys.argv[1:] or ["gpt-4o", "gpt-6-luna", "gpt-6.1-terra"]
    print("%d cases, ground truth in image-fraction boxes; a case passes when every expected item is hit" % len(CASES))
    for m in models:
        passed, rows = run(m)
        print("\n=== %s: %d/%d passed" % (m, passed, len(CASES)))
        for name, info, ok, hits in rows:
            mark = "PASS" if ok is True else ("FAIL" if ok is False else "ERR ")
            detail = " ".join("%s:%s" % (w.split(" -> ")[0][:14], "+" if h else "-") for w, h in hits)
            print("  %s %-14s %-22s %s" % (mark, name, info, detail))


if __name__ == "__main__":
    main()
