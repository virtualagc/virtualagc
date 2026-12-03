#!/usr/bin/env python3
"""THE SPEEDBRAKE/THRUST CONTROLLER (SBTC) as a slider.

The Orbiter's SBTC is one lever, fore and aft, at each of the CDR's and PLT's stations.  In entry and landing it commands
the speedbrake, forward closed and aft open; PASS flies the speedbrake in AUTO until the crew press TAKEOVER, then follows
the lever until the F2 / F4 SPD BK/THROT AUTO/MAN pushbutton (panelO6, crew script `spdbk cdr|plt`) gives it back.  What
PASS reads from it, so what this sends:

    the lever     an analog word on the AID card: LH card 1 channel 4 (FF1, FF2, FF3), RH card 14 channel 4 (FF2, FF3, FF4),
                  a signed halfword at 6400 counts a volt (CGBIH1.hal 2965-2984).  PASS makes the speedbrake command
                  deflection = (counts * 12.146/6400 - 0.3644) * 1.64 degrees (GPHSBT.hal 66-71, GCEAER.hal 53, 470), limited
                  to 0..98.6, so the lever's whole travel, 0 to 100 % speedbrake, is 0 to 31,863 counts (4.98 V).
    TAKEOVER      a contact: LH forward DSCRT4 bit 14, DIL card 6 channel 0, mask 0x0004, on FF1-3 (the same word and cards as
                  the forward THC's contacts, bits 8-13; CGBIH1.hal 2576); RH DSCRT12 bit 14, card 15 channel 0, which is the
                  aft THC's card.  PASS notes a takeover when it is made (GPHSBT.hal 89-110) and goes to manual speedbrake on it
                  (GCCAER.hal 690-720).  UNVERIFIED for RH: which MDMs carry its copies (taken to be those of its analog word).
                  The LH side is the one the landing uses.

A USB THROTTLE LEVER (a game-controller throttle quadrant): `pedal_enum.py --kind throttle` writes ~/.config/nsts/throttle.json (the lever's two
ends and a TAKEOVER button); with that file, or --profile, the lever you move sets the speedbrake lever here and the button is TAKEOVER.
The device wins whenever it moves; the mouse and keys still work.  NOT TRIED ON A REAL DEVICE (2026-12-02): if the lever reads backwards or
its range is off, run pedal_enum.py --kind throttle again and move ONE lever through its whole travel.

Keys:  UP / DOWN or W / S   lever 5 % toward closed / open        HOME / END   closed / fully open
       T or SPACE (held)     TAKEOVER                              mouse        drag the lever, click TAKEOVER
FROM THE HAND-CONTROLLER WINDOW (so the stick keeps keyboard focus): [ / ] lever toward closed / open (0.4 of its travel a second), \\ TAKEOVER
(handcontrollers.py forwards its 'aux' keys; this window's own keys need this window to have focus).
Crew script (panelO6, `sbtc ...`):   sbtc lh set FRACTION       the lever to FRACTION (0 closed, 1 open) and leave it
                                     sbtc lh takeover SECONDS   TAKEOVER held that long
Like the hand controllers this sends every 50 ms, so it is the only writer of its channel.

    sbtc.py [--station lh|rh] [--port-base N] [--scale S] [--no-window]
"""
import argparse
import json
import os
import re
import socket
import struct
import sys
import threading
import time

import discretes as D

MDM_IO_OFFSET = 100
TYPE_DIL, TYPE_AID = 1, 6
OP_SET, OP_RESET, OP_VALUE = 1, 2, 4
DSB_MAX_DEG = 98.6          # GCEAER.hal 54
GDSBMAN = 1.64              # GCEAER.hal 53
SCALE_DEG_PER_V = 12.146    # GPHSBT.hal 67
BIAS_DEG = -0.3644          # GPHSBT.hal 66
COUNTS_PER_V = 6400.0
TO_MASK = 0x0004            # DSCRT4 / DSCRT12 bit 14: bit n is 1 << (16 - n)
SEND_S = 0.05
KEY_RATE = 0.4           # lever travel per second under the hand-controller window's [ and ] keys
CTL_HOLD_S = 0.6         # a forwarded key whose state stops arriving this long is let go
REPUBLISH_S = 0.25

STATIONS = {   # AID card, channel, MDM units, takeover card, channel, units
    "lh": dict(aid=(1, 4), aid_units=(1, 2, 3), to=(6, 0), to_units=(1, 2, 3)),
    "rh": dict(aid=(14, 4), aid_units=(2, 3, 4), to=(15, 0), to_units=(2, 3, 4)),
}


def counts_for(fraction):
    """The AID word that makes PASS command FRACTION of full speedbrake (0..1)."""
    f = max(0.0, min(1.0, fraction))
    return int(round((f * DSB_MAX_DEG / GDSBMAN - BIAS_DEG) / SCALE_DEG_PER_V * COUNTS_PER_V))


def fraction_for(counts):
    return ((counts / COUNTS_PER_V * SCALE_DEG_PER_V + BIAS_DEG) * GDSBMAN) / DSB_MAX_DEG


def log(msg):
    print("sbtc: %s" % msg, flush=True)


def lever_fraction(raw, closed, open_):
    """The lever's position, 0 (closed) to 1 (open), from an axis reading and the two ends the profile recorded; right whichever way the
    device reports it (closed may be the larger number)."""
    if open_ == closed:
        return 0.0
    return max(0.0, min(1.0, (raw - closed) / (open_ - closed)))


def load_throttle_profile(path):
    try:
        with open(os.path.expanduser(path)) as f:
            prof = json.load(f)
    except (OSError, ValueError):
        return None
    c = prof.get("controls", {})
    if not (c.get("lever_closed", {}).get("axis") is not None and c.get("lever_open", {}).get("axis") is not None
            and c["lever_closed"].get("value") is not None and c["lever_open"].get("value") is not None
            and c["lever_closed"]["axis"] == c["lever_open"]["axis"]):
        log("throttle profile %s does not name one axis with both ends: run pedal_enum.py --kind throttle" % path)
        return None
    return prof


class ThrottleDevice:
    """A throttle lever from a profile: poll() sets sb.lever when the lever has moved, and sb.to_dev from the TAKEOVER button."""
    MOVED = 0.01          # a change this big (of the travel) is the device moving, not noise

    def __init__(self, js, prof):
        self.js, self.prof = js, prof
        c = prof["controls"]
        self.axis = c["lever_closed"]["axis"]
        self.closed, self.open = c["lever_closed"]["value"], c["lever_open"]["value"]
        self.button = c.get("takeover", {}).get("button")
        self.last = None

    def poll(self, sb):
        import pygame as pg
        pg.event.pump()
        f = lever_fraction(self.js.get_axis(self.axis), self.closed, self.open)
        if self.last is None or abs(f - self.last) > self.MOVED:
            if self.last is not None:
                sb.lever = f
            self.last = f
        if self.button is not None:
            sb.to_dev = bool(self.js.get_button(self.button))


def speedbrake_from_log(path):
    """The Orbiter's actual speedbrake, 0..1, from the last vehdyn-entry line of the simulator's log (sb= is degrees, 98.6 open), or None.  PASS's command is in
    its memory and goes only to the actuators; the position that follows it is what the cockpit display shows too."""
    try:
        with open(os.path.expanduser(path), "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 120000))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    for line in reversed(tail.splitlines()):
        if line.startswith("vehdyn-entry:"):
            m = re.search(r"\bsb=(-?[0-9.]+)", line)
            if m:
                return max(0.0, min(1.0, float(m.group(1)) / DSB_MAX_DEG))
            return None
    return None


class Sbtc:
    def __init__(self, station):
        self.station = station
        self.w = STATIONS[station]
        self.sock = D.sender()
        self.lever = 0.0            # 0 closed .. 1 fully open
        self.to_hold = 0.0          # takeover held until this monotonic time (a script or a click)
        self.to_key = False         # takeover held by the key or the mouse button
        self.to_dev = False         # takeover held by the throttle device's button
        self.sent_to = None
        self.last_val = 0.0
        self.last_to = 0.0
        self.lock = threading.Lock()
        self.ctl, self.ctl_t = set(), 0.0      # keys held in the hand-controller window (handcontrollers.py 'ctl held ...')
        self.t_prev = time.monotonic()
        self.pass_sb = None           # PASS's speedbrake now, 0..1: the tick drawn beside the lever (match it before TAKEOVER)
        self.log_path, self.log_t = None, 0.0

    def held(self):
        return self.ctl if time.monotonic() - self.ctl_t < CTL_HOLD_S else set()

    def takeover(self):
        return self.to_key or self.to_dev or time.monotonic() < self.to_hold or "sbtc_takeover" in self.held()

    def send(self):
        now = time.monotonic()
        if self.log_path and now - self.log_t >= 0.5:
            self.log_t = now
            self.pass_sb = speedbrake_from_log(self.log_path)
        dt, self.t_prev = min(0.2, now - self.t_prev), now
        h = self.held()
        if "sbtc_open" in h and "sbtc_close" not in h:
            self.lever = min(1.0, self.lever + KEY_RATE * dt)
        elif "sbtc_close" in h and "sbtc_open" not in h:
            self.lever = max(0.0, self.lever - KEY_RATE * dt)
        if now - self.last_val >= SEND_S:
            card, ch = self.w["aid"]
            v = counts_for(self.lever)
            for u in self.w["aid_units"]:
                self.sock.sendto(struct.pack(">HHHHh", OP_VALUE, TYPE_AID, (card << 8) | ch, 1, v),
                                 (D.GROUP, D.PORT_BASE + MDM_IO_OFFSET + u - 1))
            self.last_val = now
        to = self.takeover()
        if to != self.sent_to or now - self.last_to >= REPUBLISH_S:
            card, ch = self.w["to"]
            for u in self.w["to_units"]:
                self.sock.sendto(struct.pack(">HHHHH", OP_SET if to else OP_RESET, TYPE_DIL, (card << 8) | ch, 1, TO_MASK),
                                 (D.GROUP, D.PORT_BASE + MDM_IO_OFFSET + u - 1))
            if to != self.sent_to:
                log("%s TAKEOVER %s, lever %.0f %%" % (self.station.upper(), "on" if to else "off", self.lever * 100))
            self.sent_to, self.last_to = to, now


def listen(sb):
    """Crew-script commands, `sbtc lh set 0.5` and `sbtc lh takeover 1`, on the hand controllers' script port."""
    import crewscript
    try:
        sock = crewscript.hc_receiver(D.PORT_BASE)
    except OSError as e:
        log("no crew-script listener (%s)" % e)
        return

    def run():
        while True:
            try:
                data, _a = sock.recvfrom(4096)
            except OSError:
                return
            w = data.decode("utf-8", errors="replace").lower().split()
            if len(w) >= 2 and w[0] == "ctl" and w[1] == "held":
                sb.ctl, sb.ctl_t = set(w[2:]), time.monotonic()
                continue
            if len(w) != 4 or w[0] != "sbtc" or w[1] != sb.station:
                continue
            try:
                if w[2] == "set":
                    sb.lever = max(0.0, min(1.0, float(w[3])))
                elif w[2] == "takeover":
                    sb.to_hold = time.monotonic() + float(w[3])
                else:
                    continue
            except ValueError:
                continue
            log("crew script: %s" % " ".join(w))
            crewscript.send_hc_ack("ok " + " ".join(w), D.PORT_BASE)

    threading.Thread(target=run, daemon=True).start()


def window(sb, scale, dev=None):
    import pygame as pg
    pg.init()
    W, H = int(240 * scale), int(470 * scale)
    screen = pg.display.set_mode((W, H))
    pg.display.set_caption("SBTC %s" % sb.station.upper())
    font = pg.font.SysFont("dejavusans", max(12, int(19 * scale)))
    big = pg.font.SysFont("dejavusans", max(14, int(26 * scale)), bold=True)
    track = pg.Rect(int(W * 0.30), int(88 * scale), int(26 * scale), int(290 * scale))
    btn = pg.Rect(int(W * 0.54), int(150 * scale), int(W * 0.43), int(70 * scale))
    clock = pg.time.Clock()
    dragging = False
    while True:
        for e in pg.event.get():
            if e.type == pg.QUIT:
                return
            if e.type == pg.MOUSEBUTTONDOWN and e.button == 1:
                if btn.collidepoint(e.pos):
                    sb.to_key = True
                elif track.inflate(int(60 * scale), 20).collidepoint(e.pos):
                    dragging = True
            if e.type == pg.MOUSEBUTTONUP and e.button == 1:
                dragging = False
                sb.to_key = False
            if e.type == pg.KEYDOWN:
                if e.key in (pg.K_UP, pg.K_w):
                    sb.lever = max(0.0, sb.lever - 0.05)
                elif e.key in (pg.K_DOWN, pg.K_s):
                    sb.lever = min(1.0, sb.lever + 0.05)
                elif e.key == pg.K_HOME:
                    sb.lever = 0.0
                elif e.key == pg.K_END:
                    sb.lever = 1.0
                elif e.key in (pg.K_t, pg.K_SPACE):
                    sb.to_key = True
            if e.type == pg.KEYUP and e.key in (pg.K_t, pg.K_SPACE):
                sb.to_key = False
        if dev is not None:
            dev.poll(sb)
        if dragging:
            y = pg.mouse.get_pos()[1]
            sb.lever = max(0.0, min(1.0, (y - track.top) / float(track.height)))
        sb.send()
        screen.fill((24, 26, 30))
        pg.draw.rect(screen, (60, 64, 72), track, border_radius=6)
        y = track.top + int(sb.lever * track.height)
        if sb.pass_sb is not None:                       # PASS's own speedbrake: the lever to this mark before TAKEOVER, or it jumps
            ty = track.top + int(sb.pass_sb * track.height)
            pg.draw.rect(screen, (90, 200, 120), pg.Rect(track.left - int(18 * scale), ty - 1, track.width + int(36 * scale), 3))
            lab = font.render("PASS", True, (90, 200, 120))           # left of the track, clear of the button and the % reading on the right
            screen.blit(lab, (track.left - int(22 * scale) - lab.get_width(), ty - lab.get_height() // 2))
        pg.draw.rect(screen, (210, 150, 40), pg.Rect(track.left - int(10 * scale), y - int(12 * scale),
                                                     track.width + int(20 * scale), int(24 * scale)), border_radius=5)
        for word, ly in (("CLOSED", track.top - int(34 * scale)), ("OPEN", track.bottom + int(12 * scale))):
            lab = font.render(word, True, (180, 180, 180))
            screen.blit(lab, (track.centerx - lab.get_width() // 2, ly))      # centred over / under the track
        pg.draw.rect(screen, (200, 60, 50) if sb.takeover() else (90, 40, 40), btn, border_radius=8)
        screen.blit(font.render("TAKEOVER", True, (250, 250, 250)), (btn.left + int(10 * scale), btn.centery - int(12 * scale)))
        screen.blit(big.render("%3.0f %%" % (sb.lever * 100), True, (240, 240, 240)), (btn.left, btn.bottom + int(24 * scale)))
        screen.blit(font.render("SBTC " + sb.station.upper(), True, (150, 150, 160)), (int(12 * scale), int(10 * scale)))
        pg.display.flip()
        clock.tick(50)


def main():
    ap = argparse.ArgumentParser(description="The speedbrake/thrust controller as a slider.")
    ap.add_argument("--station", choices=sorted(STATIONS), default="lh")
    ap.add_argument("--port-base", type=int)
    ap.add_argument("--scale", type=float, default=0.8)
    ap.add_argument("--no-window", action="store_true", help="script input only (headless)")
    ap.add_argument("--log", help="the simulator's log (logs/yaGPC2.log of the run): draws PASS's speedbrake as a green tick beside the lever")
    ap.add_argument("--profile", default="~/.config/nsts/throttle.json", help="a throttle lever's profile (pedal_enum.py --kind throttle)")
    ap.add_argument("--joystick", type=int, help="the joystick index of the throttle (default: the one whose GUID the profile names)")
    a = ap.parse_args()
    if a.port_base is not None:
        D.set_port_base(a.port_base)
    sb = Sbtc(a.station)
    sb.log_path = a.log
    listen(sb)
    log("%s lever on AID card %d channel %d (MDMs %s), takeover on card %d channel %d, ports %d+"
        % (a.station.upper(), sb.w["aid"][0], sb.w["aid"][1], ",".join(map(str, sb.w["aid_units"])),
           sb.w["to"][0], sb.w["to"][1], D.PORT_BASE + MDM_IO_OFFSET))
    dev = None
    prof = load_throttle_profile(a.profile)
    if prof:
        import pygame as pg
        pg.init()
        pg.joystick.init()
        for i in range(pg.joystick.get_count()):
            j = pg.joystick.Joystick(i)
            if (a.joystick is None and prof.get("guid") == j.get_guid()) or a.joystick == i:
                dev = ThrottleDevice(j, prof)
                break
        log("throttle profile %s: %s" % (a.profile, ("lever on %s axis %d" % (dev.js.get_name(), dev.axis)) if dev
                                         else "device %s not found, using the window" % prof.get("device")))
    if a.no_window:
        while True:
            if dev is not None:
                dev.poll(sb)
            sb.send()
            time.sleep(SEND_S)
    window(sb, a.scale, dev)
    return 0


if __name__ == "__main__":
    sys.exit(main())
