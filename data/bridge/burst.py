#!/usr/bin/env python3
"""Burst-capture a region of the bridge browser and tile the frames into one contact sheet.

  burst.py NAME N [X Y W H COLS]      default region: the challenge image (400,263,480,330)

Frames are taken as fast as tabs.captureTab allows (about one per second); the header of
each tile gives the frame index and the offset from the first frame in seconds.
"""
import base64
import io
import sys
import time

from PIL import Image, ImageDraw

import br

name, n = sys.argv[1], int(sys.argv[2])
x, y, w, h, cols = (int(v) for v in (sys.argv[3:8] or (400, 263, 480, 330, 3)))
frames, t0 = [], time.time()
for i in range(n):
    data = br.call("shot")
    img = Image.open(io.BytesIO(base64.b64decode(data.split(",", 1)[1]))).crop((x, y, x + w, y + h)).convert("RGB")
    frames.append((time.time() - t0, img))
rows = (n + cols - 1) // cols
sheet = Image.new("RGB", (cols * w, rows * (h + 14)), "white")
d = ImageDraw.Draw(sheet)
for i, (t, img) in enumerate(frames):
    ox, oy = (i % cols) * w, (i // cols) * (h + 14)
    sheet.paste(img, (ox, oy + 14))
    d.text((ox + 4, oy + 1), "#%d  +%.1fs" % (i, t), fill="black")
out = "%s/%s.png" % (br.RUN, name)
sheet.save(out)
print(out, "frames=%d span=%.1fs" % (n, frames[-1][0]))
