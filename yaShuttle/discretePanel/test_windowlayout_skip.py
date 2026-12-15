#!/usr/bin/env python3
"""restore_layout leaves a window that is already where the layout says alone (owner, 2026-12-15: a layout re-applied in the middle of a recording
moved, minimised and unminimised windows that were already right, and put a window across two monitors somewhere new each time)."""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import windowLayout as W

bad = 0
def check(ok, what):
    global bad
    print("%-5s %s" % ("ok" if ok else "FAIL", what))
    bad += 0 if ok else 1

geo = {"a": (100, 100, 300, 200), "b": (50, 60, 300, 200), "c": (0, 0, 800, 600)}   # a: already right; b: wrong; c: straddles, the WM clamps it
placed, minimised = [], []
minimised_now = {"a": True}

def fake_windows():
    return [dict(id=i, pid=1, role="role" + i, title=i) for i in "abc"]

def fake_place(wid, x, y, w=None, h=None, verbose=False):
    placed.append(wid)
    if wid == "b":
        geo["b"] = (x, y, w, h)
        return True
    if wid == "c":                                # the window manager keeps it at (0, 0)
        return (-(x - 0), -(y - 0))
    return True

W.windows, W.geometry, W.place = fake_windows, (lambda wid: geo.get(wid)), fake_place
W.is_minimized = lambda wid: minimised_now.get(wid, False)
W.minimize = lambda wid: minimised.append(wid)
W._xscale = lambda: 1
layout = {"windows": [dict(role="rolea", x=100, y=100, w=300, h=200, min=True), dict(role="roleb", x=10, y=20, w=300, h=200),
                      dict(role="rolec", x=1900, y=50, w=800, h=600)]}
path = tempfile.mktemp(suffix=".layout")
json.dump(layout, open(path, "w"))
W.restore_layout(path, log=lambda t: None)
check(placed == ["b", "c"], "first pass: the window already right is not touched (placed %s)" % placed)
check(minimised == [], "first pass: a window that is already minimised is not minimised again (%s)" % minimised)
del placed[:]
W.restore_layout(path, log=lambda t: None)
check(placed == [], "second pass: nothing is moved, the straddling window included (placed %s)" % placed)
geo["c"] = (400, 400, 800, 600)                   # someone dragged it: it is placed again
W.restore_layout(path, log=lambda t: None)
check(placed == ["c"], "a window that was moved since is placed again (%s)" % placed)
os.unlink(path)
print("ALL PASSED" if not bad else "%d FAILED" % bad)
sys.exit(1 if bad else 0)
