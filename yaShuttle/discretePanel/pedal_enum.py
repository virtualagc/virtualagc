#!/usr/bin/env python3
"""FIND OUT HOW A SET OF RUDDER PEDALS REPORTS ITSELF, and write the mapping down.

USB rudder pedals (the Logitech G / Saitek Pro Flight pedals have a rudder and a left and a right toe brake) are
ordinary HID game controllers; which axis number carries which control, which way it reads, and whether the toe
brakes are separate axes or are folded into the rudder differs by operating system, driver and firmware.  Not
guessed here: this program asks you to move each control and sees which axis moved.

    pedal_enum.py --list              every joystick SDL sees: index, name, GUID, axes, buttons, hats
    pedal_enum.py --probe [INDEX]     the raw axis values, live at 5 Hz (Ctrl-C to stop)
    pedal_enum.py [INDEX] [--out F]   the guided identification; writes a profile (default
                                      ~/.config/nsts/pedals.json) and prints it

The guided run takes a resting baseline (feet off), then for each control -- rudder left, rudder right, left toe
brake, right toe brake -- asks you to hold it fully for a moment and names the axis that moved furthest.  Per
control it records the axis, its resting value, its value at full travel and the sign, so a consumer can compute
(raw - rest) / (full - rest) -> 0..1.  It reports when two controls land on one axis (a combined brake) and when a
control moved several axes at once (a linked mechanism).  Nothing is sent to the simulation.
"""
import argparse
import json
import os
import sys
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")      # joysticks need no window
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

CONTROLS = (("rudder_left", "the RUDDER pedal to the LEFT (left foot forward / right foot back)"),
            ("rudder_right", "the RUDDER pedal to the RIGHT"),
            ("brake_left", "the LEFT toe brake (tip the LEFT pedal's top forward), rudder centred"),
            ("brake_right", "the RIGHT toe brake (tip the RIGHT pedal's top forward), rudder centred"))
NOISE = 0.08            # an axis must move this much of its -1..1 range to count


def sample(js, seconds):
    """Mean and extremes of every axis over SECONDS."""
    import pygame as pg
    n = js.get_numaxes()
    lo, hi, tot, k = [9.0] * n, [-9.0] * n, [0.0] * n, 0
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        pg.event.pump()
        for i in range(n):
            v = js.get_axis(i)
            lo[i], hi[i], tot[i] = min(lo[i], v), max(hi[i], v), tot[i] + v
        k += 1
        time.sleep(0.01)
    return [t / max(k, 1) for t in tot], lo, hi


def listing(pg):
    n = pg.joystick.get_count()
    if not n:
        print("no joystick found -- plug the device in (and, on Linux, check `ls -l /dev/input/js*` and its permissions)")
    for i in range(n):
        js = pg.joystick.Joystick(i)
        print("%d: %-40s guid=%s axes=%d buttons=%d hats=%d" % (i, js.get_name(), js.get_guid(), js.get_numaxes(),
                                                                js.get_numbuttons(), js.get_numhats()))
    return n


def probe(js):
    import pygame as pg
    print("%s: %d axes; Ctrl-C to stop" % (js.get_name(), js.get_numaxes()))
    try:
        while True:
            pg.event.pump()
            print("  ".join("a%d %+.3f" % (i, js.get_axis(i)) for i in range(js.get_numaxes())), flush=True)
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass


def guided(js, out):
    import pygame as pg
    print("%s: %d axes.  Feet off the pedals, everything at rest..." % (js.get_name(), js.get_numaxes()))
    input("Press Enter to take the baseline: ")
    rest, lo, hi = sample(js, 1.0)
    jitter = [h - l for l, h in zip(lo, hi)]
    print("baseline: " + "  ".join("a%d %+.3f" % (i, v) for i, v in enumerate(rest)))
    found = {}
    for name, how in CONTROLS:
        input("\nPress Enter, THEN hold %s fully for two seconds: " % how)
        time.sleep(0.4)
        mean, lo, hi = sample(js, 1.5)
        moved = sorted(((abs(m - r), i) for i, (m, r) in enumerate(zip(mean, rest)) if abs(m - r) > max(NOISE, 3 * jitter[i])),
                       reverse=True)
        if not moved:
            print("  nothing moved more than %.2f -- not recorded; try again with a firmer press" % NOISE)
            continue
        axis = moved[0][1]
        found[name] = {"axis": axis, "rest": round(rest[axis], 4), "full": round(mean[axis], 4),
                       "sign": 1 if mean[axis] > rest[axis] else -1,
                       "also_moved": [i for _d, i in moved[1:]]}
        print("  -> axis %d: rest %+.3f, full %+.3f%s" % (axis, rest[axis], mean[axis],
                                                       ("   (also moved: " + ", ".join(
                                                           "a%d" % i for _d, i in moved[1:]) + ")") if len(moved) > 1 else ""))
    notes = []
    by_axis = {}
    for name, rec in found.items():
        by_axis.setdefault(rec["axis"], []).append(name)
    for axis, names in sorted(by_axis.items()):
        if len(names) > 1 and set(names) != {"rudder_left", "rudder_right"} and set(names) != {"brake_left", "brake_right"}:
            notes.append("axis %d carries %s: those controls share it" % (axis, " and ".join(names)))
        if set(names) == {"brake_left", "brake_right"}:
            notes.append("axis %d is a COMBINED brake (left and right on one axis): differential braking needs another "
                         "source" % axis)
    for n in notes:
        print("NOTE: " + n)
    profile = {"device": js.get_name(), "guid": js.get_guid(), "axes": js.get_numaxes(), "controls": found, "notes": notes,
               "recorded": time.strftime("%Y-%m-%d %H:%M:%S")}
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as f:
        json.dump(profile, f, indent=1)
    print("\nwrote %s\n%s" % (out, json.dumps(profile, indent=1)))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("index", nargs="?", type=int, default=None, help="joystick index (see --list)")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--out", default=os.path.expanduser("~/.config/nsts/pedals.json"))
    a = ap.parse_args()
    import pygame as pg
    pg.init()
    pg.joystick.init()
    n = listing(pg)
    if a.list or not n:
        return 0 if n else 1
    index = a.index
    if index is None:
        if n == 1:
            index = 0
        else:
            index = int(input("Which index are the pedals? "))
    js = pg.joystick.Joystick(index)
    if a.probe:
        probe(js)
    else:
        guided(js, a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
