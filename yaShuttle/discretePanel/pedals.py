#!/usr/bin/env python3
"""THE RUDDER PEDALS AND TOE BRAKES: USB pedals (or a window) to PASS and the wheel brakes.

    pedals.py [--profile ~/.config/nsts/pedals.json] [--joystick N] [--station lh|rh] [--port-base N] [--scale S] [--no-window]

What the crew's feet do, and where it goes:

    rudder        the RPTA, an analog word on the AID card (LH card 1 channel 3 on FF1-3; RH card 14 channel 3 on FF2-4),
                  6400 counts a volt.  PASS (GPHSBT.hal) scales it by -4.5/6400 deg a count, deadbands it, and in ROLL/YAW CSS
                  on the ground it is the nose wheel's steering command (GCEAER.hal 726-730, GCDAER.hal 671-681); in the air
                  it is the rudder.  Pedal RIGHT is NEGATIVE counts (the scale is negative).
    toe brakes    the left and right wheel brakes, proportional: op 4 VALUE type 12 to FF1, two words 0..32767 (mdmdev.c,
                  vehdyn_set_brakes): about 8 ft/s^2 on each main at full pressure.  Nothing in PASS reads them; the brakes are
                  hydraulic.  Until one has been pressed the panel's BRAKES ON button works as before.

A USB pedal set comes from the profile pedal_enum.py wrote (axis, rest and full value per control).  Without a profile or a
pedal set the window works: A / D rudder left / right (spring back to centre on release), Z / X left / right toe brake, B both,
or drag the three sliders.  FROM THE HAND-CONTROLLER WINDOW (so the stick keeps keyboard focus): , and . rudder left / right (half deflection), z / x left /
right toe brake, b both -- handcontrollers.py forwards its 'aux' keys ('ctl held ...'), see its DEFAULT_KEYS; this window's own keys
need this window to have focus.
Crew scripts (panelO6): `rhc lh pedal FRACTION SECONDS` (as before; added to what the feet do) and
`brake left|right|both FRACTION SECONDS`.  Sends every 50 ms, so it is the only writer of these words; do not run it together
with another process that sends the pedal word except through the script verb.
"""
import argparse
import json
import os
import struct
import sys
import threading
import time

import discretes as D

MDM_IO_OFFSET = 100
TYPE_AID, TYPE_BRK = 6, 12
OP_VALUE = 4
FULL = 32000
SEND_S = 0.05
KEY_RUDDER = 0.5          # the rudder keys (the hand-controller window's , and .) deflect half: a key cannot be feathered
CTL_HOLD_S = 0.6         # a forwarded key whose state stops arriving this long is let go
CH = {"lh": dict(card=1, ch=3, units=(1, 2, 3)), "rh": dict(card=14, ch=3, units=(2, 3, 4))}


def log(msg):
    print("pedals: %s" % msg, flush=True)


def load_profile(path):
    try:
        with open(os.path.expanduser(path)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def norm(raw, rest, full, lo, hi):
    if full == rest:
        return 0.0
    return max(lo, min(hi, (raw - rest) / (full - rest)))


class Pedals:
    def __init__(self, station):
        self.w = CH[station]
        self.sock = D.sender()
        self.rudder = 0.0                # -1 left .. +1 right (the feet or the window)
        self.bl = self.br = 0.0          # toe brakes 0..1
        self.script = {"rudder": (0.0, 0.0), "bl": (0.0, 0.0), "br": (0.0, 0.0)}    # value, ends (monotonic)
        self.ctl, self.ctl_t = set(), 0.0       # keys held in the hand-controller window (handcontrollers.py 'ctl held ...')
        self.last = None
        self.last_t = 0.0

    def scripted(self, key, base):
        v, t = self.script[key]
        return v if time.monotonic() < t else base

    def effective(self, now=None):
        """What is actually sent, and so what the window should show: the feet or window (rudder, bl, br), the hand-controller window's forwarded keys, and a
        crew script's commands, combined.  The window drew only the first, so the piloting app's rudder and brakes were invisible (owner, 2026-12-02)."""
        now = time.monotonic() if now is None else now
        held = self.ctl if now - self.ctl_t < CTL_HOLD_S else set()
        kr = KEY_RUDDER * (("rudder_right" in held) - ("rudder_left" in held))
        kl, kb = ("brake_left" in held or "brake_both" in held), ("brake_right" in held or "brake_both" in held)
        rud = max(-1.0, min(1.0, self.rudder + kr + self.scripted("rudder", 0.0)))
        bl = max(0.0, min(1.0, max(self.bl, 1.0 if kl else 0.0, self.scripted("bl", 0.0))))
        br = max(0.0, min(1.0, max(self.br, 1.0 if kb else 0.0, self.scripted("br", 0.0))))
        return rud, bl, br

    def send(self):
        now = time.monotonic()
        rud, bl, br = self.effective(now)
        cur = (round(rud * FULL), round(bl * 32767), round(br * 32767))
        if cur == self.last and now - self.last_t < SEND_S * 5:
            return
        counts = -cur[0]                  # pedal right = negative counts
        for u in self.w["units"]:
            self.sock.sendto(struct.pack(">HHHHh", OP_VALUE, TYPE_AID, (self.w["card"] << 8) | self.w["ch"], 1, counts),
                             (D.GROUP, D.PORT_BASE + MDM_IO_OFFSET + u - 1))
        self.sock.sendto(struct.pack(">HHHHhh", OP_VALUE, TYPE_BRK, 0, 2, cur[1], cur[2]),
                         (D.GROUP, D.PORT_BASE + MDM_IO_OFFSET))
        if self.last is None or abs(cur[0] - self.last[0]) > 2000 or abs(cur[1] - self.last[1]) > 3000 or abs(cur[2] - self.last[2]) > 3000:
            log("rudder %+.2f  left brake %.2f  right brake %.2f" % (rud, bl, br))
        self.last, self.last_t = cur, now


def listen(p, station):
    """`rhc lh pedal F S` (as handcontrollers.py takes it) and `brake left|right|both F S`, from crew scripts."""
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
            try:
                if len(w) >= 2 and w[0] == "ctl" and w[1] == "held":
                    p.ctl, p.ctl_t = set(w[2:]), time.monotonic()
                    continue
                if len(w) == 5 and w[0] == "rhc" and w[1] == station and w[2] == "pedal":
                    # the verb's FRACTION is in AID counts' sense (handcontrollers.py sends +FRACTION as +counts); here + is pedal RIGHT = -counts
                    p.script["rudder"] = (-max(-1.0, min(1.0, float(w[3]))), time.monotonic() + float(w[4]))
                elif len(w) == 4 and w[0] == "brake" and w[1] in ("left", "right", "both"):
                    v, t = max(0.0, min(1.0, float(w[2]))), time.monotonic() + float(w[3])
                    if w[1] in ("left", "both"):
                        p.script["bl"] = (v, t)
                    if w[1] in ("right", "both"):
                        p.script["br"] = (v, t)
                else:
                    continue
            except ValueError:
                continue
            log("crew script: %s" % " ".join(w))
            if w[0] == "brake":      # the rudder verb is acknowledged by handcontrollers.py, which also takes it
                crewscript.send_hc_ack("ok " + " ".join(w), D.PORT_BASE)

    threading.Thread(target=run, daemon=True).start()


def read_usb(js, prof, p):
    c = prof["controls"]
    v = lambda name: js.get_axis(c[name]["axis"])
    if "rudder_right" in c:
        r = c["rudder_right"]
        p.rudder = norm(v("rudder_right"), r["rest"], r["full"], -1.0, 1.0)
        if abs(p.rudder) < 0.04:
            p.rudder = 0.0
    for name, attr in (("brake_left", "bl"), ("brake_right", "br")):
        if name in c:
            setattr(p, attr, norm(v(name), c[name]["rest"], c[name]["full"], 0.0, 1.0))
            if getattr(p, attr) < 0.04:
                setattr(p, attr, 0.0)


def window(p, scale, js, prof):
    import pygame as pg
    pg.init()
    W, H = int(440 * scale), int(360 * scale)
    screen = pg.display.set_mode((W, H))
    pg.display.set_caption("PEDALS")
    font = pg.font.SysFont("dejavusans", max(13, int(21 * scale)))
    clock = pg.time.Clock()
    keys = set()
    drag = None
    rects = {"rudder": pg.Rect(int(30 * scale), int(80 * scale), int(380 * scale), int(30 * scale)),
             "bl": pg.Rect(int(30 * scale), int(190 * scale), int(170 * scale), int(30 * scale)),
             "br": pg.Rect(int(240 * scale), int(190 * scale), int(170 * scale), int(30 * scale))}
    while True:
        for e in pg.event.get():
            if e.type == pg.QUIT:
                return
            if e.type == pg.KEYDOWN:
                keys.add(e.key)
            if e.type == pg.KEYUP:
                keys.discard(e.key)
            if e.type == pg.MOUSEBUTTONDOWN and e.button == 1:
                for k, r in rects.items():
                    if r.inflate(0, 30).collidepoint(e.pos):
                        drag = k
            if e.type == pg.MOUSEBUTTONUP and e.button == 1:
                drag = None
        if js is not None and prof:
            pg.event.pump()
            read_usb(js, prof, p)
        else:
            r = (1.0 if pg.K_d in keys else 0.0) - (1.0 if pg.K_a in keys else 0.0)
            p.rudder = r
            p.bl = 1.0 if (pg.K_z in keys or pg.K_b in keys) else p.bl if drag == "bl" else 0.0
            p.br = 1.0 if (pg.K_x in keys or pg.K_b in keys) else p.br if drag == "br" else 0.0
            if drag:
                x = pg.mouse.get_pos()[0]
                rc = rects[drag]
                f = max(0.0, min(1.0, (x - rc.left) / float(rc.width)))
                if drag == "rudder":
                    p.rudder = 2 * f - 1
                else:
                    setattr(p, drag, f)
        p.send()
        screen.fill((24, 26, 30))
        for k, rc in rects.items():
            pg.draw.rect(screen, (60, 64, 72), rc, border_radius=5)
        eff = dict(zip(("rudder", "bl", "br"), p.effective()))
        rc = rects["rudder"]
        pg.draw.rect(screen, (210, 150, 40), pg.Rect(rc.centerx + int(eff["rudder"] * rc.width / 2) - 7, rc.top - 5, 14, rc.height + 10))
        for k in ("bl", "br"):
            rc = rects[k]
            pg.draw.rect(screen, (200, 60, 50), pg.Rect(rc.left, rc.top, int(eff[k] * rc.width), rc.height))
        screen.blit(font.render("RUDDER   (A / D)", True, (190, 190, 190)), (rects["rudder"].left, rects["rudder"].top - int(32 * scale)))
        screen.blit(font.render("LEFT BRAKE (Z)", True, (190, 190, 190)), (rects["bl"].left, rects["bl"].top - int(32 * scale)))
        screen.blit(font.render("RIGHT BRAKE (X)", True, (190, 190, 190)), (rects["br"].left, rects["br"].top - int(32 * scale)))
        screen.blit(font.render("B = both brakes" + ("   [USB pedals]" if js is not None and prof else ""), True, (140, 140, 150)),
                    (int(30 * scale), int(270 * scale)))
        pg.display.flip()
        clock.tick(50)


def main():
    ap = argparse.ArgumentParser(description="Rudder pedals and toe brakes.")
    ap.add_argument("--profile", default="~/.config/nsts/pedals.json")
    ap.add_argument("--joystick", type=int)
    ap.add_argument("--station", choices=sorted(CH), default="lh")
    ap.add_argument("--port-base", type=int)
    ap.add_argument("--scale", type=float, default=0.8)
    ap.add_argument("--no-window", action="store_true")
    a = ap.parse_args()
    if a.port_base is not None:
        D.set_port_base(a.port_base)
    p = Pedals(a.station)
    listen(p, a.station)
    js, prof = None, load_profile(a.profile)
    if prof:
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy") if a.no_window else None
        import pygame as pg
        pg.init()
        pg.joystick.init()
        for i in range(pg.joystick.get_count()):
            j = pg.joystick.Joystick(i)
            if (a.joystick is None and prof.get("guid") == j.get_guid()) or a.joystick == i:
                js = j
                break
        log("profile %s: %s" % (a.profile, ("pedals on joystick %d (%s)" % (js.get_instance_id(), js.get_name())) if js is not None
                                else "device %s not found, using the window" % prof.get("device")))
    else:
        log("no pedal profile (%s): the window and keys, until pedal_enum.py has written one" % a.profile)
    log("%s rudder on AID card %d channel %d, toe brakes to FF1, ports %d+" % (a.station.upper(), CH[a.station]["card"], CH[a.station]["ch"],
                                                                              D.PORT_BASE + MDM_IO_OFFSET))
    if a.no_window:
        while True:
            if js is not None:
                import pygame as pg
                pg.event.pump()
                read_usb(js, prof, p)
            p.send()
            time.sleep(SEND_S)
    window(p, a.scale, js, prof)
    return 0


if __name__ == "__main__":
    sys.exit(main())
