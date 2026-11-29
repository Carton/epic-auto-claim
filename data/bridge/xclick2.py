#!/usr/bin/env python3
"""Real mouse click at viewport coordinates of the bridge browser: xclick2.py X Y"""
import os
import sys, time
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.realpath(__file__)))
import br
x, y = float(sys.argv[1]), float(sys.argv[2])
o = br.eval_js("return {sx: mozInnerScreenX, sy: mozInnerScreenY, dpr: devicePixelRatio}")
tx, ty = o["sx"] + x * o["dpr"], o["sy"] + y * o["dpr"]
loc = dict(p.split(":", 1) for p in br.xdo("getmouselocation").split()[0:2])
cx, cy = int(loc["x"]), int(loc["y"])
for step in (35, 65, 85, 100):
    br.xdo("mousemove", str(int(cx + (tx - cx) * step / 100)), str(int(cy + (ty - cy) * step / 100)))
    time.sleep(0.05)
time.sleep(0.3)
br.xdo("mousedown", "1"); time.sleep(0.1); br.xdo("mouseup", "1")
print("clicked screen", int(tx), int(ty))
