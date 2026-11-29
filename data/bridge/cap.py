#!/usr/bin/env python3
"""Screenshot of a viewport region of the bridge browser, enlarged for reading puzzles.

  cap.py NAME [X Y W H SCALE]      default region: the hCaptcha challenge (370,118,540,590) at 2x
"""
import os
import sys
import time

from PIL import Image

import br

name = sys.argv[1]
x, y, w, h, scale = (int(v) for v in (sys.argv[2:7] or (370, 118, 540, 590, 2)))
t0 = time.time()
full = br.shot(name + "-full.png")
img = Image.open(full).crop((x, y, x + w, y + h))
if scale != 1:
    img = img.resize((w * scale, h * scale), Image.LANCZOS)
out = os.path.join(br.RUN, name + ".png")
img.save(out)
print(out, "%.1fs" % (time.time() - t0))
