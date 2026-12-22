#!/usr/bin/env python3
"""THE DOCKING AUTOPILOT: STS-134's final approach from station-keeping 100 ft
out on the +V-bar to contact with PMA-2, flown by a program on the THC.

    python3 dock_autopilot.py --logs DIR --tape VOLUME --from DOCK30 [...]

takes every option fly_rndz134.py takes, and adds two phases after its HOLD
(so --from DOCK30 resumes from DIR/sts134r-hold):

    DOCK30   100 ft to 30 ft along PMA-2's axis, lined up laterally on the
             way: LOW Z at 0.15 ft/s to 75 ft, then NORM Z, DAP B with
             A10/B10, 0.10 ft/s to 30 ft.
    DOCK     the pause at 30 ft until the ring is on the axis and the drift
             has died (the crew's TARGET ALIGNMENT pause), then 0.07 ft/s to
             10 ft and 0.10 ft/s to contact; capture, and the hard mate.

THE SCHEDULE is the STS-134 VBAR APPROACH cue card (RNDZ p306, CC 9-8;
~/workspace/pass-run/rndz/docking-geometry-findings.md section 4):

    110 ft  -0.15 ft/s
     75 ft  -0.10 ft/s   no LO Z (NORM Z), A10/B10, DAP B; F1F, F2F deselected
     30 ft   0.0         5 deg corridor; angular flyout if required
     30 ft  -0.07 ft/s   "Initiating final approach"
     10 ft  -0.10 ft/s   check no LO Z
      3 ft  -0.10 ft/s   maintain the 3 in lateral alignment cylinder

NOT DONE HERE: the F1F/F2F deselection (SPEC 23), and the angular flyout
(CC 9-9) -- the misalignment is read off the centerline camera at 30 ft and
at contact and reported, but nothing is flown to correct it (every run so far
read under 1 degree at 30 ft).  A flyout was tried and left out (2026-10-18,
confirm-M; Codex's port: UNIV PTG TGT ID 1, BODY VECT 5, P/Y/OM from the
camera angles): it turned a 0.3 degree misalignment into 15 degrees (camera P
+15.1 Y +1.6 R +2.0 after 300 s).  TGT ID 1 points at the ISS's state vector,
which from 30 ft out is a different direction from PMA-2's axis; a flyout
that works needs a target at the port.  Not attempted.

THIS FILE IS FROZEN as a verification and demonstration tool (owner,
2026-10-18): it showed that the MMU tapes and yaGPC2 fly the STS-134 docking
at the flight's timing and propellant use.  It is not a product; users are
expected to dock by hand (the captures to start from: ~/sts134-runs/
approach-mine/sts134r-hold at 100 ft, sts134r-dock30 at 30 ft; the hand
controllers: handcontrollers.py with a joystick profile).  KNOWN LIMITS,
left as they are:
  - a pulse's size is the DAP's: A7's ~0.15 ft/s until A10/B10 are selected
    at 75 ft, so no hold before that is quieter than ~0.1 ft/s;
  - after a station-keeping gap Z overshoots (to -5 ft in approach-mine):
    vmax 0.2 ft/s against ~0.02 ft/s of braking authority;
  - dap_load (about a minute) and the 75 ft DAP switch still block the
    control loop, at nominal rates;
  - the measured radial acceleration with a closing rate is about 2x the
    Clohessy-Wiltshire 2*n*xdot (5.6e-4 against ~2.8e-4 ft/s^2): not
    explained;
  - the 30 ft pause (about 4 minutes with the settle test) is the
    checklist's TARGET ALIGNMENT pause, not a defect.

THERE WAS NO DOCKING AUTOPILOT.  Every Shuttle final approach was flown by
hand, the commander on the THC with the centerline camera's cross on the
target.  This is a robot crew member doing the same thing for a crew that
has not trained for it (Ron Burkey, 2026-10-09).  It flies with the manual
phase's one control law (rndz_manual.ManualPhase.fly), on the ODS ring as
the control point, from the instruments' noisy relative state; PASS's DAP
holds the docking attitude throughout.

CONTACT AND CAPTURE are vehdyn.c's (THE DOCKING): the ring meets PMA-2's
face, which stops it; inside the APDS's capture envelope the latches hold and
the Orbiter moves with the ISS, damped, retracted and hooked to hard mate by
itself; outside it there is no capture.  vehdyn reports both in TRU1 [30-31],
and this leg ends on them, the DAP to FREE after a capture.  The ISS needs its
port in the targets file ("port 15.655 0 5.562"; tools/tle_target.py --port).
With a yaGPC2 that does not send them, the leg ends at CONTACT_FT by the
truth, as before.
"""
import os
import re
import socket
import struct
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fly_rndz134 as R  # noqa: E402
import rndz_instruments as ins  # noqa: E402
import discretes as D    # noqa: E402  (fly_rndz134 put the panel directory on the path)

DOCK30_FT = 30.0
NORM_Z_FT = 75.0                 # CC 9-8: no LO Z, A10/B10, DAP B
FINAL_10_FT = 10.0
APPROACH_FPS = 0.15              # 110 -> 75 ft
CLOSE_FPS = 0.10                 # 75 -> 30 ft, and 10 ft to contact
FINAL_FPS = 0.07                 # 30 -> 10 ft
ALIGN_FT = 0.20                  # lateral alignment wanted before closing (~2.4 in)
CONTACT_FT = 0.5                 # where the leg ends while there is no capture model

# THE DOCKING DAP, A10 and B10: JSC-48072-134 p. 6-2, ISS RNDZ OPS DAP
# CONFIGURATIONS, the DOCKING column, by SPEC 20 item (A 10-28, B 30-48) --
# fly_rndz134.DAP_RNDZ's layout.  B10's TRANS PLS 0.01 is the fine pulse
# the last 75 ft are flown with.
DAP_DOCK = {
    "A": {10: 0.050, 11: 0.60, 12: 0.10, 13: 0.10, 14: 0.0, 15: "TAIL", 16: "TAIL", 17: 0.05,
          18: 0.10, 19: "TAIL", 20: 2, 21: 0.08, 22: 0.00,
          23: 0.050, 24: 0.50, 25: 0.020, 26: 0.050, 27: 0.0, 28: 0},
    "B": {30: 0.050, 31: 0.60, 32: 0.10, 33: 0.04, 34: 0.0, 35: "TAIL", 36: "TAIL", 37: 0.01,
          38: 0.10, 39: "TAIL", 40: 2, 41: 0.08, 42: 0.00,
          43: 0.050, 44: 0.50, 45: 0.020, 46: 0.020, 47: 0.0, 48: 0},
}

TRUTH_OFFSET = 98                # TRU1 (mdmdev.c truth_publish)


def tru_dock(self, timeout=3.0):
    """vehdyn's docking from TRU1 [30], [31]: (0 free / 1 captured / 2
    hard-mated, contacts so far), or None from a yaGPC2 that does not send
    them."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        D.share_port(s)
        s.bind(("", self.a.port_base + TRUTH_OFFSET))
        s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                     struct.pack("4s4s", socket.inet_aton(D.GROUP), socket.inet_aton(D.IFACE)))
        s.settimeout(0.5)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                d = s.recv(65536)
            except socket.timeout:
                continue
            if d[:4] != b"TRU1":
                continue
            n = (len(d) - 4) // 8
            if n < 32:
                return None
            v = struct.unpack(">%dd" % n, d[4:4 + 8 * n])
            return int(v[30]), int(v[31])
        return None
    finally:
        s.close()


# THE AFT FLIGHT STATION.  The approach was flown standing at the aft
# station, facing the payload bay: the commander on the AFT THC, the aft
# DAP pushbuttons on A6U, SENSE -Z (AFT FLT STATION CONFIG [4A], RNDZ p74;
# "√SENSE: -Z", RNDZ p90, p117), the overhead windows and the centerline
# camera on the A3 monitor (~/workspace/pass-run/rndz/apds-cctv-aft-findings.md).
# A6U's FLT CNTLR PWR is not modelled: the aft controllers are always live.
DAP_PANEL = "a6u"
# The aft THC in SENSE -Z: a PHYSICAL stick movement (relative to its panel)
# -> the body axis PASS commands, GPO Table 3.8-1 (its "Display Output" column
# is the aft THC's wiring, which handcontrollers.py applies; GP0THC.hal's
# THC_AFT_TRANS_TABLE then maps those contacts by SENSE): +X (in) -> -Z, -X
# -> +Z, +Y -> -Y, -Y -> +Y, +Z -> -X, -Z -> +X.  Body axis -> (stick axis,
# sign of the stick movement for a POSITIVE body command).  The first aft
# flight used this mapping against a handcontrollers that closed same-named
# contacts, and flew 64 ft off (aft1); the second fitted the miswiring
# instead (aft2, apds1).  With the wiring modelled, the physical mapping
# is right again (2026-10-09).
AFT_STICK = {"x": ("z", "-"), "y": ("y", "-"), "z": ("x", "-")}


def _thc_direct(self, cmds):
    """cmds: ['thc aft +x 0.30', ...] -- each sent to handcontrollers.py on its own, a second apart (vehicle time, as the script's
    '+1.0' was), and each acknowledged ('ok <command>' on base + 87).  No acknowledgement stops the run, as panel.log's
    'moved nothing' does for a played script."""
    import crewscript
    ack = crewscript.hc_ack_receiver(self.a.port_base)
    ack.settimeout(0.2)
    try:
        for c in cmds:
            time.sleep(1.0 / max(self.a.rate, 1.0))
            crewscript.send_hc(c, self.a.port_base)
            got = False
            end = time.monotonic() + 2.0
            while not got and time.monotonic() < end:
                try:
                    got = ack.recvfrom(4096)[0].decode("utf-8", "replace").strip() == "ok " + c
                except socket.timeout:
                    pass
                except OSError:
                    break
            if not got:
                self.say("DOCK30: '%s' was not acknowledged -- no hand-controller window is running; stopping rather than drifting" % c)
                raise SystemExit(2)
    finally:
        ack.close()


def thc_pulses_aft(self, dv_lvlh, axes, q, label, nmax=4):
    """rndz_manual's thc_pulses on the AFT THC in SENSE -Z: the same body-
    axis pulses, each deflected on the stick axis PASS maps to it
    (AFT_STICK).  The pulse sizes and counts stay per BODY axis, so the
    control law's learning is unchanged.  The response check in fly()
    stops a leg whose pulses come out the wrong way, so a mapping error
    cannot run away."""
    self._inst()
    ex, ey, ez = axes
    m = [dv_lvlh[0] * ex[i] + dv_lvlh[1] * ey[i] + dv_lvlh[2] * ez[i] for i in range(3)]
    Rm = ins.qmat(q)
    b = ins.to_body(Rm, m)
    lines, flown = [], [0.0, 0.0, 0.0]
    for k, ax in enumerate("xyz"):
        npl = min(int(round(abs(b[k]) / self.pulse_est[ax])), nmax)
        if npl == 0:
            continue
        sgn = "+" if b[k] > 0 else "-"
        self.pulses[sgn + ax] += npl
        flown[k] = (1 if b[k] > 0 else -1) * npl
        st_ax, pos = AFT_STICK[ax]
        neg = "+" if pos == "-" else "-"
        stick = (pos if b[k] > 0 else neg) + st_ax
        lines += ["+1.0   thc aft %s 0.30" % stick] * npl
    if lines and getattr(self, "_setup_busy", False):
        # THE SETUP IS BEING KEYED (dock30): the panel plays one script at a time and a script played meanwhile stops the one
        # running (panelO6 _stop_script), so a pulse script would cut the keying short.  The pulses go straight to the hand-controller
        # window instead (base + 86, its acknowledgement on base + 87) -- the aft THC is a separate set of contacts from the keyboards.
        _thc_direct(self, [l.split(None, 1)[1] for l in lines])
        return flown
    if lines:
        name = "man-%s-%d" % (label, int(time.time() * 10) % 100000)
        self.play("\n".join(lines) + "\n", name)
        since = self.played_at
        self.script_done(name, 120)
        try:
            os.remove(os.path.join(self.a.logs, name + ".script"))
        except OSError:
            pass
        # PULSES THAT REACHED NOTHING STOP THE RUN.  With the hand-controller
        # window gone the panel logs "moved nothing" for every pulse while
        # the autopilot, believing it was flying, watched the Orbiter drift
        # from 133 ft to 1,800 ft (post1, 2026-10-10).
        try:
            with open(os.path.join(self.a.logs, "logs", "panel.log"), errors="replace") as fh:
                fh.seek(since)
                if "moved nothing -- no hand-controller window" in fh.read():
                    self.say("%s: the THC pulses moved nothing -- the hand-controller window is not "
                             "running (see logs/handcontrollers.log); stopping rather than drifting" % label)
                    raise SystemExit(2)
        except OSError:
            pass
    return flown


def aft_station(self):
    """AFT FLT STATION CONFIG [4A] for the approach (RNDZ p74): A6U SENSE -Z
    and ADI ATT LVLH -- a capture from OPS 2 carries ATT at INRTL."""
    if getattr(self, "aft_up", False):
        return
    self.play("+1     sense -z\n+1     adi a att lvlh\n", "dock-sense")
    self.script_done("dock-sense", 60)
    self.aft_up = True
    self.say("crew: aft flight station -- A6U SENSE -Z, ADI ATT LVLH, aft THC, A6U DAP")


def dap_modes(self, side, low_z):
    """DAP <side>/AUTO/VERN, TRANS PULSE in X, Y and Z -- buttons that
    select -- and LOW Z as asked, pressed only while its lamp disagrees: it
    TOGGLES (GCQORB.hal 1348-1360), and dock3, pressing it blind, flew its
    DOCK leg in NORM Z.  The lamps are rndz_manual's (dap_lamps.py)."""
    from dap_lamps import set_low_z
    self.play("".join("+%d     dap %s %s\n" % (1 if i == 0 else 2, DAP_PANEL, b)
                      for i, b in enumerate((side.lower(), "auto", "vern", "x_pulse", "y_pulse", "z_pulse"))),
              "dock-dap")
    self.script_done("dock-dap", 120)
    n = {"k": 0}

    def press():
        n["k"] += 1
        name = "dock-lowz-%d" % n["k"]
        self.play("+1     dap %s low_z\n" % DAP_PANEL, name)
        self.script_done(name, 60)

    lamps = self.lamps()
    ok, presses = set_low_z(lamps, press, low_z)
    b_ok = lamps.until("B", side.upper() == "B", timeout=8.0)
    self.say("DAP: %s (lamp %s), LOW Z %s (%d press%s)%s"
             % (side, "B" if lamps.dap_b() else "A", "ON" if lamps.low_z_lit() else "off (NORM Z)",
                presses, "" if presses == 1 else "es",
                "" if ok and b_ok else " -- THE LAMPS DID NOT FOLLOW"))


def _mismatch(vals, side, table):
    bad = {}
    for i, want in table[side].items():
        got = vals.get(i)
        if isinstance(want, str) or got is None or isinstance(got, str):
            if got != want:
                bad[i] = (got, want)
        elif abs(got - want) > 0.0006:
            bad[i] = (got, want)
    return bad


def _spec20_page(self, kb, name):
    """fly_rndz134's spec20_page on the keyboard and CRT given (kb): SPEC 20 keyed only when DAP CONFIG is not already on that CRT, and
    the page read twice a few seconds apart, so one still being drawn is not taken for the values."""
    scr = KB_SCREEN[kb]
    if "DAP CONFIG" not in (self.ears.screen(scr) or ""):
        self.play("+1     keys %s SPEC 2 0 PRO\nwait crt %s title /020/ timeout 120\n" % (kb, scr[3:]), name)
        self.script_done(name, 180)
    last = None
    for _ in range(10):
        self.wait_sim(4)
        page = self.ears.screen(scr)
        if "DAP CONFIG" in page and page == last:
            break
        last = page
    return page


def dap_load(self, label, n, table):
    """"Config DAP A,B to An,Bn" on SPEC 20, the page checked against the
    table, and any difference keyed into the stored configuration (DAP EDIT
    ITEM 3/4 + n, the edit column's 50 + row, LOAD ITEM 5) -- fly_rndz134's
    dap_config, for any n.  An option item (TAIL/ALL) cycles when keyed, so
    it is keyed once a round and read again."""
    kb = _kb(self)
    nn = "%02d" % n
    nk = " ".join(str(n))
    select = "+3     keys %s ITEM 1 + %s EXEC\n+3     keys %s ITEM 2 + %s EXEC\n" % (kb, nk, kb, nk)
    page = _spec20_page(self, kb, "dock-spec20-%s" % label)
    sel, vals = R.parse_spec20(page)
    self.dump_screen("SPEC 20 DAP CONFIG (%s), as found" % label)
    for rnd in range(4):
        if sel != {"A": nn, "B": nn}:
            name = "dock-select-%s-%d" % (label, rnd)
            self.play("+1" + select[2:], name)
            self.script_done(name, 120)
            self.wait_sim(6)
            sel, vals = R.parse_spec20(_spec20_page(self, kb, name + "-page"))
            continue
        edits = ""
        for side, edit in (("A", 3), ("B", 4)):
            bad = _mismatch(vals, side, table)
            if not bad:
                continue
            base = 10 if side == "A" else 30
            self.say("DAP %s%d differs from p. 6-2: %s -- keyed (DAP EDIT, LOAD)"
                     % (side, n, "; ".join("%s (item %d) %s, 6-2 %s" % (R.DAP_ROWS[i - base], i, g, w)
                                           for i, (g, w) in sorted(bad.items()))))
            edits += "+3     keys %s ITEM %d + %s EXEC\n" % (kb, edit, nk)
            for i, (got, want) in sorted(bad.items()):
                row = i - base
                if isinstance(want, str):
                    edits += "+3     keys %s ITEM %s EXEC\n" % (kb, " ".join(str(50 + row)))
                else:
                    edits += "+3     keys %s ITEM %s %s EXEC\n" % (kb, " ".join(str(50 + row)),
                                                               R.keys_short(want, R.DAP_FMT[row]))
            edits += "+3     keys %s ITEM 5 EXEC\n" % kb
        if not edits:
            break
        name = "dock-edit-%s-%d" % (label, rnd)
        self.play("+1" + (edits + select)[2:], name)
        self.script_done(name, 300)
        self.wait_sim(6)
        sel, vals = R.parse_spec20(_spec20_page(self, kb, name + "-page"))
    self.dump_screen("SPEC 20 DAP CONFIG (%s), A%d/B%d" % (label, n, n))
    bad = {s: _mismatch(vals, s, table) for s in ("A", "B")}
    self.say("DAP CONFIG (%s): SPEC 20 shows DAP A%s B%s, %s"
             % (label, sel.get("A"), sel.get("B"),
                "every item as p. 6-2" if not (bad["A"] or bad["B"]) else "STILL DIFFERENT: %s" % bad))
    self.play("+1     keys %s RESUME\n" % kb, "dock-resume-%s" % label)
    self.script_done("dock-resume-%s" % label, 60)


# A7L's LIGHTS, as the docking mechanism lights them: the vehicle status
# words on FF1's hardware-side bus, op 4 type 10, card 0 channels 2-3
# (vehdyn.h vehdyn_apds_lights has the bits).
A7L_LIGHT = {"POWER ON": (0, 0x8000), "APDS PROTECT CIRCUIT OFF": (0, 0x4000),
             "RING ALIGNED": (0, 0x2000), "RING INITIAL POSITION": (0, 0x1000),
             "FIXERS OFF": (0, 0x0800), "HOOKS 1 OPEN": (0, 0x0400), "HOOKS 2 OPEN": (0, 0x0200),
             "LATCHES CLOSED": (0, 0x0100), "INITIAL CONTACT": (0, 0x0040), "CAPTURE": (0, 0x0020),
             "RING FORWARD POSITION": (0, 0x0010), "READY TO HOOK": (0, 0x0008),
             "INTERF SEALED": (0, 0x0004), "HOOKS 1 CLOSED": (0, 0x0002), "HOOKS 2 CLOSED": (0, 0x0001),
             "LATCHES OPEN": (1, 0x8000), "RING FINAL POSITION": (1, 0x4000)}


def a7l_lights(self, timeout=6.0):
    """The A7L lights lit now, by name (None if no word came)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        D.share_port(s)
        s.bind(("", self.a.port_base + 100))
        s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                     struct.pack("4s4s", socket.inet_aton(D.GROUP), socket.inet_aton(D.IFACE)))
        s.settimeout(0.5)
        w = {}
        end = time.monotonic() + timeout
        while time.monotonic() < end and len(w) < 2:
            try:
                d = s.recv(65536)
            except socket.timeout:
                continue
            if len(d) < 10:
                continue
            op, typ, addr, cnt = struct.unpack(">HHHH", d[:8])
            if op != 4 or typ != 10:
                continue
            n = min(cnt, (len(d) - 8) // 2)
            for i, v in enumerate(struct.unpack(">%dH" % n, d[8:8 + 2 * n])):
                ch = (addr & 0xff) + i
                if ch in (2, 3):
                    w[ch - 2] = v
        if len(w) < 2:
            return None
        return {name for name, (k, m) in A7L_LIGHT.items() if w[k] & m}
    finally:
        s.close()


def a7l(self, *buttons, tag="a7l"):
    """The MS at A7L: each pushbutton pressed in turn (two fingers, two
    seconds -- the controls' hold_ms), a few seconds apart."""
    lines = "".join("+%d     press a7l_%s\n" % (1 if i == 0 else 4, b) for i, b in enumerate(buttons))
    self.play(lines, "dock-" + tag)
    self.script_done("dock-" + tag, 120)


def a7l_wait(self, light, want=True, limit=600.0, label=""):
    """Until an A7L light is lit (or out); True if it was in time (vehicle s)."""
    t0 = self.truth()["t"]
    while self.truth()["t"] - t0 < limit:
        lit = a7l_lights(self)
        if lit is not None and (light in lit) == want:
            return True
        time.sleep(2.0)
    self.say("A7L: %s never %s (%s)" % (light, "lit" if want else "went out", label))
    return False


def apds_sequence(self):
    """The DOCKING SEQUENCE after CAPTURE (CC 9-11/9-12, RNDZ p309-310), the
    MS at A7L: the dampers left to settle the stack, POWER ON (dampers off),
    the ring checked aligned, RING IN to READY TO HOOK and the hooks closing
    by themselves to HOOKS 1/2 CLOSED -- the hard mate -- then the load
    relief, the capture latches opened, the ring to its final position, and
    the APDS powered down.  The waits for MCC's GO are not modelled."""
    def lights():
        lit = a7l_lights(self)
        return ", ".join(sorted(lit)) if lit else "(none)"
    self.say("A7L after CAPTURE: %s" % lights())
    # "PETAL POS BASE steady 60 s": the dampers working on the misalignment
    self.wait_sim(R.APDS_WAITS[0])
    a7l(self, "power_on", tag="a7l-dampers-off")
    if not a7l_wait(self, "RING ALIGNED", limit=60, label="dampers off"):
        return False
    self.say("A7L: dampers off, RING ALIGNED -- %s" % lights())
    # the ring check (CC 9-11): FIXER OFF, RING IN, 5 s, POWER ON; APDS CIRC
    # PROT OFF, RING OUT, 5 s, POWER OFF; POWER ON
    self.wait_sim(R.APDS_WAITS[1])
    a7l(self, "fixer_off", "ring_in", tag="a7l-fixers")
    self.wait_sim(5)
    a7l(self, "power_on", "circ_prot_off", "ring_out", tag="a7l-ringout")
    self.wait_sim(5)
    a7l(self, "power_off", "power_on", tag="a7l-repower")
    self.say("A7L: ring check done -- %s" % lights())
    # the retraction: RING ALIGNED and 30 s steady, then RING IN
    if not a7l_wait(self, "RING ALIGNED", limit=120, label="before RING IN"):
        return False
    self.wait_sim(R.APDS_WAITS[2])
    a7l(self, "ring_in", tag="a7l-retract")
    t0 = self.truth()["t"]
    if not a7l_wait(self, "READY TO HOOK", limit=300, label="RING IN"):
        return False
    self.say("A7L: READY TO HOOK %.0f s after RING IN (card 3:15); the hooks closing" %
             (self.truth()["t"] - t0))
    if not a7l_wait(self, "INTERF SEALED", limit=200, label="hooks"):
        return False
    self.say("A7L: INTERF SEALED")
    if not a7l_wait(self, "HOOKS 2 CLOSED", limit=200, label="hooks"):
        return False
    self.say("A7L: HOOKS 1, 2 CLOSED -- HARD MATE -- %s" % lights())
    # load relief, the latches, the final position, power down
    a7l(self, "circ_prot_off", "ring_out", tag="a7l-relief")
    self.wait_sim(10)
    a7l(self, "power_on", "circ_prot_off", "open_latches", tag="a7l-latches")
    a7l_wait(self, "LATCHES OPEN", limit=60, label="OPEN LATCHES")
    a7l(self, "ring_in", tag="a7l-final")
    a7l_wait(self, "RING FINAL POSITION", limit=60, label="RING IN to final")
    self.say("A7L: LATCHES OPEN, RING FINAL POSITION -- %s" % lights())
    self.wait_sim(20)
    a7l(self, "power_off", tag="a7l-power-off")
    self.say("A7L: POWER OFF -- %s" % lights())
    return True


def camera(self):
    """The centerline camera's misalignment (deg): pitch, yaw, roll."""
    tru, tgt = self.feeds()
    rd = self._inst().read(tru, tgt) if tru else {}
    if "cl_pitch_deg" not in rd:
        return None
    return rd["cl_pitch_deg"], rd["cl_yaw_deg"], rd["cl_roll_deg"]


LEAD_FT = 2.0                    # the schedule never runs further ahead of the Orbiter
JUMP_FT = 20.0                   # a reading this far from the goal is not believed


class RangeSchedule:
    """A goal moving in along PMA-2's axis at the card's rate FOR ITS RANGE
    -- segments [(down_to_ft, fps), ...] -- never more than LEAD_FT ahead of
    where the instruments put the ring.  A goal on a clock ran ahead while
    dock5 flew out a 36 ft offset and then had it sprint at 0.36 ft/s to
    catch up; the crew flies the rate the card gives at the range it reads.
    holding = True keeps it where it is (a pause), and then it does not
    follow the Orbiter out either."""

    def __init__(self, ap, x0, segments):
        self.ap, self.x, self.segments = ap, x0, segments
        self.last, self.holding = None, False

    def rate(self):
        for down_to, fps in self.segments:
            if self.x > down_to + 1e-9:
                return fps
        return 0.0

    def __call__(self, t):
        dt = 0.0 if self.last is None else max(0.0, t - self.last)
        self.last = t
        fps = 0.0 if self.holding else self.rate()
        floor = self.segments[-1][0]
        self.x = max(floor, self.x - fps * dt)
        st = None if self.holding else self.ap.rel("ods")
        if st is not None and abs(st["r"][0] - self.x) < JUMP_FT:
            self.x = max(self.x, st["r"][0] - LEAD_FT)
        fps = 0.0 if self.holding else self.rate()
        return [self.x, 0.0, 0.0], [-fps, 0.0, 0.0]


def settled_at(t_run, n_needed=6, lat_ft=0.5, x_ft=1.0, rate=0.04):
    st = {"n": 0}

    def done(t, s, err):
        ok = (t >= t_run and abs(err[0]) < x_ft and abs(s["r"][1]) < lat_ft
              and abs(s["r"][2]) < lat_ft and max(abs(x) for x in s["v"]) < rate)
        st["n"] = st["n"] + 1 if ok else 0
        return st["n"] >= n_needed
    return done


def station_keep(self, label, secs, settle=False):
    """Fly the ring to rest on the axis where it is, for secs of simulated
    time (settle: and until it IS at rest, up to secs + 5 min).

    THE CONTROL LOOP MUST NOT GO QUIET.  The setup keyed before DOCK30
    (aft displays, Ku, SPEC 20, the DAP modes) takes minutes, and the
    Orbiter was not at rest: coming through 100 ft at 0.12 ft/s, it closed
    to 74 ft and drifted 5 ft off the axis, with a lateral rate growing
    past 0.1 ft/s, before the first pulse was flown (approach-mine, the
    10:06-10:09 wall-clock setup), because nobody was flying it.  On the
    V-bar a closing rate is itself a radial acceleration (Clohessy-
    Wiltshire, 2 n xdot), so coasting while closing is not a hold.  Stopped
    it is, and the setup then runs between short stationkeeping passes.
    'At rest' is the DAP's own resolution: A7's pulse is ~0.15 ft/s, so a
    hold cannot be quieter than ~0.1 ft/s until A10/B10 are selected."""
    st = self.rel("ods")
    goal = RangeSchedule(self, st["r"][0], [(DOCK30_FT, 0.0)])
    goal.holding = True
    if settle:
        done = settled_at(secs, n_needed=3, lat_ft=2.0, x_ft=8.0, rate=0.12)
    else:
        def done(t, s, err):
            return t >= secs
    self.fly(label, goal, done, point="ods", tau=40.0, vmax=0.20, dead=0.02,
             every=5.0, limit=secs + (300.0 if settle else 30.0), nmax=6)


def orbit_pfd_on_crt2(self):
    """The aft station's displays (with --crts 4), else the ORBIT PFD on CRT 2.

    THE AFT STATION HAD TWO: AFD 1 and CRT 4 on panel R12, both fed by IDP 4,
    with keyboard 3 wired to IDP 4 alone (SCOM p261, p277, p310).  What AFD 1
    showed during docking is not documented (apds-cctv-aft-findings.md); the
    checklist names DPS pages for "CRT", so the inference is the ORBIT PFD on
    AFD 1 and PASS on CRT 4.  So: CRT 3 released and CRT 4 given to GPC 1
    from keyboard 1 ("all GPC/CRT key entries ... should be made to a
    PASS-commanded CRT", DPS Workbook USA005350 Rev B), then IDP 4
    powered; the ORBIT PFD on AFD 1
    (MEDS menu: edgekey 1 UP, 2 FLT INST, 3 ORBIT PFD); and SPEC 33 REL NAV,
    the radar's range and rate, keyed on keyboard 3.

    With --crts 2 (no aft displays) the PFD goes on CRT 2, beside the DPS
    display the driver keys on CRT 1 (fly_sts134.PFD_ON_CRT2)."""
    if self.a.crts < 2 or getattr(self, "pfd_up", False):
        return
    if self.a.crts >= 4:
        # THREE IDPS A GPC AT MOST ('>3 DEU', gpc-causes #99): GPC 1 took
        # IDPs 1-3 on going to RUN, so IDP 3 (CRT 3, powered off in this run)
        # is released before IDP 4 is assigned.  IDP 4 must already be LOADED:
        # PASS in OPS 2 never loads one (#294), so the restore gives the
        # capture a loaded IDP 4 (fly_rndz134.seed_idp4) and its power switch
        # is already on; "idppower 4 on" is for a run where it is not.
        kb = _kb(self)           # the keying crewman's keyboard assigns the displays; the aft keyboard (KB3) is for the aft crew's page
        self.play(("+1     idppower 4 on\n"
                  "+5     keys %s GPC/CRT 0 3 EXEC\n"
                  "+3     keys %s GPC/CRT 1 4 EXEC\n"
                  "+15    edgekey afd1 1\n"         # UP: the main menu
                  "+2     edgekey afd1 2\n"         # FLT INST
                  "+2     edgekey afd1 3\n"         # ORBIT PFD
                  "+5     keys KB3 SPEC 3 3 PRO\n") % (kb, kb),  # REL NAV on CRT 4
                  "dock-aft-displays")
        self.script_done("dock-aft-displays", 120)
        self.pfd_up = True
        self.say("crew: ORBIT PFD on AFD 1, SPEC 33 REL NAV on CRT 4")
        return
    self.play("+1     idppower 2 on\n"
              "+10    edgekey crt2 1\n"
              "+2     edgekey crt2 2\n"
              "+2     edgekey crt2 3\n",
              "dock-pfd-crt2")
    self.script_done("dock-pfd-crt2", 120)
    self.pfd_up = True
    self.say("crew: ORBIT PFD on CRT 2")


def dock30(self):
    """A10/B10 loaded and selected while stationkeeping (A10's PRI TRAN PLS
    is the 0.05 ft/s pulse this leg wants); then one continuous approach:
    LOW Z at 0.15 ft/s to 75 ft, where DAP B and NORM Z are pressed on the
    move, and 0.10 ft/s on to 30 ft.

    THE CONFIGURATION IS LOADED FIRST, not at 75 ft: keying the tape's
    generic A10/B10 to p. 6-2 through DAP EDIT took five minutes, and dock4,
    doing it at 75 ft, drifted back out to 102 ft meanwhile.  The card's
    "A10/B10" at 75 ft is a selection the crew had prepared."""
    self.man_start()
    aft_station(self)
    self._inst()
    # THE SETUP IS KEYED BY THE PLT AT THE CDR'S FORWARD STATION WHILE THE RING KEEPS CLOSING, as the card has it (the crew arrives at 75 ft with A10/B10
    # loaded; one flies, the other keys).  The keying is a thread of its own, on keyboard 1 and CRT 1 (_kb) -- the panel plays one
    # script at a time, so the pulses go to the hand-controller window directly (_thc_direct) and never stop a keying script.
    # Before this the ring was stopped for the whole of it (about 3 min) because the one thread could not fly while it keyed.
    setup_done = threading.Event()
    failure = []

    def setup():
        try:
            for step in (lambda: orbit_pfd_on_crt2(self), lambda: ku_for_comm(self), reset_lamps,
                         lambda: dap_load(self, "dock", 10, DAP_DOCK),
                         lambda: dap_modes(self, "A", low_z=True)):
                with R.fly_sts134.PANEL_LOCK:
                    step()
            for ax in "xyz":
                self.pulse_est[ax] = DAP_DOCK["A"][17]
        except BaseException as e:        # SystemExit too: the main thread raises it
            failure.append(e)
        finally:
            self._setup_busy = False
            setup_done.set()

    def reset_lamps():
        # Lamps latched from before the capture -- rndz-hold-v2's IMU caution and B/U C&W, whose dilemma the RM-threshold seeding had
        # already cleared -- reset as the crew would: MSG RESET twice (a pending class-5 ILLEGAL ENTRY absorbs the first,
        # DMTERR.hal 766-788) and MASTER ALARM
        kb = _kb(self)
        self.play("+1     keys %s MSG_RESET\n+3     keys %s MSG_RESET\n+3     press master_alarm\n" % (kb, kb), "dock-msg-reset")
        self.script_done("dock-msg-reset", 60)

    st = self.rel("ods")
    d0 = st["r"][0]
    self.say("DOCK30: ODS ring %.1f ft from PMA-2's face, %.2f %.2f ft off the axis; setup keyed while closing; %s"
             % (d0, st["r"][1], st["r"][2], self.readings()))
    goal = RangeSchedule(self, d0, [(NORM_Z_FT, APPROACH_FPS), (DOCK30_FT, CLOSE_FPS)])
    goal.holding = False
    self._setup_busy = True
    self._setup_thread = threading.Thread(target=setup, name="dock30-setup", daemon=True)
    self._setup_thread.start()

    switched = {"b": False}
    settled = settled_at(0.0)

    def done(t, s, err):
        if failure:
            raise failure[0]
        # the schedule waits at 75 ft for the setup (A10/B10 loaded) if the keying has not finished by then
        goal.holding = (goal.x <= NORM_Z_FT + 0.5 and not setup_done.is_set())
        # CC 9-8 at 75 ft: no LO Z, A10/B10, DAP B -- pressed on the move
        if not switched["b"] and setup_done.is_set() and s["r"][0] <= NORM_Z_FT:
            switched["b"] = True
            dap_modes(self, "B", low_z=False)
            for ax in "xyz":
                self.pulse_est[ax] = 0.02     # B10's 0.01, as it comes out: learned from here
            self.say("DOCK30: 75 ft -- DAP B, NORM Z; %s" % self.readings())
            deselect_fwd_jets(self)
        return switched["b"] and goal.x <= DOCK30_FT + 1e-6 and settled(t, s, err)

    # tau 40 s, every 5 s: dock2 (tau 60, every 8, two pulses) let a sub-foot
    # lateral error stand and was slow to brake in LOW Z
    stats = self.fly("DOCK30", goal, done, point="ods", tau=40.0, vmax=0.20, dead=0.02,
                     every=5.0, limit=(d0 - DOCK30_FT) / CLOSE_FPS + 1800.0, nmax=6)
    self.man_record("DOCK30", start_ft=d0, report=self.leg_report("DOCK30", stats),
                    pulses=dict(self.pulses))


def dock(self):
    """The 30 ft pause until aligned, then 0.07 ft/s to 10 ft and 0.10 ft/s
    to contact; then vehdyn's verdict -- CAPTURE (and the DAP to FREE, the
    stack in free drift until hard mate) or none."""
    self.man_start()
    aft_station(self)
    ku_for_comm(self)
    deselect_fwd_jets(self)
    dap_modes(self, "B", low_z=False)
    # B10's 0.01 ft/s pulse, as it comes out (0.02-0.04 in dock4): unless
    # this process has learned it already (DOCK30), from there.  A fresh
    # process's 0.2 -- A7's -- rounded every correction under 0.1 ft/s to
    # no pulse at all, and with none fired nothing was learned (dock6)
    self._inst()
    for ax in "xyz":
        if self.pulse_est[ax] > 0.06:
            self.pulse_est[ax] = 0.02
    phase = {"closing": False, "aligned": 0, "t10": None, "result": None}
    hist = []
    # THE CARD'S 30 FT PAUSE (VBAR APPROACH, CC 9-8: 30 +-5 ft, RDOT 0.0 from 1:38:00 to 1:43:00 MC2 ET, "Report to MCC and ISS:
    # Initiating final approach" at 30 ft): a mission file's card "hold30_s" is how long the crew stays at 30 ft, from this leg's start,
    # before the final approach -- the STS-81/134 run started it as soon as the ring was aligned (1.5 min)
    hold30_s = float((R.rndz_manual.CARD or {}).get("hold30_s", 0.0))
    t_enter = self.rel("ods")["t"]
    d0 = tru_dock(self)
    contacts0 = d0[1] if d0 else None
    if d0 is None:
        self.say("DOCK: this yaGPC2 sends no docking state (TRU1 [30-31]); the leg ends at "
                 "%.1f ft of the face" % CONTACT_FT)

    # "on through the face": it is the contact that stops the ring
    goal = RangeSchedule(self, DOCK30_FT, [(FINAL_10_FT, R.DOCK_FINAL_FPS or FINAL_FPS), (-1.0, CLOSE_FPS)])
    goal.holding = True

    def contact_report(truth, what):
        # the camera as last read before the ring met the face: at the face
        # PMA-2 is no longer in its picture
        r, v = truth["r"], truth["v"]
        cam = phase.get("cam")
        self.say("DOCK: %s -- ring %.2f ft from the face, %.2f %.2f ft off the axis "
                 "(%.1f %.1f in), closing %.3f ft/s, lateral rates %.3f %.3f ft/s; camera P %s Y %s R %s deg"
                 % ((what, r[0], r[1], r[2], 12 * r[1], 12 * r[2], -v[0], v[1], v[2])
                    + (tuple("%+.1f" % a for a in cam) if cam else ("?",) * 3)))

    def done(t, s, err):
        if not phase["closing"]:
            # judged on the last six readings' MEAN, as a crew reads a
            # jittering display: at 30 ft the instruments' noise is ~0.13 ft
            # a reading, and six in a row inside 0.2 ft held dock4 at 30 ft
            # for minutes while it sat 0.1 ft off the axis
            hist.append((s["r"][1], s["r"][2], s["v"][1], s["v"][2]))
            del hist[:-6]
            m = [sum(h[i] for h in hist) / len(hist) for i in range(4)]
            ok = (len(hist) == 6 and abs(m[0]) < ALIGN_FT and abs(m[1]) < ALIGN_FT
                  and max(abs(m[2]), abs(m[3])) < 0.01)
            phase["aligned"] = 6 if ok else 0
            if phase["aligned"] >= 6 and s["t"] - t_enter >= hold30_s:
                phase["closing"] = True
                goal.holding = False
                cam = camera(self)
                self.say("DOCK: aligned at 30 ft (%.2f, %.2f ft off the axis; camera P %s Y %s R %s deg); "
                         "initiating final approach at %.2f ft/s"
                         % ((s["r"][1], s["r"][2]) + (tuple("%+.1f" % a for a in cam) if cam else ("?",) * 3)
                            + (R.DOCK_FINAL_FPS or FINAL_FPS,)))
            return False
        truth = self.rel("ods", noisy=False)
        phase["cam"] = camera(self) or phase.get("cam")
        if phase["t10"] is None and truth["r"][0] <= FINAL_10_FT:
            phase["t10"] = t
            self.say("DOCK: 10 ft, %.2f %.2f ft off the axis, closing %.3f ft/s; 0.10 ft/s to contact"
                     % (truth["r"][1], truth["r"][2], -truth["v"][0]))
        if contacts0 is None:
            if truth["r"][0] <= CONTACT_FT:
                contact_report(truth, "CONTACT (by the truth; no capture model)")
                phase["result"] = "contact"
                return True
            return False
        if truth["r"][0] > 2.0:
            return False
        dk = tru_dock(self)
        if dk is None or dk[1] == contacts0:
            return False
        if dk[0] >= 1:
            contact_report(truth, "CAPTURE")
            phase["result"] = "capture"
        else:
            contact_report(truth, "CONTACT, NO CAPTURE (outside the envelope: vehdyn's log has why)")
            phase["result"] = "no capture"
        return True

    stats = self.fly("DOCK", goal, done, point="ods", tau=15.0, vmax=0.12, dead=0.02,
                     every=3.0, limit=3600.0, nmax=5)
    rep = self.leg_report("DOCK", stats)
    self.man_record("DOCK", report=rep, pulses=dict(self.pulses), result=phase["result"])
    if phase["result"] == "capture":
        # "Capture confirmed": the Orbiter's DAP to free drift (CC 9-8
        # CAPTURE block; the ISS goes free too); the APDS damps, retracts
        # and hooks by itself in vehdyn
        self.play("+1     dap %s free\n" % DAP_PANEL, "dock-free")
        self.script_done("dock-free", 60)
        self.say("DOCK: DAP FREE; the MS to A7L")
        if apds_sequence(self):
            dk = tru_dock(self)
            self.say("DOCK: %s -- %s" % ("HARD MATE" if dk and dk[0] == 2 else "NOT MATED: %s" % (dk,),
                                          self.readings()))
            if dk and dk[0] == 2:
                post_docking(self)
        else:
            self.say("DOCK: the APDS sequence stopped -- see the A7L lines above")
    self.manual_summary()


def _kb(self):
    """The keyboard the setup is keyed on: 1 (CRT 1), the CDR's station at the forward flight deck.  The CDR and the MS are at the aft
    station for the approach, flying the THC and working the docking mechanism's panel; the PLT moves over to the CDR's forward seat and
    keys everything on the one keyboard and CRT (the owner, 2026-12-22; the STS-117 checklists label the cue-card steps by panel, not by
    person).  So one crewman, one keyboard, one CRT, as every earlier leg of the rendezvous has it."""
    return "KB1"


KB_SCREEN = {"KB1": "crt1", "KB2": "crt2", "KB3": "crt4"}


def _crt4_page(self, keys, spec, name):
    """Key a page from the aft keyboard (_kb) and return its text once its
    CRT shows it ("/0NN/" in its title); '' if it never does."""
    kb = _kb(self)
    self.play("+1     keys %s %s\n" % (kb, keys), name)
    self.script_done(name, 60)
    tag = "/%03d/" % spec
    for _ in range(20):
        page = self.ears.screen(KB_SCREEN[kb])
        if tag in page.splitlines()[0] if page else False:
            return page
        self.wait_sim(1)
    return ""


def _starred(page, item):
    """True if ITEM `item` shows its star (a digit before it is another item)."""
    return bool(re.search(r"(?<![\d.])%d\*" % item, page))


def _exit_rpop(self):
    """'Exit RPOP - [Shift]/[F10]': the program closes on the PGSC."""
    gone = 0
    if not os.path.isdir("/proc"):         # macOS, Windows: psutil, if it is there
        try:
            import psutil
        except ImportError:
            return 0
        for p in psutil.process_iter(["pid", "cmdline"]):
            argv = p.info["cmdline"] or []
            if any(a.endswith("rpop.py") for a in argv) and str(self.base) in argv:
                try:
                    p.terminate()
                    gone += 1
                except psutil.Error:
                    pass
        return gone
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            argv = open("/proc/%s/cmdline" % d, "rb").read().split(b"\0")
        except OSError:
            continue
        if any(a.endswith(b"rpop.py") for a in argv) and str(self.base).encode() in argv:
            try:
                os.kill(int(d), 15)
                gone += 1
            except OSError:
                pass
    return gone


def ku_for_comm(self):
    """CONFIGURE KU FOR COMM (KU OPS CC 9-5 step 4), which VBAR APPROACH (CC
    9-8) calls for at 110 ft -- so at the start of this leg, from the 100 ft
    hold: GNC 33 REL NAV INH RNG, RDOT, Angles - ITEM 18, 21, 24 (*); KU ANT
    ENA - ITEM 2 (no *); A1U KU PWR - STBY, MODE - COMM, sel - GPC, CNTL -
    CMD.  Without it the radar "tracked" the station from tens of feet and
    CRT 4's RR column swung wildly (owner, 2026-10-10).  KU ANT ENA toggles,
    so it is keyed only while shown on."""
    if getattr(self, "ku_comm_done", False):
        return
    self.ku_comm_done = True
    page = _crt4_page(self, "SPEC 3 3 PRO", 33, "dock-spec33")
    kb = _kb(self)
    keys = ("+1     keys %s ITEM 1 8 EXEC\n"
            "+2     keys %s ITEM 2 1 EXEC\n"
            "+2     keys %s ITEM 2 4 EXEC\n" % (kb, kb, kb))
    if re.search(r"KU ANT\s+ENA\s+2\*", page):
        keys += "+2     keys %s ITEM 2 EXEC\n" % kb
    self.play(keys, "dock-ku-comm-1")
    self.script_done("dock-ku-comm-1", 60)
    self.ku_switches("dock-ku-comm-2", power="STBY", mode="COMM", steering="GPC", control="CMD")
    self.say("crew: CONFIGURE KU FOR COMM (CC 9-5 step 4, at 110 ft per CC 9-8): RR INH, "
             "KU ANT ENA off, KU STBY/COMM/GPC/CMD")


def deselect_fwd_jets(self):
    """VBAR APPROACH (CC 9-8) at 75 ft, maintained through contact: GNC 23
    RCS, RCS FWD - ITEM 1 EXEC (*); JET DES F2F - ITEM 35 EXEC (*), F1F -
    ITEM 31 EXEC (*) -- the two forward-firing jets that would plume the
    station.  JET DES toggles, so each is keyed only while not deselected."""
    if getattr(self, "fwd_jets_done", False):
        return
    self.fwd_jets_done = True
    page = _crt4_page(self, "SPEC 2 3 PRO", 23, "dock-spec23")
    if not page:
        self.say("crew: GNC 23 never appeared -- F1F/F2F NOT deselected")
        return
    kb = _kb(self)
    keys = "" if _starred(page, 1) else "+2     keys %s ITEM 1 EXEC\n" % kb
    for item in (35, 31):
        if not _starred(page, item):
            keys += "+2     keys %s ITEM %s EXEC\n" % (kb, " ".join(str(item)))
    if keys:
        self.play("+1" + keys[2:], "dock-fwd-jets")
        self.script_done("dock-fwd-jets", 60)
    self.say("crew: GNC 23 RCS FWD, JET DES F2F and F1F (CC 9-8 at 75 ft)")


def post_docking(self):
    """Once hard-mated: TERMINATE RNDZ OPS [22A] (RNDZ/134/FIN A p. 4-22) in
    its order, on CRT 4 from keyboard 3 (CRT 1 from keyboard 1 without the
    aft displays).  The Ku is already configured for comm (ku_for_comm, at
    110 ft per CC 9-8); it is checked again first.

    Then [22A].  1. ORBITER CONFIG FOR MATED ATTITUDE CONTROL: GNC 23 RCS
    (RCS F - ITEM 1; JET DES F1L, F3L, F2R, F4R, F1U, F3U, F2U - ITEMs 9-21
    odd); GNC 20 DAP CONFIG (A,B to A12,B12; X JET ROT ENA - ITEM 7; A9 and
    B9's PRI RATE DB to 0.2, each LOADed); DAP LO Z; and, with the verniers,
    DAP LVLH.  2. ORBITER CONFIG FOR MATED OPS: DOCKING MECHANISM POWERDOWN
    (APDS, p. 8-6: A7L APDS POWER ADS/BDS/CDS, CONTROL PANEL POWER A/B/C,
    HEATERS/DCU POWER, all OFF); exit RPOP; GNC 22 (-Z STAR TRK - ITEM 4;
    -Y, -Z THOLD - ITEMs 13, 14 + 0); GNC 55 DES RCVR - ITEM 27 (no *); GNC
    33 RNDZ NAV ENA - ITEM 1 (no *).

    NOT DONE, NOT MODELLED: O14-O16's primary RJD logic and drivers, RJDA 1A
    L2/R2 manifold drivers and DDU breakers; A6U FLT CNTLR PWR; SM 167
    DOCKING STATUS (no SM computer here); 8-6's A6L PSU PWR MN A/B; A6L's
    truss and vestibule lights; the HHL stow; the -Z COAS.  The conditional
    ISS handover (3.111) is not asked for.

    Items that toggle (JET DES, X JET ROT ENA, DES RCVR, KU ANT ENA, RNDZ
    NAV ENA) are keyed only while the page shows them other than the
    checklist wants; a page that never appears skips its items, said."""
    kb = _kb(self)

    def play(text, name):                # the aft keyboard, or CRT 1's without it
        self.play(text.replace("keys KB3 ", "keys %s " % kb), name)
    ku_for_comm(self)                    # done at 110 ft; again, harmlessly
    # --- [22A] 1. ORBITER CONFIG FOR MATED ATTITUDE CONTROL -------------------
    page = _crt4_page(self, "SPEC 2 3 PRO", 23, "pd-spec23")
    if page:
        keys = "" if _starred(page, 1) else "+2     keys KB3 ITEM 1 EXEC\n"
        des = [i for i in (9, 11, 13, 15, 17, 19, 21) if not _starred(page, i)]
        keys += "".join("+2     keys KB3 ITEM %s EXEC\n" % " ".join(str(i)) for i in des)
        if keys:
            play("+1" + keys[2:], "pd-rcs")
            self.script_done("pd-rcs", 120)
        self.say("POST DOCKING: GNC 23 RCS F, forward jets F1L F3L F2R F4R F1U F3U F2U deselected "
                 "(%d keyed)" % len(des))
    else:
        self.say("POST DOCKING: GNC 23 never appeared on CRT 4 -- the jet deselection not done")

    page = _crt4_page(self, "SPEC 2 0 PRO", 20, "pd-spec20")
    rdb = R.keys_short(0.2, R.DAP_FMT[R.DAP_ROWS.index("PRI RATE DB")])
    keys = ("+1     keys KB3 ITEM 1 + 1 2 EXEC\n"
            "+3     keys KB3 ITEM 2 + 1 2 EXEC\n")
    if page and not re.search(r"ENA\s+7\*", page):
        keys += "+3     keys KB3 ITEM 7 EXEC\n"
    for edit in (3, 4):                                  # A9, then B9
        keys += ("+3     keys KB3 ITEM %d + 9 EXEC\n"
                 "+3     keys KB3 ITEM 5 2 %s EXEC\n"
                 "+3     keys KB3 ITEM 5 EXEC\n" % (edit, rdb))
    play(keys, "pd-dap-config")
    self.script_done("pd-dap-config", 180)
    self.say("POST DOCKING: GNC 20 DAP A,B to A12,B12, X JET ROT ENA, A9/B9 PRI RATE DB 0.2 LOADed")

    from dap_lamps import set_low_z

    def press():
        play("+1     dap %s low_z\n" % DAP_PANEL, "pd-lowz")
        self.script_done("pd-lowz", 60)

    ok, _n = set_low_z(self.lamps(), press, True)
    play("+1     dap %s lvlh\n" % DAP_PANEL, "pd-lvlh")
    self.script_done("pd-lvlh", 60)
    self.say("POST DOCKING: DAP LO Z%s, LVLH (verniers available)" % ("" if ok else " (LAMP DID NOT FOLLOW)"))

    # --- [22A] 2. ORBITER CONFIG FOR MATED OPS --------------------------------
    sw = ("ds_a", "ds_b", "ds_c", "cpp_a", "cpp_b", "cpp_c", "htr_1", "htr_2", "htr_3")
    play("".join("+%d     switch a7l_%s OFF\n" % (1 if i == 0 else 2, k) for i, k in enumerate(sw)),
              "pd-apds-powerdown")
    self.script_done("pd-apds-powerdown", 120)
    self.say("POST DOCKING: DOCKING MECHANISM POWERDOWN (8-6) -- A7L APDS, CONTROL PANEL and "
             "HEATERS/DCU POWER off")
    n = _exit_rpop(self)
    self.say("POST DOCKING: RPOP exited%s" % ("" if n else " (it was not running)"))

    page = _crt4_page(self, "SPEC 2 2 PRO", 22, "pd-spec22")
    keys = ""
    if page and not re.search(r"STAR TRK\s+3\*?\s+4\*", page):
        keys += "+2     keys KB3 ITEM 4 EXEC\n"
    keys += ("+2     keys KB3 ITEM 1 3 + 0 EXEC\n"
             "+2     keys KB3 ITEM 1 4 + 0 EXEC\n")
    play("+1" + keys[2:], "pd-strk")
    self.script_done("pd-strk", 60)
    self.say("POST DOCKING: GNC 22 -Z STAR TRK, -Y/-Z THOLD 0")

    page = _crt4_page(self, "SPEC 5 5 PRO", 55, "pd-spec55")
    if page and re.search(r"DES RCVR\s+26\*?\s+27\*", page):
        play("+1     keys KB3 ITEM 2 7 EXEC\n", "pd-gps")
        self.script_done("pd-gps", 60)
        self.say("POST DOCKING: GNC 55 GPS 2 reselected")

    page = _crt4_page(self, "SPEC 3 3 PRO", 33, "pd-spec33-end")
    if not page:
        self.say("POST DOCKING: CRT 4's REL NAV not heard; RNDZ NAV ENA left as it was")
    elif re.search(r"RNDZ NAV ENA\s+1\*", page):
        play("+1     keys KB3 ITEM 1 EXEC\n", "pd-rndz-nav-dsbl")
        self.script_done("pd-rndz-nav-dsbl", 60)
    self.say("POST DOCKING: [22A] done as far as modelled -- RNDZ NAV disabled; not modelled: "
             "O14-O16 RJD/DDU, FLT CNTLR PWR, SM 167, A6L PSU and lights, HHL stow, -Z COAS")


def stay(self):
    """STAY: the docked stack left running for whoever is watching -- a demo
    should not end the moment the APDS is powered down (owner, 2026-10-09:
    "Did you end it?").  Until the simulation is ended: the manager's End
    Simulation, or Ctrl-C here.  --from STAY reopens a finished docking (its
    DOCK capture) and does only this."""
    self.say("STAY: the docked stack is yours -- End Simulation in the manager, or Ctrl-C here, "
             "to finish")
    t0 = time.time()
    try:
        while getattr(self, "proc", None) is not None and self.proc.poll() is None:
            # --record: the docked stack recorded for --record-tail seconds,
            # then the recording saved while the simulation runs on
            if getattr(self.a, "record", None) and time.time() - t0 >= self.a.record_tail:
                self.record_stop()
            time.sleep(2.0)
    except KeyboardInterrupt:
        pass
    self.say("the simulation has ended")
    raise SystemExit(0)                  # no capture after STAY: there is nothing left to capture


R.Rendezvous.thc_pulses = thc_pulses_aft
_cw_ack_orig = R.Rendezvous.cw_ack


def _cw_ack_guarded(self, why=""):
    """While dock30's setup is being keyed, the flying loop does not play the alarm acknowledgement (it would wait on the panel lock
    for the length of a keying step, and a script played meanwhile would stop the one running): the setup's own thread does it."""
    if getattr(self, "_setup_busy", False) and threading.current_thread() is not getattr(self, "_setup_thread", None):
        return
    return _cw_ack_orig(self, why)


R.Rendezvous.cw_ack = _cw_ack_guarded
R.Rendezvous.dock30 = dock30
R.Rendezvous.dock = dock
R.Rendezvous.stay = stay
R.PHASES.extend(["DOCK30", "DOCK", "STAY"])

if __name__ == "__main__":
    # WHICH STATION FLIES WHAT.  The Ti burn's trim and MC1-MC4 are RCS burns
    # flown on the forward station's THC (RCS BURN, CC 9-3); the CDR moves to
    # the aft station at ESTABLISH RBAR [20C].  A whole run on the aft
    # controllers sent every `thc fwd` of those burns to a window that was not
    # running: they delivered 0.00 ft/s, the R-bar was reached 1,000 ft off and
    # 50 minutes late, and the propellant went on brake-and-recover pulses
    # (rndz-night1, rndz-dock1, 2026-10-13/14).  So a run that starts before
    # the manual phase starts forward and hands over at RBAR (--handover); one
    # resumed inside it, or at the docking, starts aft.
    _late = ("RPM", "TORVA", "VBAR", "HOLD", "DOCK30", "DOCK", "STAY")
    _from = None
    for _i, _a in enumerate(sys.argv):
        if _a == "--from" and _i + 1 < len(sys.argv):
            _from = sys.argv[_i + 1]
        elif _a.startswith("--from="):
            _from = _a.split("=", 1)[1]
    _aft = _from in _late
    # the aft station's hand controllers, unless asked otherwise
    if "--rhc" not in sys.argv:
        _all = "--station" in sys.argv and sys.argv[sys.argv.index("--station") + 1:][:1] == ["all"]
        sys.argv += ["--rhc", "both" if _all else "aft" if _aft else "lh"]
    # and that station's windows
    if "--station" not in sys.argv:
        sys.argv += ["--station", "aft" if _aft else "fwd"]
    if not _aft and "--handover" not in sys.argv:
        sys.argv += ["--handover"]
    # THROUGH 100 FT, as the card flies it: no stop (and no 7-minute settle and
    # hold) at 100 ft when the run goes on to the docking; --stop-at-100 keeps
    # the old stop (for the HOLD demo)
    _to = None
    for _i, _a in enumerate(sys.argv):
        if _a == "--to" and _i + 1 < len(sys.argv):
            _to = sys.argv[_i + 1]
        elif _a.startswith("--to="):
            _to = _a.split("=", 1)[1]
    if "--stop-at-100" in sys.argv:
        sys.argv.remove("--stop-at-100")
    elif "--through-100" not in sys.argv and (_to is None or _to in ("DOCK30", "DOCK", "STAY")):
        sys.argv += ["--through-100"]
    # the virtual hand controllers, so the THC's deflections can be watched
    # -- with a joystick plugged in, "auto" draws none (watch4, 2026-10-09)
    if "--input" not in sys.argv:
        sys.argv += ["--input", "virtual"]
    R.main()
