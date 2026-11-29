#!/usr/bin/env python3
"""Real mouse drag between viewport coordinates of the bridge browser: xdrag.py X1 Y1 X2 Y2"""
import os
import sys, time
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.realpath(__file__)))
import br
x1, y1, x2, y2 = map(float, sys.argv[1:5])
o = br.eval_js("return {sx: mozInnerScreenX, sy: mozInnerScreenY, dpr: devicePixelRatio}")
s = o["dpr"]
sx, sy, tx, ty = o["sx"] + x1 * s, o["sy"] + y1 * s, o["sx"] + x2 * s, o["sy"] + y2 * s
br.xdo("mousemove", str(int(sx)), str(int(sy))); time.sleep(0.3)
br.xdo("mousedown", "1"); time.sleep(0.25)
for i in range(1, 13):
    br.xdo("mousemove", str(int(sx + (tx - sx) * i / 12)), str(int(sy + (ty - sy) * i / 12))); time.sleep(0.03)
time.sleep(0.2)
br.xdo("mouseup", "1")
