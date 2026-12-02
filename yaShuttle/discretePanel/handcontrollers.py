#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The orbiter's hand controllers, from a physical joystick.

A hand controller is not something a 2-D window can stand in for, so this
program has none: it reads a joystick through pygame (SDL2's joystick
support, the same on Linux, macOS and Windows) and drives the controller's
contacts on the forward MDMs the way panelO6.py drives the panel switches --
datagrams on each MDM's hardware-side bus, the reference's `_FFk_mdmIO`
(port base + 100 + k - 1), five big-endian halfwords: op (1 SET, 2 RESET),
card type, card << 8 | channel, count (1), the bits.  yaGPC2's mdmdev.c ORs
them into the FF DSCRT words PASS reads.

THE TRANSLATIONAL HAND CONTROLLER (THC).  Six contacts, +/-X, +/-Y, +/-Z,
three of each (A/B/C on FF1/FF2/FF3), voted 2 of 3 (crew-switches-OPS2.md,
section A; GR2ORB.hal 188-210, CGBIH1.hal 2567-2578 and 2902-2913):

    forward THC   DSCRT4  = DIL card 6  channel 0, bits 8-13
    aft THC       DSCRT12 = DIL card 15 channel 0, bits 8-13
    +X 0x0100  -X 0x0080  +Y 0x0040  -Y 0x0020  +Z 0x0010  -Z 0x0008

+ and - on one axis at once zeroes the whole THC (GR0ORB.hal 67-104), so
the mapping never asserts both.  The aft THC is transformed by the A6U SENSE
switch inside PASS (GP0THC.hal 58-60); nothing here knows about it.

THE ROTATIONAL HAND CONTROLLER (RHC) is analog: each axis is three
transducers on three MDMs' AID cards, read in the HFE PROM read at words
21-35 (CGBIH1.hal 555-594, 1949-1987, 2950-2975; GR6ORB.hal 82-94):

    LH (CDR)  roll/pitch/yaw  FF1 FF2 FF3   AID card 1  ch 0/1/2
    RH (PLT)  roll/pitch/yaw  FF2 FF3 FF4   AID card 14 ch 0/1/2
    aft       roll            FF1 FF4 FF3   AID card 1  ch 5
              pitch / yaw     FF1 FF2 FF3   AID card 1  ch 6 / 7

A word is a signed halfword at 6400 counts a volt.  PASS turns it into
degrees at 4.762 deg/V (roll, pitch) and 2.777 deg/V (yaw), works out
detent (out at 1.725 / 0.975 deg) and softstop (21.17 / 11.41 deg, about
4.4 V) itself, mid-value selects the three, and zeroes an RHC whose
transducers disagree (GP2ORB.hal 131-347, GRGFIX.hal, GRQRHC.hal).  So a
full-throw stick is sent as about 5 V -- past softstop near the end of its
travel, as the real one goes -- and 0 at rest, which is in detent.  They go
as op 4 VALUE records of type 6 (AID), every 50 ms and at once on a change.

Default mapping (Logitech Extreme 3D Pro; every entry overridable with
--config FILE, a JSON object of the same keys):

    hat left / right        THC -Y / +Y
    hat up / down           THC -Z / +Z      (THC up is -Z in orbiter axes)
    button 5 / button 3     THC +X / -X      (the upper thumb buttons)

Buttons are numbered as printed on the stick, 1-12 (pygame counts from 0).

Joystick profiles: --joysticks FILE selects JSON roles (name substring,
index or GUID) and per-stick axes, sign, scale, offset, deadband and THC
threshold/hysteresis, plus hats and one-based buttons. Without an explicit
file, ~/.config/nsts/joysticks.json then examples/joysticks.json are tried.
An explicit legacy --config overrides these implicit defaults; --joysticks
wins when both are explicit. --list-joysticks lists devices and resolved
roles; --probe prints raw values at 5 Hz without publishing control inputs.
Auto and both keep the virtual window and physical sticks active together.
Joystick remains windowless; virtual excludes physical sticks. Sources OR
THC contacts (opposites cancel) and sum/clip RHC counts before publication.
A second stick's forward motion commands physical +X, left -Y and positive
twist +Z; the station's aft wiring is applied after source merging.

The joystick may be connected or disconnected while this runs; while there
is none both controllers are held in detent.  An axis or the hat that has
not moved since the stick was opened is ALSO held in detent: SDL has no
value for it until the stick sends one, and this stick sends only changes,
so until then it reads -1 (seen on Linux and macOS alike).  On macOS the
app running this may also need Input Monitoring permission (System
Settings, Privacy & Security) for the stick's input to arrive.

    python3 handcontrollers.py                  (the CDR: LH RHC, forward THC)
    python3 handcontrollers.py --rhc aft --port-base 7300   (aft RHC and THC)
    python3 handcontrollers.py --rhc rh         (the PLT: RH RHC, no THC)
    python3 handcontrollers.py --test "+X 2"    (no joystick:
                                     hold +X for 2 s, release, and exit)
    python3 handcontrollers.py --rhc lh --test-rhc "roll 0.5 3"
                                    (no joystick: half right roll for 3 s)

The stick's axes: 0 = X (roll), 1 = Y (pitch), 2 = twist (yaw).  Which sign
of each is the RHC's positive one is in "rhc_sign" (the source does not say;
it is set by flying it).
"""
import argparse
import json
import math
import os
import socket
import struct
import sys
import time

import discretes as D

MDM_IO_OFFSET = 100
OP_SET, OP_RESET = 1, 2
TYPE_DIL = 1
THC_CARD = {"fwd": (6, 0), "aft": (15, 0)}
THC_UNITS = (1, 2, 3)                       # contacts A, B, C
THC_BITS = {"+X": 0x0100, "-X": 0x0080, "+Y": 0x0040,
            "-Y": 0x0020, "+Z": 0x0010, "-Z": 0x0008}
THC_MASK = 0x01F8
# THE AFT THC'S WIRING: its physical movement (relative to its panel) closes
# the contacts of a DIFFERENT direction for Y and Z -- GPO (RNDZ CHB/DM-CH-08
# Rev B) Table 3.8-1, the "Display Outputs" column: +X -> +X, -X -> -X,
# +Y -> -Z, -Y -> +Z, +Z -> +Y, -Z -> -Y.  PASS then turns those contacts
# into body axes by the SENSE switch (GP0THC.hal THC_AFT_TRANS_TABLE), so in
# -Z sense in/out is toward/away from the target overhead, left/right body Y
# and up/down body X.  Every direction this program is given -- a key, a
# joystick, a script's `thc aft` -- is a PHYSICAL movement of the stick; the
# contacts it closes are the wired ones.  (Without this, a person flying the
# aft THC got PASS's response to the wrong axis for Y and Z, 2026-10-09.)
AFT_WIRING = {"+X": "+X", "-X": "-X", "+Y": "-Z", "-Y": "+Z", "+Z": "+Y", "-Z": "-Y"}
REPUBLISH_S = 0.25
TYPE_AID, OP_VALUE = 6, 4
RHC_FULL = 32000                 # counts at full throw: 5.0 V
RHC_SEND_S = 0.05
RHC_AXES = ("roll", "pitch", "yaw")
RHC_CHANNELS = {   # axis: [(MDM unit, AID card, channel)] for the 3 transducers
    "lh":  {"roll": [(1, 1, 0), (2, 1, 0), (3, 1, 0)],
            "pitch": [(1, 1, 1), (2, 1, 1), (3, 1, 1)],
            "yaw": [(1, 1, 2), (2, 1, 2), (3, 1, 2)]},
    "rh":  {"roll": [(2, 14, 0), (3, 14, 0), (4, 14, 0)],
            "pitch": [(2, 14, 1), (3, 14, 1), (4, 14, 1)],
            "yaw": [(2, 14, 2), (3, 14, 2), (4, 14, 2)]},
    "aft": {"roll": [(1, 1, 5), (4, 1, 5), (3, 1, 5)],
            "pitch": [(1, 1, 6), (2, 1, 6), (3, 1, 6)],
            "yaw": [(1, 1, 7), (2, 1, 7), (3, 1, 7)]},
}

# THE RUDDER PEDALS (the LH / RH RPTA, AID card 1 / 14 channel 3, CGBIH1.hal 579-586) are not a stick axis: a crew script's
# `rhc lh pedal FRACTION SECONDS` holds them (PASS's rudder-pedal input, which steers the nose wheel in ROLL/YAW CSS, GCDAER.hal
# 671-681).  Kept apart from RHC_AXES so the stick, the joystick and the window are untouched; sent only while a script holds them.
PEDAL_CHANNELS = {"lh": [(1, 1, 3), (2, 1, 3), (3, 1, 3)], "rh": [(2, 14, 3), (3, 14, 3), (4, 14, 3)], "aft": []}

DEFAULT_MAP = {
    "hat_x": ["-Y", "+Y"],        # hat value -1, +1
    "hat_y": ["+Z", "-Z"],        # SDL hat y: -1 is DOWN, +1 is UP
    "buttons": {"5": "+X", "3": "-X"},     # printed button numbers
    "rhc_axis": {"roll": 0, "pitch": 1, "yaw": 2},
    "rhc_sign": {"roll": 1, "pitch": 1, "yaw": 1},
    "rhc_deadband": 0.05,        # of full throw; the Extreme 3D Pro rests within 0.04
}


# PASS's own conversion, AID counts to degrees: 6400 counts a volt, then
# 4.762 deg/V roll and pitch, 2.777 yaw (CGCFL3.hal 102-107).
RHC_DEG_PER_COUNT = {"roll": 4.762 / 6400, "pitch": 4.762 / 6400, "yaw": 2.777 / 6400}
STATUS_S = 0.2


class Status:
    """What the joystick is commanding, in PASS's terms, so the settings can
    be checked by eye.  On a terminal one line, rewritten in place; when
    stdout is not a terminal (simulatePASS's log) a line only on a change."""

    def __init__(self, rhc, thc, enabled):
        self.rhc, self.thc = rhc, thc
        self.tty = sys.stdout.isatty()
        self.enabled = enabled
        self.last = None
        self.when = 0.0

    HAT = {(0, 1): "UP", (0, -1): "DOWN", (-1, 0): "LEFT", (1, 0): "RIGHT",
           (-1, 1): "UP-LEFT", (1, 1): "UP-RIGHT", (-1, -1): "DOWN-LEFT",
           (1, -1): "DOWN-RIGHT"}

    def show(self, counts, thc_bits, js=None):
        if not self.enabled:
            return
        raw = ""
        if js is not None:
            btns = [str(i + 1) for i in range(js.get_numbuttons()) if js.get_button(i)]
            hat = self.HAT.get(js.get_hat(0), "-") if js.get_numhats() else "-"
            raw = "   [buttons %s  hat %s]" % (",".join(btns) or "-", hat)
        rhc = "  ".join("%s %+6.1f" % (a.upper(), counts[a] * RHC_DEG_PER_COUNT[a])
                        for a in RHC_AXES)
        thc = " ".join(d for d, b in THC_BITS.items() if thc_bits & b) or "-"
        line = "RHC %s  %s deg" % (self.rhc.upper(), rhc)
        if self.thc:
            line += "   THC %s  %s" % (self.thc.upper(), thc)
        line += raw
        now = time.monotonic()
        if self.tty:
            if line != self.last and now - self.when >= STATUS_S:
                sys.stdout.write("\r" + line + "   ")
                sys.stdout.flush()
                self.last, self.when = line, now
        else:
            coarse = (tuple(round(counts[a] * RHC_DEG_PER_COUNT[a]) for a in RHC_AXES),
                      thc_bits, raw)
            if coarse != self.last:
                print("handcontrollers: " + line, flush=True)
                self.last = coarse


def log(msg):
    print("handcontrollers: %s" % msg, flush=True)


class AuxSender:
    """The aux keys held, to pedals.py and sbtc.py: 'ctl held ACTION ...' on the crew-script port, on a change and every 0.25 s
    (UDP; the receivers let go of a key whose state stops arriving for 0.6 s, so a lost datagram cannot leave a brake on)."""
    def __init__(self):
        self.last, self.t = None, 0.0

    def send(self, held):
        now = time.monotonic()
        if held == self.last and now - self.t < 0.25:
            return
        try:
            import crewscript
            crewscript.send_hc("ctl held " + " ".join(sorted(held)), D.PORT_BASE)
        except OSError:
            pass
        if held != self.last and not sys.stdout.isatty():
            log("aux keys: %s" % (" ".join(sorted(held)) or "none"))
        self.last, self.t = set(held), now


class Publisher:
    """The THC's contacts; station None (the PLT's, who has no THC) sends
    nothing."""
    def __init__(self, station):
        self.station = station
        self.card, self.ch = THC_CARD[station] if station else (None, None)
        self.sock = D.sender()
        self.bits = 0
        self.sent = None
        self.last_send = 0.0

    def send(self, force=False):
        if self.station is None:
            return
        now = time.monotonic()
        if not force and self.bits == self.sent and now - self.last_send < REPUBLISH_S:
            return
        wired = self.bits
        if self.station == "aft":
            wired = 0
            for k, b in THC_BITS.items():
                if self.bits & b:
                    wired |= THC_BITS[AFT_WIRING[k]]
        for u in THC_UNITS:
            port = D.PORT_BASE + MDM_IO_OFFSET + u - 1
            for op, w in ((OP_RESET, THC_MASK & ~wired), (OP_SET, wired)):
                if w:
                    self.sock.sendto(struct.pack(">HHHHH", op, TYPE_DIL,
                                                 (self.card << 8) | self.ch, 1, w),
                                     (D.GROUP, port))
        if self.bits != self.sent and not sys.stdout.isatty():
            on = [k for k, b in THC_BITS.items() if self.bits & b]
            log("%s THC %s%s" % (self.station.upper(), " ".join(on) or "in detent",
                                 "" if self.station != "aft" or not on else
                                 " (contacts %s)" % " ".join(AFT_WIRING[k] for k in on)))
        self.sent = self.bits
        self.last_send = now


class RhcPublisher:
    def __init__(self, which, sock):
        self.which = which
        self.sock = sock
        self.counts = dict((a, 0) for a in RHC_AXES)
        self.sent = None
        self.last_send = 0.0

    def send(self, force=False):
        now = time.monotonic()
        if not force and self.counts == self.sent and now - self.last_send < RHC_SEND_S:
            return
        for axis in RHC_AXES:
            v = max(-32767, min(32767, int(self.counts[axis])))
            for u, card, ch in RHC_CHANNELS[self.which][axis]:
                self.sock.sendto(struct.pack(">HHHHh", OP_VALUE, TYPE_AID,
                                             (card << 8) | ch, 1, v),
                                 (D.GROUP, D.PORT_BASE + MDM_IO_OFFSET + u - 1))
        ped = int(self.counts.get("pedal", 0))
        if ped != getattr(self, "pedal_sent", 0):
            for u, card, ch in PEDAL_CHANNELS[self.which]:
                self.sock.sendto(struct.pack(">HHHHh", OP_VALUE, TYPE_AID, (card << 8) | ch, 1,
                                             max(-32767, min(32767, ped))),
                                 (D.GROUP, D.PORT_BASE + MDM_IO_OFFSET + u - 1))
            self.pedal_sent = ped
        out = dict((a, self.counts[a] != 0) for a in RHC_AXES)
        was = dict((a, (self.sent or {}).get(a, 0) != 0) for a in RHC_AXES)
        if out != was and not sys.stdout.isatty():
            log("%s RHC %s" % (self.which.upper(),
                               " ".join(a for a in RHC_AXES if out[a]) or "in detent"))
        self.sent = dict(self.counts)
        self.last_send = now


def rhc_counts(js, mapping, seen=None):
    """The stick's deflection, as AID counts per RHC axis.  An axis not in
    `seen` -- no motion reported since the stick was opened -- is in detent."""
    out = {}
    db = mapping["rhc_deadband"]
    for axis in RHC_AXES:
        i = mapping["rhc_axis"][axis]
        v = js.get_axis(i) if i < js.get_numaxes() and (seen is None or i in seen) else 0.0
        if abs(v) < db:
            v = 0.0
        else:            # rescale so the deadband's edge is 0, not a step
            v = (abs(v) - db) / (1.0 - db) * (1 if v > 0 else -1)
        out[axis] = round(v * mapping["rhc_sign"][axis] * RHC_FULL)
    return out


def thc_bits(js, mapping, hat_seen=True):
    """The THC contacts the joystick is asking for, never + and - together.
    The hat counts only once it has reported a motion."""
    want = set()
    if js.get_numhats() > 0 and hat_seen:
        hx, hy = js.get_hat(0)
        if hx:
            want.add(mapping["hat_x"][0 if hx < 0 else 1])
        if hy:
            want.add(mapping["hat_y"][0 if hy < 0 else 1])
    for b, d in mapping["buttons"].items():
        i = int(b) - 1                     # printed number -> pygame index
        if 0 <= i < js.get_numbuttons() and js.get_button(i):
            want.add(d)
    for axis in "XYZ":
        if "+" + axis in want and "-" + axis in want:
            want -= {"+" + axis, "-" + axis}
    bits = 0
    for d in want:
        bits |= THC_BITS[d]
    return bits


def run_test_rhc(rp, spec):
    axis, frac, secs = spec.split()
    rp.counts[axis.lower()] = round(float(frac) * RHC_FULL)
    t_end = time.monotonic() + float(secs)
    while time.monotonic() < t_end:
        rp.send()
        time.sleep(0.02)
    rp.counts = dict((a, 0) for a in RHC_AXES)
    for _ in range(10):
        rp.send(force=True)
        time.sleep(RHC_SEND_S)


def run_test(pub, spec):
    direction, secs = spec.split()
    pub.bits = THC_BITS[direction.upper()]
    t_end = time.monotonic() + float(secs)
    while time.monotonic() < t_end:
        pub.send()
        time.sleep(0.05)
    pub.bits = 0
    for _ in range(4):
        pub.send(force=True)
        time.sleep(REPUBLISH_S)


# ---- THE VIRTUAL HAND CONTROLLERS ------------------------------------------
#
# When there is no joystick (or --input virtual), one window stands in for
# both controllers: the design WSL-integration drew up with Ron (2026-10-01).
#
#   RHC, --style split (touch): a knob for pitch/roll and a ring round it for
#     yaw, worked by separate fingers -- SDL's per-finger events, so two
#     fingers give all three axes at once.  Each springs back when lifted.
#   RHC, --style gimbal (mouse): left-drag is pitch/roll, right-drag is yaw,
#     by relative motion; the pointer is grabbed and hidden ONLY while a
#     button is held, and the axes spring back on release.
#   RHC from the keyboard, either style: arrows pitch/yaw, Q / E roll, a
#     fixed third of full throw -- past detent, short of softstop, which on
#     orbit is what the DAP's DISC RATE and PULSE modes respond to.
#   THC from the keyboard: on/off contacts, as the real THC is -- W/S +X/-X,
#     D/A +Y/-Y, R -Z (up), F +Z (down); Space and C still work for -Z and
#     +Z.  Opposite keys cancel.
#
# Signs: stick right is +roll, stick forward (pushed) is -pitch (nose down),
# twist right is +yaw, as the joystick path sends them (roll checked against
# PASS's rates).  Detent and softstop are drawn at PASS's own thresholds.
# Without keyboard focus the window says so and its keys count as released.

FULL_SIZE = 768        # --size units: 768 is the design (full) window, as in panelO6.py
VIRTUAL_KEY_DEFLECT = 1.0 / 3.0
VIRTUAL_DRAG_FULL = 160.0          # pointer pixels (at scale 1) for full throw
VIRTUAL_RING_FULL_DEG = 60.0       # ring rotation for full yaw
# PASS's thresholds as fractions of full throw (RHC_FULL counts, about 5 V).
_FULL_DEG = dict((a, RHC_FULL * RHC_DEG_PER_COUNT[a]) for a in RHC_AXES)
DETENT_FRAC = {"roll": 1.725 / _FULL_DEG["roll"], "pitch": 1.725 / _FULL_DEG["pitch"],
               "yaw": 0.975 / _FULL_DEG["yaw"]}
SOFTSTOP_FRAC = {"roll": 21.17 / _FULL_DEG["roll"], "pitch": 21.17 / _FULL_DEG["pitch"],
                 "yaw": 11.41 / _FULL_DEG["yaw"]}
# The space-sim convention (Elite Dangerous, Star Citizen): translation on the
# left hand -- W/S surge, A/D sway, R/F heave (R up = -Z, F down = +Z) -- and
# rotation on the right: arrows pitch and yaw, Q/E roll.  Space and C, the
# first layout's Z keys (2026-10-01), still work.
# The keys are CONFIGURABLE (owner, 2026-10-17): a "keys" object in the joystick
# profile file (--joysticks, ~/.config/nsts/joysticks.json, examples/joysticks.json)
# or in a file of its own (--keys FILE; examples/keys-*.json), each action a
# list of pygame key names -- "w", "up", "space", "[4]" for keypad 4, "page up".
# What is not named keeps this default.  The labels on screen follow.
DEFAULT_KEYS = {
    "thc": {"+X": ["w"], "-X": ["s"], "+Y": ["d"], "-Y": ["a"],
            "-Z": ["r", "space"], "+Z": ["f", "c"]},
    "rhc": {"pitch+": ["down"], "pitch-": ["up"], "yaw+": ["right"],
            "yaw-": ["left"], "roll+": ["e"], "roll-": ["q"]},
    # THE REST OF THE CREW'S CONTROLS, from THIS window so that the stick never loses keyboard focus (a person flying cannot click
    # another window to brake): forwarded to pedals.py (rudder, toe brakes) and sbtc.py (the speedbrake lever and its takeover),
    # which act on them.  Keys chosen clear of the THC's (w a s d r f c space) and the RHC's (arrows q e).
    "aux": {"rudder_left": [","], "rudder_right": ["."], "brake_left": ["z"], "brake_right": ["x"], "brake_both": ["b"],
            "sbtc_close": ["["], "sbtc_open": ["]"], "sbtc_takeover": ["\\"]},
}
THC_ORDER = ("+X", "-X", "+Y", "-Y", "-Z", "+Z")


def merge_keys(*layers):
    """DEFAULT_KEYS overlaid by each layer in turn (a layer may be partial)."""
    out = dict((g, dict((a, list(k)) for a, k in m.items())) for g, m in DEFAULT_KEYS.items())
    for layer in layers:
        for group, table in (layer or {}).items():
            if group.startswith("_"):
                continue
            if group not in out or not isinstance(table, dict):
                raise ValueError("keys: unknown group %r (use thc, rhc)" % group)
            for action, names in table.items():
                if action.startswith("_"):
                    continue
                if action not in out[group]:
                    raise ValueError("keys: unknown %s action %r (use %s)"
                                     % (group, action, ", ".join(sorted(out[group]))))
                if isinstance(names, str):
                    names = [names]
                if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
                    raise ValueError("keys: %s %s must be a key name or a list of them" % (group, action))
                out[group][action] = list(names)
    return out


def load_keys(keys_file, profile_file):
    """The layers: the profile file's "keys", then --keys FILE (which may be
    the bare object or hold it under "keys")."""
    from pathlib import Path
    layers = []
    paths = [Path(profile_file)] if profile_file else [
        Path.home() / ".config/nsts/joysticks.json", Path(__file__).parent / "examples/joysticks.json"]
    for p in paths:
        if p.is_file():
            try:
                layers.append(json.loads(p.read_text()).get("keys"))
            except (ValueError, AttributeError):
                pass
            break
    if keys_file:
        with open(keys_file) as f:
            d = json.load(f)
        layers.append(d.get("keys", d))
    return merge_keys(*layers)


def _upper(name):
    return name.upper()


# The window's title names the controllers it stands in for -- "THC FWD /
# RHC LH" -- so two instances (the CDR's and the aft station's) can be told
# apart, on screen and by windowLayout (role "hc_fwd_lh" etc.).
class ScriptInput:
    """CREW-SCRIPT DEFLECTIONS, on top of the stick or the window's controls.

    panelO6.py plays 'thc fwd +x 2' and 'rhc lh roll 0.5 3' by multicasting
    them on port base + 86 (crewscript.send_hc).  Each instance of this
    program takes only its own station's -- its THC (fwd, aft) and its RHC
    (lh, rh, aft) -- and acknowledges on base + 87, so a command no running
    window took can be reported by the script instead of doing nothing
    silently.  Applied HERE, by the program that already owns these contacts,
    rather than by panelO6 writing them itself: this program sends the RHC
    every 50 ms even at rest, and a second writer would be put back in detent
    within 50 ms.  A THC direction is ORed into whatever the stick or keys
    hold (both directions on one axis cancel, as for the keys); an RHC
    fraction is added to the stick's and clipped to full throw."""

    def __init__(self, rhc_name, thc_name, clock=None):
        import threading
        import crewscript
        from scriptclock import ScriptClock
        self.clock = clock or ScriptClock()
        self.rhc_name, self.thc_name = rhc_name, thc_name
        self.cs = crewscript
        self.lock = threading.Lock()
        self.thc = {}          # "+X" -> monotonic time it is released
        self.rhc = {}          # "roll" -> (fraction, monotonic time it ends)
        self.last_cmd = None   # monotonic time of the last command taken
        try:
            self.sock = crewscript.hc_receiver(D.PORT_BASE)
        except OSError as e:
            log("no crew-script listener (%s)" % e)
            return
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self):
        while True:
            try:
                data, _a = self.sock.recvfrom(4096)
            except OSError:
                return
            w = data.decode("utf-8", errors="replace").lower().split()
            now = self.clock.now()
            try:
                if len(w) == 4 and w[0] == "thc" and w[1] == self.thc_name:
                    with self.lock:
                        self.thc[w[2].upper()] = now + float(w[3])
                    log("thc %s taken at vehicle %.3f s for %s s" % (w[2].upper(), now, w[3]))
                elif len(w) == 5 and w[0] == "rhc" and w[1] == self.rhc_name \
                        and (w[2] in RHC_AXES or w[2] == "pedal"):
                    with self.lock:
                        self.rhc[w[2]] = (max(-1.0, min(1.0, float(w[3]))),
                                          now + float(w[4]))
                else:
                    continue
            except ValueError:
                continue
            self.last_cmd = time.monotonic()
            log("crew script: %s" % " ".join(w))
            self.cs.send_hc_ack("ok " + " ".join(w), D.PORT_BASE)

    def apply(self, bits, counts):
        """(bits, counts) with whatever a script is holding added in."""
        now = self.clock.now()
        with self.lock:
            for d_, t_ in self.thc.items():
                if t_ <= now:
                    log("thc %s released at vehicle %.3f s (deadline %.3f, %.3f s late)" % (d_, now, t_, now - t_))
            self.thc = dict((d, t) for d, t in self.thc.items() if t > now)
            self.rhc = dict((a, v) for a, v in self.rhc.items() if v[1] > now)
            held, defl = set(self.thc), dict((a, v[0]) for a, v in self.rhc.items())
        if held:
            want = held | set(d for d, b in THC_BITS.items() if bits & b)
            for axis in "XYZ":
                if "+" + axis in want and "-" + axis in want:
                    want -= {"+" + axis, "-" + axis}
            bits = 0
            for d in want:
                bits |= THC_BITS[d]
        if defl:
            counts = dict(counts)
            for a, f in defl.items():
                counts[a] = max(-RHC_FULL, min(RHC_FULL, counts.get(a, 0) + round(f * RHC_FULL)))
        return bits, counts


def window_title(thc, rhc):
    if not thc:
        return "RHC %s" % rhc.upper()
    return "THC %s / RHC %s" % (thc.upper(), rhc.upper())


# macOS ROUNDS A WINDOW'S BOTTOM CORNERS -- by about 11 points on macOS 27 --
# and cuts off what is drawn under them; the status line ran into them (Ron,
# via Mac-integrate, 2026-10-01).  This many points of the window's own colour
# below the drawing, as in panelO6.
BOTTOM_MARGIN = 12 if sys.platform == "darwin" else 0


def _clip(v, lo=-1.0, hi=1.0):
    return lo if v < lo else hi if v > hi else v


class VirtualControls:
    """State and drawing of the virtual RHC and THC; pygame passed in."""

    def __init__(self, pg, style, scale, rhc_name, thc_name, keys=None):
        self.pg = pg
        self.keys = keys or merge_keys()
        self.rhc_codes = dict((a, self._codes(pg, n)) for a, n in self.keys["rhc"].items())
        self.thc_codes = dict((a, self._codes(pg, n)) for a, n in self.keys["thc"].items())
        self.aux_codes = dict((a, self._codes(pg, n)) for a, n in self.keys["aux"].items())
        self.style = style
        self.scale = scale
        self.rhc_name, self.thc_name = rhc_name, thc_name
        # The PLT's station has no THC, and its window no THC panel: only as
        # wide as the RHC (Ron, 2026-10-01).
        self.BW, self.BH = (560 if thc_name else 300), 380   # design units
        size = (int(self.BW * scale), int(self.BH * scale) + BOTTOM_MARGIN)
        # RETINA.  A set_mode() window on macOS is drawn at one pixel a
        # point and doubled by the compositor: small, fuzzy text (Ron, via
        # Mac-integrate, 2026-10-01).  pygame-ce's Window API with
        # allow_high_dpi gives a surface of physical pixels -- 560x380 for a
        # 280x190-point window -- so there everything is drawn at
        # k = scale * hd, hd being pixels per point, and mouse positions and
        # drag deltas, which stay in points, are multiplied by hd.  Plain
        # pygame (Linux here) has no Window API and needs none.
        self.win = None
        if sys.platform == "darwin" and hasattr(pg, "Window"):
            self.win = pg.Window(window_title(thc_name, rhc_name), size,
                                 allow_high_dpi=True, resizable=True)
            self.screen = self.win.get_surface()
        else:
            self.screen = pg.display.set_mode(size, pg.RESIZABLE)
            pg.display.set_caption(window_title(thc_name, rhc_name))
        self.hd = self.k = None
        self._fonts = {}
        self._font_size = {}
        self._sync_surface()
        self.ptr = {"roll": 0.0, "pitch": 0.0, "yaw": 0.0}   # pointer/touch part
        self.drag = None                     # gimbal: "pr" or "yaw" while held
        self.buttons = set()                 # gimbal: mouse buttons held (1, 3)
        self.fingers = {}                    # split: finger id -> ("knob"|"ring", data)
        self.thc_down = {}                   # pointer ("mouse" or finger id) -> THC contact it holds closed
        # The REAL keyboard focus, not an assumption: a window that never had
        # it gets no WINDOWFOCUSLOST, so "focused until told otherwise" showed
        # no red border at start-up from a terminal that kept the keyboard
        # (Mac-integrate, 2026-10-01).  sync_focus() re-reads it every frame.
        self.focused = bool(pg.key.get_focused())
        self.scripted = False      # a crew script drove the controls lately

    def _sync_surface(self):
        """The drawing surface, re-read every frame, and the scale and
        offset that fit the design into it.

        THE DRAWING FOLLOWS THE WINDOW.  It was laid out once at --size, so
        a resized window snapped back to it, leaving gaps or cropping (Ron,
        via Mac-integrate, 2026-10-01).  Now k fits the design (BW x BH
        units) into whatever the window is, centred as panelO6 centres its
        panel, and hd -- pixels per point, 2 on Retina -- is re-read too, so
        a move between displays also re-scales.  The macOS bottom margin is
        kept clear below it."""
        if self.win is not None:
            self.screen = self.win.get_surface()
            hd = self.screen.get_width() / float(max(1, self.win.size[0]))
        else:
            self.screen = self.pg.display.get_surface()
            hd = 1.0
        self.hd = hd
        self.W, self.H = self.screen.get_size()
        self.margin = int(BOTTOM_MARGIN * hd)
        avail_h = max(1, self.H - self.margin)
        k = min(self.W / float(self.BW), avail_h / float(self.BH))
        self.ox = int((self.W - self.BW * k) / 2)
        self.oy = int((avail_h - self.BH * k) / 2)
        if k != self.k:
            self.k = k
            self._layout()

    def _font_px(self, px):
        px = max(5, int(round(px)))
        f = self._fonts.get(px)
        if f is None:
            f = self.pg.font.SysFont("dejavusansmono,liberationmono,menlo,consolas,lucidaconsole,couriernew", px)
            self._fonts[px] = f
            self._font_size[id(f)] = px
        return f

    # TEXT SCALES WITH THE WINDOW, as panelO6's does -- and at about 1.3x
    # what it was, there being room (Ron, via Mac-integrate, 2026-10-01).
    @property
    def font(self):
        return self._font_px(17 * self.k)

    @property
    def small(self):
        return self._font_px(14 * self.k)

    def _px(self, p):
        """A mouse position, in points, as design-drawing pixels."""
        return (p[0] * self.hd - self.ox, p[1] * self.hd - self.oy)

    def _dpx(self, d):
        """A mouse movement, in points, as pixels."""
        return (d[0] * self.hd, d[1] * self.hd)

    def _grab(self, on):
        if self.win is not None and hasattr(self.win, "grab_mouse"):
            self.win.grab_mouse = on
        else:
            self.pg.event.set_grab(on)

    def _layout(self):
        k = self.k
        self.cx, self.cy = int(150 * k), int(170 * k)
        self.R = int(110 * k)                # pitch/roll field radius = full throw
        self.ring_in, self.ring_out = int(118 * k), int(140 * k)

    # -- input --------------------------------------------------------------
    def handle(self, e):
        pg = self.pg
        if e.type in (pg.WINDOWFOCUSLOST,) or (e.type == pg.ACTIVEEVENT and
                                                getattr(e, "state", 0) & 2 and not e.gain):
            self.focused = False
            self._release_drag()
        elif e.type in (pg.WINDOWFOCUSGAINED,) or (e.type == pg.ACTIVEEVENT and
                                                   getattr(e, "state", 0) & 2 and e.gain):
            self.focused = True
        # Touch: per-finger, never the synthesised mouse.
        elif e.type == pg.FINGERDOWN:
            self._finger_down(e)
        elif e.type == pg.FINGERMOTION:
            self._finger_move(e)
        elif e.type == pg.FINGERUP:
            self.thc_down.pop(e.finger_id, None)
            f = self.fingers.pop(e.finger_id, None)
            if f:
                self._spring(f[0])
        # THE BUTTONS HELD, not the last one pressed.  With pitch/roll held on
        # the left button, a right-button yaw used to end the whole drag on
        # its release, leaving pitch/roll frozen off centre under a left
        # button still held (Ron, Windows, 2026-10-01).  Now each button's
        # release springs back only its own axes, and the drag carries on
        # with whatever is still held.
        elif e.type == pg.MOUSEBUTTONDOWN and not getattr(e, "touch", False):
            hit = self._thc_hit(*self._px(e.pos)) if e.button == 1 else None
            if hit:                             # a THC contact, held while the button is
                self.thc_down["mouse"] = hit
            elif self.style == "gimbal":
                if e.button in (1, 3):
                    self.buttons.add(e.button)
                    self._gimbal_drag()
            elif e.button == 1:
                self._finger_down(None, self._px(e.pos))  # split, by mouse
        elif e.type == pg.MOUSEBUTTONUP and not getattr(e, "touch", False):
            if e.button == 1 and self.thc_down.pop("mouse", None):
                pass                            # that contact is open again
            elif self.style == "gimbal":
                if e.button in self.buttons:
                    self.buttons.discard(e.button)
                    self._spring("knob" if e.button == 1 else "ring")
                    self._gimbal_drag()
            elif e.button == 1:
                f = self.fingers.pop("mouse", None)
                if f:
                    self._spring(f[0])
        elif e.type == pg.MOUSEMOTION and not getattr(e, "touch", False):
            if self.style == "gimbal" and self.drag:
                dx, dy = self._dpx(e.rel)
                full = VIRTUAL_DRAG_FULL * self.k
                if self.drag == "pr":
                    self.ptr["roll"] = _clip(self.ptr["roll"] + dx / full)
                    self.ptr["pitch"] = _clip(self.ptr["pitch"] + dy / full)
                else:
                    self.ptr["yaw"] = _clip(self.ptr["yaw"] + dx / full)
            elif self.style == "split" and "mouse" in self.fingers:
                self._finger_move(None, self._px(e.pos))

    def aux_held(self):
        """The aux actions (rudder, brakes, speedbrake lever) whose keys are down now, while this window has the keyboard."""
        if not getattr(self, "focused", True):
            return set()
        keys = self.pg.key.get_pressed()
        return set(a for a, codes in self.aux_codes.items() if any(keys[c] for c in codes))

    def sync_focus(self):
        """Keyboard focus as SDL has it now; losing it releases a drag."""
        now = bool(self.pg.key.get_focused())
        if self.focused and not now:
            self._release_drag()
        self.focused = now

    def _thc_rect(self, i):
        """THC contact number i's rectangle, in the design's coordinates --
        drawn there and clicked there."""
        k = self.k
        return self.pg.Rect(int(330 * k), int(40 * k) + i * int(34 * k), int(200 * k), int(28 * k))

    def _thc_hit(self, x, y):
        """The THC contact whose rectangle holds the point, or None (the PLT
        has no THC)."""
        if not self.thc_name:
            return None
        for i, d in enumerate(THC_ORDER):
            if self._thc_rect(i).collidepoint(x, y):
                return d
        return None

    def _gimbal_drag(self):
        """Gimbal: what the held buttons drag -- yaw while the right one is
        down, pitch/roll while only the left is -- grabbing the pointer
        while any is, letting it go when none is."""
        pg = self.pg
        was = self.drag
        self.drag = "yaw" if 3 in self.buttons else "pr" if 1 in self.buttons else None
        if self.drag and not was:
            self._grab(True)
            pg.mouse.set_visible(False)
        elif was and not self.drag:
            self._grab(False)
            pg.mouse.set_visible(True)
        if self.drag != was and hasattr(pg.mouse, "get_rel"):
            pg.mouse.get_rel()            # no jump from motion under the old one

    def _release_drag(self):
        """Focus lost: everything back to centre, nothing held."""
        self.thc_down.clear()
        if self.drag or self.buttons:
            self._spring("knob")
            self._spring("ring")
            self.buttons.clear()
            self.drag = None
            self._grab(False)
            self.pg.mouse.set_visible(True)

    def _spring(self, which):
        if which == "knob":
            self.ptr["roll"] = self.ptr["pitch"] = 0.0
        else:
            self.ptr["yaw"] = 0.0

    def _pos(self, e, pos):
        if pos is not None:
            return pos
        return (e.x * self.W - self.ox, e.y * self.H - self.oy)   # touch is normalised

    def _finger_down(self, e, pos=None):
        x, y = self._pos(e, pos)
        r = math.hypot(x - self.cx, y - self.cy)
        fid = "mouse" if e is None else e.finger_id
        hit = self._thc_hit(x, y)
        if hit:                                 # a THC contact, held while touched
            self.thc_down[fid] = hit
        elif r <= self.R:
            self.fingers[fid] = ("knob", None)
            self._finger_move(e, pos)
        elif self.ring_in - 6 <= r <= self.ring_out + 6:
            self.fingers[fid] = ("ring", math.atan2(y - self.cy, x - self.cx))

    def _finger_move(self, e, pos=None):
        fid = "mouse" if e is None else e.finger_id
        f = self.fingers.get(fid)
        if not f:
            return
        x, y = self._pos(e, pos)
        if f[0] == "knob":
            self.ptr["roll"] = _clip((x - self.cx) / self.R)
            self.ptr["pitch"] = _clip((y - self.cy) / self.R)
        else:
            a = math.atan2(y - self.cy, x - self.cx)
            d = math.degrees((a - f[1] + math.pi) % (2 * math.pi) - math.pi)
            self.ptr["yaw"] = _clip(d / VIRTUAL_RING_FULL_DEG)

    # -- what the controllers command ---------------------------------------
    @staticmethod
    def _codes(pg, names):
        out = []
        for n in names:
            try:
                out.append(pg.key.key_code(n))
            except ValueError:
                raise ValueError("keys: %r is not a pygame key name" % n)
        return out

    def _down(self, keys, codes):
        return sum(1 for c in codes if keys[c])

    def deflection(self):
        """Fractions of full throw per RHC axis, pointer/touch plus keys."""
        keys = self.pg.key.get_pressed() if self.focused else None
        out = dict(self.ptr)
        if keys is not None:
            K, kd = self.pg, VIRTUAL_KEY_DEFLECT
            c = self.rhc_codes
            for ax in RHC_AXES:
                out[ax] += kd * (bool(self._down(keys, c[ax + "+"]))
                                 - bool(self._down(keys, c[ax + "-"])))
        return dict((a, _clip(v)) for a, v in out.items())

    def thc_bits(self):
        if not self.thc_name:
            return 0
        want = set(self.thc_down.values())          # held by the mouse or a finger
        if self.focused:
            keys = self.pg.key.get_pressed()
            want |= set(d for d, codes in self.thc_codes.items() if self._down(keys, codes))
        for axis in "XYZ":
            if "+" + axis in want and "-" + axis in want:
                want -= {"+" + axis, "-" + axis}
        bits = 0
        for d in want:
            bits |= THC_BITS[d]
        return bits

    # -- drawing ------------------------------------------------------------
    def draw(self, defl, bits):
        self._sync_surface()
        pg, k = self.pg, self.k
        full = self.screen
        full.fill((40, 42, 44))
        # The design, centred: everything below draws in its coordinates.
        cw, ch = int(self.BW * k), int(self.BH * k)
        s = full.subsurface(pg.Rect(self.ox, self.oy, cw, ch).clip(full.get_rect()))
        ink, dim = (220, 220, 210), (120, 120, 112)
        # RHC field: softstop and detent circles, the stick's position.
        pg.draw.circle(s, (70, 72, 74), (self.cx, self.cy), self.R)
        for frac, col in ((SOFTSTOP_FRAC["roll"], (190, 140, 60)),
                          (DETENT_FRAC["roll"], (90, 170, 90))):
            pg.draw.circle(s, col, (self.cx, self.cy), max(2, int(self.R * frac)), 1)
        pg.draw.line(s, dim, (self.cx - self.R, self.cy), (self.cx + self.R, self.cy))
        pg.draw.line(s, dim, (self.cx, self.cy - self.R), (self.cx, self.cy + self.R))
        kx = self.cx + int(defl["roll"] * self.R)
        ky = self.cy + int(defl["pitch"] * self.R)
        pg.draw.circle(s, (230, 230, 220), (kx, ky), int(14 * k))
        # Yaw ring, with the deflection as an arc from the top.
        pg.draw.circle(s, (70, 72, 74), (self.cx, self.cy), self.ring_out,
                       self.ring_out - self.ring_in)
        ang = defl["yaw"] * VIRTUAL_RING_FULL_DEG
        if abs(ang) > 0.5:
            rect = pg.Rect(0, 0, 2 * self.ring_out, 2 * self.ring_out)
            rect.center = (self.cx, self.cy)
            a0 = math.radians(90 - max(0, ang))
            a1 = math.radians(90 - min(0, ang))
            pg.draw.arc(s, (230, 230, 220), rect, a0, a1, self.ring_out - self.ring_in)
        for frac in (DETENT_FRAC["yaw"], SOFTSTOP_FRAC["yaw"]):
            for sg in (-1, 1):
                a = math.radians(90 - sg * frac * VIRTUAL_RING_FULL_DEG)
                x0 = self.cx + self.ring_in * math.cos(a)
                y0 = self.cy - self.ring_in * math.sin(a)
                x1 = self.cx + self.ring_out * math.cos(a)
                y1 = self.cy - self.ring_out * math.sin(a)
                pg.draw.line(s, (190, 140, 60) if frac > 0.5 else (90, 170, 90),
                             (x0, y0), (x1, y1), 1)

        def text(t, x, y, f=None, col=ink, right=None):
            # The design's size, or smaller if it would run past `right`.
            f = f or self.small
            img = f.render(t, True, col)
            limit = (cw if right is None else right) - x - int(4 * k)
            px = self._font_size.get(id(f), 12)
            while img.get_width() > limit and px > 6:
                px -= 1
                img = self._font_px(px).render(t, True, col)
            s.blit(img, (x, y))
            return img.get_height()

        # THE RHC'S KEYS, ON THE DIAL where each acts (owner, 2026-10-17): pitch and
        # roll at the ends of the knob's cross on the softstop circle, yaw at the
        # softstop ticks on the ring.  Drawn from the configured keys.
        def label(t, x, y):
            img = self.small.render(t, True, ink)
            r = img.get_rect(center=(int(x), int(y)))
            pg.draw.rect(s, (40, 42, 44), r.inflate(int(6 * k), int(2 * k)), border_radius=3)
            s.blit(img, r)
        rk = self.keys["rhc"]
        def kn(a):
            n = (rk[a] or ["?"])[0]
            return {"up": "UP", "down": "DOWN", "left": "LEFT", "right": "RIGHT"}.get(n, n.upper())
        rs = self.R * SOFTSTOP_FRAC["roll"]
        label(kn("pitch-"), self.cx, self.cy - rs)
        label(kn("pitch+"), self.cx, self.cy + rs)
        label(kn("roll-"), self.cx - rs, self.cy)
        label(kn("roll+"), self.cx + rs, self.cy)
        ra = (self.ring_in + self.ring_out) / 2.0
        for sg, a in ((-1, "yaw-"), (1, "yaw+")):
            th = math.radians(90 - sg * SOFTSTOP_FRAC["yaw"] * VIRTUAL_RING_FULL_DEG)
            label(kn(a), self.cx + ra * math.cos(th), self.cy - ra * math.sin(th))

        # Unfocused, the warning takes the headings' band: anywhere lower it
        # ran over the dial and the THC column (Mac-integrate, 2026-10-01).
        if self.focused or self.scripted:
            text("RHC %s" % self.rhc_name.upper(), int(10 * k), int(6 * k), self.font)
        # UPPER CASE ONLY: lower case at these sizes was too small to read
        # (Ron, via Mac-integrate, 2026-10-01).
        hint = ("DRAG KNOB: PITCH/ROLL   DRAG RING: YAW" if self.style == "split" else
                "LEFT-DRAG: PITCH/ROLL   RIGHT-DRAG: YAW")
        bottom = ch
        rx = int(320 * k) if self.thc_name else None   # the THC panel's left
        text(hint, int(10 * k), bottom - int(43 * k), right=rx)
        degs = "  ".join("%s %+5.1f" % (a.upper(), defl[a] * _FULL_DEG[a]) for a in RHC_AXES)
        text(degs + " DEG", int(10 * k), bottom - int(24 * k), right=rx)
        # THC: six contacts, lit when closed, with their keys -- at the CDR's
        # and the aft station; the PLT has none.
        x0 = int(330 * k)
        if self.thc_name:
            if self.focused or self.scripted:
                text("THC %s" % self.thc_name.upper(), x0, int(6 * k), self.font)
        for i, d in enumerate(THC_ORDER if self.thc_name else ()):
            name = (self.keys["thc"][d] or ["?"])[0]
            on = bool(bits & THC_BITS[d])
            r = self._thc_rect(i)
            pg.draw.rect(s, (225, 190, 70) if on else (70, 72, 74), r, border_radius=4)
            col = (20, 20, 20) if on else ink
            text(d, r.x + int(10 * k), r.y + (r.h - self.font.get_height()) // 2, self.font, col)
            # the key, as large as the RHC's, flush right
            kimg = self.small.render(name.upper(), True, col)
            s.blit(kimg, (r.right - int(10 * k) - kimg.get_width(),
                          r.y + (r.h - kimg.get_height()) // 2))
        if not self.focused and not self.scripted:
            # Inside the area above the macOS bottom margin, so the rounded
            # corners do not cut the frame (Ron, via Mac-integrate).
            pg.draw.rect(full, (200, 40, 40),
                         pg.Rect(0, 0, self.W, self.H - self.margin), max(3, int(4 * k)))
            # The longest line that fits the design's width, in the band
            # above the dial where the headings are when focused.
            msg = None
            for f, t in ((self.font, "NO KEYBOARD FOCUS -- CLICK HERE; KEYS INACTIVE"),
                         (self.font, "NO KEYBOARD FOCUS -- CLICK HERE"),
                         (self.small, "NO KEYBOARD FOCUS -- CLICK HERE"),
                         (self.small, "NO FOCUS -- CLICK")):
                msg = f.render(t, True, (255, 90, 90))
                if msg.get_width() <= cw - int(16 * k):
                    break
            s.blit(msg, ((cw - msg.get_width()) // 2, int(6 * k)))
        if self.win is not None:
            self.win.flip()
        else:
            pg.display.flip()


def run_virtual(pg, args, pub, rp, status, script=None, physical=None):
    """The window loop: publish what the virtual controllers command."""
    style = args.style
    if style is None:
        try:
            from pygame._sdl2 import touch as _touch
            style = "split" if _touch.get_num_devices() > 0 else "gimbal"
        except Exception:
            style = "gimbal"
    # --size as panelO6 and stsKeyboard mean it, so simulatePASS can hand
    # every widget the same number (and halve it on macOS, where SDL, like
    # Tk, measures windows in points).  This window's layout is drawn at
    # --size 384, so that is scale 1.
    vc = VirtualControls(pg, style, args.size / 384.0, args.rhc, args.thc,
                         load_keys(args.keys, args.joysticks))
    log("virtual hand controllers, style %s, window '%s'"
        % (style, window_title(args.thc, args.rhc)))
    clock = pg.time.Clock()
    aux = AuxSender()
    # THE EVENT LOOP MUST NOT DIE.  pygame 2.6.1 (SDL 2.28.4) once raised
    # "KeyError: 0" out of event.get() -- seemingly converting a joystick
    # hot-plug event for a device it had no record of -- and the window went
    # with it: a docking autopilot's pulses then reached nothing, and the
    # Orbiter drifted from 133 ft to 1,800 ft while "pulsing" (post1,
    # 2026-10-10).  The virtual controls use no joystick, so its device
    # events are not even queued; any other failure of event.get() is
    # logged and the loop carries on.
    try:
        (pg.event.set_blocked if physical is None else pg.event.set_allowed)([pg.JOYDEVICEADDED, pg.JOYDEVICEREMOVED])
    except (AttributeError, pg.error):
        pass
    event_errors = 0
    while True:
        try:
            events = pg.event.get()
        except (SystemError, KeyError) as e:
            event_errors += 1
            if event_errors <= 5 or event_errors % 1000 == 0:
                log("pygame event.get() failed (%d so far): %r -- carrying on" % (event_errors, e))
            events = []
        if physical is not None:
            physical.events(events)
        for e in events:
            if e.type == pg.QUIT:
                return 0
            vc.handle(e)
        vc.sync_focus()
        # A SCRIPT AT THE CONTROLS: no "NO KEYBOARD FOCUS" warning while a
        # crew script has moved them in the last two minutes -- the window
        # visibly answering while it said "keys inactive" read as a fault
        # (owner, 2026-10-09).  The keyboard still needs focus.
        vc.scripted = (script is not None and script.last_cmd is not None
                       and time.monotonic() - script.last_cmd < 120.0)
        defl = vc.deflection()
        rp.counts = dict((a, round(defl[a] * RHC_FULL)) for a in RHC_AXES)
        pub.bits = vc.thc_bits()
        if physical is not None:
            from joystick_profiles import merge
            try:
                pub.bits, rp.counts = merge([(pub.bits, rp.counts), physical.read()])
            except (pg.error, ValueError) as error:
                log("physical joystick unavailable: %s" % error)
        if script is not None:
            pub.bits, rp.counts = script.apply(pub.bits, rp.counts)
            defl = dict((a, rp.counts[a] / float(RHC_FULL)) for a in RHC_AXES)
        pub.send()
        rp.send()
        aux.send(vc.aux_held())
        status.show(rp.counts, pub.bits)
        vc.draw(defl, pub.bits)
        clock.tick(50)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--rhc", choices=sorted(RHC_CHANNELS), default="lh",
                    help="the station, by its RHC: lh (CDR, with the forward THC; the "
                         "default), aft (with the aft THC), or rh (PLT, no THC)")
    ap.add_argument("--quiet", action="store_true",
                    help="no running display of what the joystick commands")
    ap.add_argument("--test-rhc", metavar="'AXIS FRACTION SECONDS'",
                    help="no joystick: deflect one RHC axis, e.g. 'roll 0.5 3'")
    ap.add_argument("--port-base", type=int, default=None)
    ap.add_argument("--joystick", type=int, default=0, help="SDL joystick index")
    ap.add_argument("--config", help="JSON mapping overriding the defaults")
    ap.add_argument("--input", choices=("auto", "both", "joystick", "virtual"), default="auto",
                    help="auto (default): the joystick if there is one at start-up, "
                         "else a window of virtual controllers")
    ap.add_argument("--style", choices=("split", "gimbal"), default=None,
                    help="virtual RHC: split (touch) or gimbal (mouse); default "
                         "split if a touchscreen is found, else gimbal")
    ap.add_argument("--size", type=int, default=FULL_SIZE, metavar="N",
                    help="virtual window size, in the other widgets' --size units: "
                         "%d is the design (full) size, simulatePASS's usual 384 "
                         "half of it (default %d)" % (FULL_SIZE, FULL_SIZE))
    ap.add_argument("--test", metavar="'DIR SECONDS'",
                    help="no joystick: hold one THC direction, e.g. '+X 2'")
    ap.add_argument("--thc-joystick", type=int, help="optional second stick index for THC axes")
    ap.add_argument("--joysticks", metavar="FILE", help="joystick role and axis profile JSON")
    ap.add_argument("--keys", metavar="FILE", help="keyboard layout JSON for the virtual RHC and THC "
                    "(see examples/keys-keypad.json); a \"keys\" object in the joystick profile also works")
    ap.add_argument("--list-joysticks", action="store_true", help="list identities, roles and profiles")
    ap.add_argument("--probe", action="store_true", help="print live raw stick values at 5 Hz")
    args = ap.parse_args(argv)
    args._joystick_explicit = any(a == "--joystick" or a.startswith("--joystick=") for a in (sys.argv[1:] if argv is None else argv))
    # THE STATION IS ITS RHC (Ron, 2026-10-01): the forward THC is the CDR's
    # alone, so lh brings the forward THC, aft the aft one, and rh -- the PLT
    # -- none.  There is no --thc.
    args.thc = {"lh": "fwd", "aft": "aft", "rh": None}[args.rhc]
    if args.test and not args.thc:
        ap.error("--test needs a THC, and the PLT (--rhc rh) has none")
    if args.port_base is not None:
        D.set_port_base(args.port_base)
    mapping = dict(DEFAULT_MAP)
    if args.config:
        with open(args.config) as f:
            mapping.update(json.load(f))
    pub = Publisher(args.thc)
    rp = RhcPublisher(args.rhc, pub.sock)
    if args.thc:
        log("THC %s on FF1-3 card %d channel %d, ports %d-%d"
            % (args.thc.upper(), pub.card, pub.ch, D.PORT_BASE + MDM_IO_OFFSET,
               D.PORT_BASE + MDM_IO_OFFSET + 2))
    else:
        log("no THC: the PLT's station has none")
    log("RHC %s on AID card %s" % (args.rhc.upper(),
        "/".join(sorted(set("%d ch %d" % (c, h) for ax in RHC_CHANNELS[args.rhc].values()
                                                 for _, c, h in ax)))))
    if args.test or args.test_rhc:
        if args.test_rhc:
            run_test_rhc(rp, args.test_rhc)
        if args.test:
            run_test(pub, args.test)
        return 0

    script = ScriptInput(args.rhc, args.thc)
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    # SDL otherwise takes SIGINT and SIGTERM for itself and turns them into a
    # quit event, so neither Ctrl-C nor simulatePASS's shutdown stopped this.
    os.environ.setdefault("SDL_NO_SIGNAL_HANDLERS", "1")
    # THE STICK IS THE CREW'S HAND, NOT THIS WINDOW'S.  Once a video driver is
    # up (the virtual controls' window), SDL drops joystick input while that
    # window lacks keyboard focus, so the physical stick only worked with the
    # virtual RHC window clicked on (owner, 2026-11-15).  This lets it through
    # whatever has focus; the keyboard and mouse controls still need theirs.
    os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")
    # No sound from here, ever: pygame.init() starts the mixer, which opens the
    # default audio device and streams silence at it for as long as this runs.
    # With a USB sound device that showed in pw-top as an ever-rising error
    # count against the C&W tones playing beside it (owner, 2026-10-15), in
    # EVERY simulation's hand-controller process, NSTS_NO_AUDIO or not.
    os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
    # macOS: SDL 2.32's GameController (MFi) backend takes the joystick and
    # then never reports it -- get_count() stays 0 (Mac-integrate, with an
    # Extreme 3D Pro, 2026-10-01).  Overridable; Linux and Windows untouched.
    if sys.platform == "darwin":
        os.environ.setdefault("SDL_JOYSTICK_MFI", "0")
    import pygame
    status = Status(args.rhc, args.thc, not args.quiet)
    # WHICH CONTROLS, decided once: the joystick subsystem alone answers
    # whether a stick is there, before any video driver is chosen -- the
    # joystick path stays windowless (the dummy driver), the virtual one
    # needs a real window.
    pygame.joystick.init()
    mode = args.input
    if mode in ("auto", "both"):
        mode = "both"
    if args.list_joysticks or args.probe:
        mode = "joystick"
    from joystick_sources import Sources
    physical = Sources(pygame, args, mapping, log) if mode != "virtual" else None
    if args.list_joysticks:
        print(json.dumps(physical.listing(), indent=2))
        return 0
    if mode in ("virtual", "both"):
        # X11 on Linux, so --layout (windowLayout, which works through X)
        # can find and place it -- under WSLg too.
        if sys.platform.startswith("linux") and os.environ.get("DISPLAY"):
            os.environ.setdefault("SDL_VIDEODRIVER", "x11")
        # macOS: SDL reports Ctrl-click as button 1, so the usual one-button
        # right-click would have been pitch/roll, not yaw (Mac-integrate).
        if sys.platform == "darwin":
            os.environ.setdefault("SDL_MAC_CTRL_CLICK_EMULATE_RIGHT_CLICK", "1")
        try:                                    # its Dock name, and no App Nap (macdock.py)
            import macdock
            macdock.set_app_name("Hand Controllers")
        except Exception:
            pass
        pygame.init()
        return run_virtual(pygame, args, pub, rp, status, script, physical)
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    try:                                    # its Dock name, and no App Nap (macdock.py)
        import macdock
        macdock.set_app_name("Hand Controllers")
    except Exception:
        pass
    pygame.init()

    while True:
        try:
            events = pygame.event.get()
        except (SystemError, KeyError) as error:
            log("pygame event.get failed: %r; polling sticks continues" % error)
            events = []
        if any(e.type == pygame.QUIT for e in events):
            return 0
        physical.events(events)
        try:
            bits, counts = physical.read()
        except (pygame.error, ValueError) as error:
            log("physical joystick unavailable: %s" % error)
            bits, counts = 0, dict((a, 0) for a in RHC_AXES)
        if not args.probe:
            pub.bits, rp.counts = script.apply(bits, counts)
            pub.send()
            rp.send()
            status.show(rp.counts, pub.bits)
        time.sleep(0.02)

if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        if sys.stdout.isatty():
            print()
        sys.exit(0)
