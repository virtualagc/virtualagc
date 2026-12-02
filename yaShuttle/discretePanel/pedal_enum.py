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
    pedal_enum.py --kind throttle     the same for a THROTTLE LEVER (the speedbrake/thrust controller): the lever fully forward
                                      (the closed end) and fully back (the open end), then a button for TAKEOVER; writes
                                      ~/.config/nsts/throttle.json for sbtc.py.  Not tried on a real device (2026-12-02).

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


def guided_throttle(js, out):
    """The throttle lever's two ends and a TAKEOVER button.  Records, per end, the axis and its value; the lever's position is then
    (raw - closed) / (open - closed), which is right whichever way the device reports it."""
    import pygame as pg
    print("%s: %d axes, %d buttons.  Lever and buttons at rest..." % (js.get_name(), js.get_numaxes(), js.get_numbuttons()))
    input("Press Enter to take the baseline (do not touch the lever; the one to use may be any lever on the device): ")
    rest, lo, hi = sample(js, 1.0)
    jitter = [h - l for l, h in zip(lo, hi)]
    found = {}
    for name, how in (("lever_closed", "the LEVER you will use fully FORWARD (the CLOSED end: speedbrake in)"),
                      ("lever_open", "the SAME lever fully BACK (the OPEN end: speedbrake out)")):
        input("\nPress Enter, THEN hold %s for two seconds: " % how)
        time.sleep(0.4)
        mean, _lo, _hi = sample(js, 1.5)
        moved = sorted(((abs(m - r), i) for i, (m, r) in enumerate(zip(mean, rest)) if abs(m - r) > max(NOISE, 3 * jitter[i])),
                       reverse=True)
        if not moved:
            # a lever resting AT an end does not move from the baseline: take the axis that moves on the OTHER end
            print("  nothing moved from the baseline -- if the lever was already at this end, that is fine; the other end will name the axis")
            found[name] = {"axis": None, "value": None}
            continue
        axis = moved[0][1]
        found[name] = {"axis": axis, "value": round(mean[axis], 4), "also_moved": [i for _d, i in moved[1:]]}
        print("  -> axis %d at %+.3f%s" % (axis, mean[axis], ("   (also moved: " + ", ".join("a%d" % i for _d, i in moved[1:]) + ")")
                                          if len(moved) > 1 else ""))
    axes = {f["axis"] for f in found.values() if f["axis"] is not None}
    notes = []
    if len(axes) != 1:
        notes.append("the two ends did not name one axis (%s): record again, moving ONE lever through its whole travel" % sorted(axes))
    else:
        axis = next(iter(axes))
        for name in found:
            if found[name]["axis"] is None:             # the end the lever started at: the baseline is its value
                found[name] = {"axis": axis, "value": round(rest[axis], 4)}
    print("\nNow a button for TAKEOVER: press and hold the one you want for two seconds.")
    input("Press Enter, THEN press it: ")
    time.sleep(0.4)
    seen = {}
    end = time.monotonic() + 2.0
    while time.monotonic() < end:
        pg.event.pump()
        for b in range(js.get_numbuttons()):
            if js.get_button(b):
                seen[b] = seen.get(b, 0) + 1
        time.sleep(0.02)
    button = max(seen, key=seen.get) if seen else None
    if button is None:
        notes.append("no button seen: sbtc.py will have no takeover button (use T, or the window)")
    else:
        found["takeover"] = {"button": button}
        print("  -> button %d" % button)
    for n in notes:
        print("NOTE: " + n)
    profile = {"kind": "throttle", "device": js.get_name(), "guid": js.get_guid(), "axes": js.get_numaxes(),
               "buttons": js.get_numbuttons(), "controls": found, "notes": notes, "recorded": time.strftime("%Y-%m-%d %H:%M:%S")}
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as f:
        json.dump(profile, f, indent=1)
    print("\nwrote %s\n%s" % (out, json.dumps(profile, indent=1)))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("index", nargs="?", type=int, default=None, help="joystick index (see --list)")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--kind", choices=("pedals", "throttle"), default="pedals", help="what is being identified")
    ap.add_argument("--out", default=None, help="the profile file (default ~/.config/nsts/pedals.json or throttle.json)")
    a = ap.parse_args()
    if a.out is None:
        a.out = os.path.expanduser("~/.config/nsts/%s.json" % ("throttle" if a.kind == "throttle" else "pedals"))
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
    elif a.kind == "throttle":
        guided_throttle(js, a.out)
    else:
        guided(js, a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
