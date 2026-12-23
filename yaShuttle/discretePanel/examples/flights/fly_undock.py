#!/usr/bin/env python3
"""STS-134 FD15: the undocking, as the crew flies it from the stack in the undock attitude.

Phase 1 of the post-docking plan (RENDEZVOUS_PLAN / the 2026-10-18 plan "STS-134
after docking").  The starting capture is made by tools/undock_start.py (see its
docstring for the recipe); it is the docked stack at 150/03:19:40, 35 minutes
before the undock, in the VBAR attitude that UNIV PTG TGT ID 2 / BODY VECT 5 /
P 180 / OM 0 holds (tail to the Earth's centre, nose to the zenith, the bay toward
the ISS), and the flight software has its clock but not the navigation state.

    fly_undock.py --logs DIR --from SEPCFG [--to SEPCFG] [--rate 3] [--port-base N]
                  --tape .../OI340700-v44boot-sts134-ksc6-rndz2.mmv
                  --targets .../sts134-targets-undock-0320.txt

DIR holds sts134r-start (the undock_start.py capture, renamed) and the JSON files
beside the other drivers' captures.

PHASES (the STS-134 Rendezvous book, "UNDOCKING / SEPARATION TIMELINE", 2-4 to 2-7):
  START    the capture itself (no work; --from SEPCFG restores it)
  SEPCFG   UNDOCK PET -0:45 to -0:15: MCC UPLINK ORB SV / TGT SV and the RNP epoch;
           CONFIGURE RNDZ NAV FOR SEP [4C] (RNDZ NAV ENA, SV SEL FLTR);
           CONFIGURE FOR SEPARATION [5A] (DAP A12/B12, A/AUTO/VERN, LO Z; the forward
           RCS jets that plume the ISS deselected; UNIV PTG TGT ID 2, BODY VECT 5,
           P 180, Y 0, OM 0, TRK; ORBIT MNVR EXEC with TIG = the undock and the
           Orbiter's weight); the docking mechanism powered up.
  UNDOCK   UNDOCK PET -3:00 to +10 min: DAP FREE at the Orbiter FREE time (03:52:28), DAP B/FREE/ALT, NORM Z;
           APDS CIRC PROT OFF and UNDOCKING at the hook-drive command (03:53:08): the hooks open in 2:07
           (vehdyn's undocking model), HOOKS 1/2 OPEN and UNDOCK COMPLETE; the +Z pulse at 03:55:22 and the
           book's +Z pulses every 10 s to RDOT 0.2 ft/s; coast to 150 ft.  Ends in sts134r-undock.
Not modelled, so not done: RPOP/TCS/HHL, the STORRM PGSC, the CCTV configuration,
the RJD driver switches O14-O16, the MCC GO calls.
"""
import os
import sys

import json
import math

import numpy as np

import dock_autopilot as D       # extends fly_rndz134 with the A7L helpers
import fly_rndz134 as R
import rerndz as RR
import pilotmode                 # who flies: the app or a person (--pilot-mode)
import rndz_instruments as ins

FLOWN_BURNS = bool(os.environ.get("UNDOCK_FLOWN_BURNS"))      # UNDOCK_FLOWN_BURNS=1: NH2 -1.8 0 0 and MC5 0.1 0 0.5 ft/s as flown (History ch. 21), from the run's own state; NSR, TPI computed
FLOWN = bool(os.environ.get("UNDOCK_FLOWN"))      # UNDOCK_FLOWN=1: SEP2/NH2 as flown open-loop (rerndz.py) -- tried 2026-10-19, NH2 came out 10,000 ft off and MC5 asked 8.4 ft/s: the flown values were targeted from the real state, not ours; default: the CW designs of c1/c2
# THE FLY-AROUND'S RADIUS: the Rendezvous book gives 650 ft (+-50) CG-CG from the +V-bar at 04:20:00, but Figure 21.1's curve from
# SEP1 is, to a Clohessy-Wiltshire fit (11 points read off the figure, 81 ft rms, 2026-10-19), a trajectory that starts at x +836 ft,
# z -56 ft with xdot -0.03, zdot -3.2 ft/s up: a circle of ~800 ft turning at the 1.98 n rate (1.9 ft/s) plus the 1.5 ft/s SEP1.  The
# circle therefore opens from the book's 650 ft to 820 ft over its revolution, so that it ends where the figure's curve begins.  The
# fit is of a drawn curve and good to ~100 ft; the book's 650 is the planned radius, the figure's the reference trajectory.  Ledger #316.
# The documented profile (Stuit, AIAA STORRM DTO paper, p. 12 and Fig. 10; JSC-49686 sec. 6.17 p. 114): separate to 450 +-50 ft ahead, begin the
# fly-around there, open to 650 +-50 ft in the first ~100 deg of the lap and hold it; SEP1 at 650 ft.  (UNDOCK_FA_RHO0/RHO1/OPEN_DEG override;
# the 650 -> 820 spiral above was a fit to Figure 21.1 and is not documented -- UNDOCK_FA_RHO0=650 UNDOCK_FA_RHO1=820 restores it, but then
# UNDOCK_FA_OPEN_DEG=360.)
FA_RHO0 = float(os.environ.get("UNDOCK_FA_RHO0", "450"))
FA_RHO1 = float(os.environ.get("UNDOCK_FA_RHO1", "650"))
FA_OPEN = math.radians(float(os.environ.get("UNDOCK_FA_OPEN_DEG", "100")))
# UNDOCK_NO_VERN=1: the book's substitutes for the vernier DAP everywhere the checklist says VERN(...) (RNDZ failure/response summary, p. 1-4,
# "Loss of VRCS"): A/AUTO/PRI in place of VERN(PRI) -- the fly-around [9A] and SEP1 [8C] -- and A/AUTO/ALT in place of VERN(ALT) -- the
# track [11A] and the track holds after every burn, the undock/sep and the approach outside 2,000 ft; inside 2,000 ft (TDA) PRI again.
NO_VERN = bool(os.environ.get("UNDOCK_NO_VERN"))
SEP1_JETS = os.environ.get("UNDOCK_SEP1_JETS", "1") not in ("0", "")     # DEFAULT ON since 2026-10-22: SEP1 as the Mission Report flew it (UNDOCK_SEP1_JETS=0: the old planned-1.5 burn)
DAP62 = os.environ.get("UNDOCK_DAP62", "1") not in ("0", "")             # DEFAULT ON since 2026-10-22: the tape's generic A9/B9 and A7/B7 made p. 6-2's (dap_to_62 / dap_config)
os.environ.setdefault("YAGPC_VEHDYN_JET_DELAY_MS", "15")           # DEFAULT 15 since 2026-10-22: the 15 ms tail-on/tail-off transient of every RCS firing (JSC-10511 Rev B p. 7-2)      # SEP1 as flown: 6.48 s of L1A+R1A (1.67 up, 0.30 ahead) instead of the planned 1.5 ft/s radial up with the circle's trim
SEP1_VERN = bool(os.environ.get("UNDOCK_SEP1_VERN"))      # with NO_VERN: the checklist's A/AUTO/VERN after SEP1 [8C] and for the SEP2 track [11A] (f21); every other leg keeps the substitutes
FA_P_LEAD = float(os.environ.get("UNDOCK_FA_P_LEAD", "60"))     # (UNDOCK_FA_P_LEAD)           # deg of the circle: the next quarter turn starts 14 deg after the crossing (45 less half of the 62 deg the turn lasts)
HOOK_GMT = 150 * 86400 + 3 * 3600 + 53 * 60 + 8             # the hook-drive command (Mission Report)
UNDOCK_GMT = 150 * 86400 + 3 * 3600 + 55 * 60 + 22          # +Z pulse, Mission Report (03:55:22)
FREE_GMT = 150 * 86400 + 3 * 3600 + 52 * 60 + 28            # ISS FREE / Orbiter FREE (03:52:28)


def apply_mission_undock(path):
    """--mission FILE's "undock" block: the day-150 constants of STS-134 (the hook drive, the +Z pulse, FREE
    drift) and the attitude UNIV PTG holds, replaced by another flight's.  "hook", "undock", "free" are
    'DDD/HH:MM:SS' GMTs; "att" is [tgt, bv, p, om] (the ISS's V-bar attitude: 2, 5, 180, 0; Mir's R-bar docking
    attitude: 2, 5, 270, 180); "sepx" the separation burn [GMT, dv ft/s along the Orbiter's +X]."""
    global HOOK_GMT, UNDOCK_GMT, FREE_GMT, UNDOCK_ATT, SEPX, FLY81, ISS_FA, ISS_SEP1_S, ISS_SEP2_S
    u = json.load(open(path)).get("undock")
    if not u:
        return

    def g(t):
        d, rest = t.split("/")
        h, m, sec = (rest.split(":") + ["0", "0"])[:3]
        return int(d) * 86400 + int(h) * 3600 + int(m) * 60 + float(sec)
    HOOK_GMT, UNDOCK_GMT, FREE_GMT = g(u["hook"]), g(u["undock"]), g(u["free"])
    if "att" in u:
        UNDOCK_ATT = tuple(u["att"])
    if "sepx" in u:
        SEPX = (g(u["sepx"][0]), float(u["sepx"][1]))
    if "flyaround" in u:
        FLY81 = dict(u["flyaround"])
    if "iss_flyaround" in u:
        # THE ISS'S FLY-AROUND, NOT STS-81's (ledger #422): the +V-bar departure and the one lap of 650 ft about the station that STS-134 flew ([9A], _circle),
        # with this flight's times (Mission Report: the +X pulse that starts it, SEP1, SEP2).  STS-81's circle starts on the R-bar below Mir; from the ISS's
        # V-bar its transfer to that point crossed the station (STS-117, 2026-12-23: range 58.6 ft from the ISS origin, 25 ft under the modules).
        ISS_FA = True
        ISS_SEP1_S = float(u["iss_flyaround"].get("sep1_s", 6.48))
        ISS_SEP2_S = float(u["iss_flyaround"].get("sep2_s", 4.0))
        for k, ph in (("fa", "FA"), ("sep1", "SEP1"), ("sep2", "SEP2")):
            if k in u["iss_flyaround"]:
                RR.T[ph] = g(u["iss_flyaround"][k])


FA_RHC = float(os.environ.get("UNDOCK_FA_RHC", "0"))           # deg: >0 flies the STS-81 fly-around's pitch with RHC bursts (DAP INRTL, pitch DISC RATE) whenever Mir is more than this far off the -Z axis
FA_P_STEP = float(os.environ.get("UNDOCK_FA_P_STEP", "0"))     # deg: >0 commands the fly-around's pitch in steps this small (TD165 p. 4-22: a continuous pitch), 0 the quarter turns
FA_P_LEAD_S = float(os.environ.get("UNDOCK_FA_P_LEAD_S", "115"))   # STS-81 fly-around: seconds the pitch step is sent ahead of its crossing -- the turn's start delay (keying, the DAP's start) at the DAP's 0.130 deg/s; the angle used is the ACTUAL one plus the actual rate over this time
ISS_P_STEP = float(os.environ.get("UNDOCK_ISS_P_STEP", "5"))     # deg: the ISS fly-around's pitch follows the ISS's bearing in steps this small (TD 165 pp 4-22..4-23: a continuous pitch at the lap rate plus the orbit rate keeps the target centred in the COAS); 0 = the quarter turns
ISS_P_LEAD_S = float(os.environ.get("UNDOCK_ISS_P_LEAD_S", "30"))   # s: each step is the bearing this far ahead (keying ~8 s, the DAP's start and its 2 deg deadband)
UNDOCK_ATT = (2, 5, 180, 0)                                  # UNIV PTG TGT ID, BODY VECT, P, OM at the separation configuration
SEPX = None                                                   # (GMT, ft/s along the Orbiter's +X): the Mir flight's separation burn
ISS_SEP2_S = 4.0                                               # s of -X (down) firing of the ISS flight's second separation burn (cue card: 4 s, 1.0 ft/s)
ISS_SEP1_S = 6.48                                              # s of +X firing of SEP1 (STS-134's 6.48; STS-117's Mission Report 5.2)
ISS_FA = False                                                 # the mission file's "iss_flyaround": the ISS-style fly-around (flyaround(), _circle) with the flight's own times, then SEPX
FLY81 = None                                                  # the mission's "flyaround" block (STS-81's twice-orbital-rate fly-around): rho_min, rho_max (ft), revs, legs_per_rev, end_lead (s)


def sp(n):
    """A number as the keyboard takes it: one key a digit."""
    return " ".join(str(int(n)))


def met_of_gmt(gmt):
    """The mission elapsed time (s) of a GMT (s of the year, the vehicle's form)."""
    return gmt - R.gmt_of_unix(R.MET_ZERO_UNIX)


D.A7L_LIGHT.update({"HOOKS 1 OPEN": (0, 0x0400), "HOOKS 2 OPEN": (0, 0x0200), "UNDOCK COMPLETE": (0, 0x0080),
                    "APDS PROTECT CIRCUIT OFF": (0, 0x4000)})


class Undock(R.Rendezvous):
    null_read_wait = float(os.environ.get("UNDOCK_NULL_READ_WAIT", "1.5"))      # s after a pass's last hold before VGO is read: the last axis was learned 0.139 for 0.27 ft/s^2 at 1.5 s (TPI, f75a)
    null_couple = tuple(float(x) for x in os.environ.get("UNDOCK_NULL_COUPLE", "-0.196,-0.20").split(",")) if os.environ.get("UNDOCK_NULL_COUPLE", "-0.196,-0.20") else None      # (kxz, kzx): the X<->Z coupling of the THC holds, from the truth state (TPI, tpi-test6); "" turns the coupled solution off
    thc_acc = {"+x": 0.28, "-x": 0.27, "+y": 0.40, "-y": 0.40, "+z": 0.39, "-z": 0.52}      # the THC accelerations (ft/s^2) the truth state gives at ~214,000 lb (tpi-test6: -X 0.27, -Z 0.50; tpi-test8: -Z 0.53, -X 0.27; +X 0.28, +Z 0.39 from the trims), in place of THC_ACC_SEED's guesses (1.22 for -Z)
    null_order = os.environ.get("UNDOCK_NULL_ORDER", "")      # "xyz" to fly X before Z: a -X hold after a -Z hold gave 0.138 ft/s^2, before it 0.268 (TPI, f75a and two tests)
    null_first_scale = float(os.environ.get("UNDOCK_NULL_FIRST", "1.0"))      # the first VGO-nulling pass flies this fraction of the aim (UNDOCK_NULL_FIRST=1 for the old)
    ku_low = True        # the Ku RADAR OUTPUT LOW switch is NOT thrown by rr_watch_output's thread (it fires the moment range < 700 ft -- at SEP1's ~640 ft that is
                         # mid-keying, and its script REPLACED the DAP keying: f36a, f38a, f38c died at 'dap a6u z_norm' never appeared); sep1() throws it first, in order
    # The re-rendezvous' -Z AXIS TARGET TRACK [11A] (book p. 2-11, PDF p. 43) is DAP A/AUTO/VERN(ALT), not [12A]'s B/AUTO/ALT that the
    # rendezvous phase's TRACK_KEYS has: the B/ALT primaries left ~0.2 ft/s of net translation when the maneuver stopped
    # (f6, GMT 12978870: a step of -0.21 ft/s in RDOT; SEP2's solution then needed a -0.9 ft/s radial part).  Ledger #316.
    TRACK_KEYS = ("+3     keys ITEM 2 1 EXEC\n"
                  "+3     keys ITEM 8 + 1 EXEC\n"
                  "+3     keys ITEM 1 4 + 3 EXEC\n"
                  "+3     keys ITEM 1 7 + 0 EXEC\n"
                  "+3     dap c3 a\n"
                  "+2     dap c3 auto\n"
                  "+2     dap c3 %s\n"
                  "+3     keys ITEM 1 9 EXEC\n") % os.environ.get("UNDOCK_TRACK_JETS", "alt" if NO_VERN else "vern")      # UNDOCK_TRACK_JETS=alt|pri: the experiment (f12, f13)

    def ops201_track(self, name, limit=1200.0):
        """UNDOCK_TRACK_ONCE=1: the -Z AXIS TARGET TRACK [11A] is keyed ONCE, at SEP2 -00:20 (the re-rendezvous timeline has it nowhere else: pages 2-10 to 2-26);
        the base class re-keys it (OPS 201, UNIV PTG items, TRK) after every burn and again before each burn.  After a burn the book's cards go OPS 201 PRO and
        the DAP back to A/AUTO/VERN, nothing more, so with the option only that is keyed and no track maneuver is restarted."""
        if os.environ.get("UNDOCK_TRACK_ONCE") and getattr(self, "_track_keyed", False):
            dap = "".join(l + "\n" for l in self.TRACK_KEYS.splitlines() if "dap c3" in l)
            self.play("+1     keys OPS 2 0 1 PRO\nwait crt 1 title 2011/ timeout 180\n" + dap, name)
            self.script_done(name, 300)
            self.say("crew: OPS 201 and the DAP back to VERN; the -Z track is already on ([11A] is performed once)")
            return
        self._track_keyed = True
        return super().ops201_track(name, limit)

    def track_complete(self, name, limit=1200.0):
        """The base class ends the track maneuver with DAP A/AUTO/VERN; with UNDOCK_NO_VERN the hold is A/AUTO/ALT ([11A]'s
        VERN(ALT) with its substitute).  (The base class's log line still says VERN.)"""
        if not NO_VERN or (SEP1_VERN and name.startswith("sep2")):
            return super().track_complete(name, limit)
        orig = self.play
        self.play = lambda text, nm, *a, **k: orig(text.replace("dap c3 vern", "dap c3 alt"), nm, *a, **k)
        try:
            return super().track_complete(name, limit)
        finally:
            del self.play

    def press_jets(self, opt, name):
        """DAP A/AUTO/<opt> on C3 (NO_VERN's substitutes where dock_autopilot's dap_modes presses VERN)."""
        self.do(name, "+1     dap c3 a\n+2     dap c3 auto\n+2     dap c3 %s\n" % opt, 2)

    # --- helpers --------------------------------------------------------------
    def do(self, name, text, settle=8, dump=None, timeout=180):
        """Play a crew script, wait for its last step and a settle time, and show a page."""
        self.play(text, name)
        self.script_done(name, timeout)
        self.wait_sim(settle)
        if dump:
            return self.dump_screen(dump)
        return ""

    def start(self, resume=None):
        # the start capture is the undock_start.py one: restore it as it is
        r = super().start(resume)
        # ... but with the DAP in FREE DRIFT (the Mission Report: docked, the DAP was moded to Free Drift).  The capture's DAP is in AUTO tracking a UNIV PTG
        # attitude that is not the card's and a relative navigation state from the docking day: the DAP error was +75 deg, then -60 until sepcfg keyed the
        # card's UNIV PTG, and the jets fired for those ~5 simulated minutes against a stack that does not move (vehdyn: jets fired while docked move
        # nothing).  sepcfg puts the DAP back in A/AUTO/VERN once UNIV PTG is the card's (ledger #425).
        self.do("start-free", "+1     dap c3 free\n", 3)
        return r

    # --- phases ---------------------------------------------------------------
    def sepcfg(self):
        tru = self.truth()
        self.say("SEPCFG: GMT %.1f, the stack %.1f min before the undock" % (tru["gmt"], (UNDOCK_GMT - tru["gmt"]) / 60.0))
        # MCC UPLINK ORB SV, TGT SV [5A] (the RNP epoch first)
        self.uplink()
        self.wait_sim(20)
        # CONFIGURE RNDZ NAV FOR SEP [4C]: RNDZ NAV ENA - ITEM 1 EXEC (*), SV SEL - FLTR
        page = self.do("sep-rndznav", "+1     keys SPEC 3 3 PRO\n+5     keys ITEM 1 EXEC\n", 20, "SPEC 33 after RNDZ NAV ENA")
        if "SV SEL 4 PROP" in page:
            page = self.do("sep-svsel", "+1     keys ITEM 4 EXEC\n", 12, "SPEC 33 after SV SEL")
        self.say("SEPCFG: SV SEL %s" % ("FLTR" if "SV SEL 4 FLTR" in page else "not FLTR: " + page[:0]))
        # CONFIGURE FOR SEPARATION [5A]: DAP config A12, B12
        self.do("sep-dapcfg", "+1     keys SPEC 2 0 PRO\nwait crt 1 title /020/ timeout 120\n"
                              "+3     keys ITEM 1 + 1 2 EXEC\n+3     keys ITEM 2 + 1 2 EXEC\n", 10, "SPEC 20 DAP CONFIG")
        # [GNC_23_RCS]: RCS F - ITEM 1 EXEC (*), the forward jets that plume the ISS off
        # The book's step is "JET DES F1L ... F2U - ITEMs 9-21 EXEC (no *)": the mated attitude control's deselected jets
        # (the same page, "(*)") are put back, so the forward jets are AVAILABLE at the undock.  The start capture has them
        # all selected already (PASS: FWD mask FFFF), so there is nothing to key; the earlier version keyed the items and
        # DESELECTED them (mask 9979, then BB7B after the up jets were put back), leaving F1L F3L F2R F4R out through the
        # fly-around and the re-rendezvous and the DAP's rotations with net force (ledger #316).
        self.do("sep-rcs", "+1     keys SPEC 2 3 PRO\nwait crt 1 title /023/ timeout 120\n+3     keys ITEM 1 EXEC\n",
                10, "SPEC 23 RCS F selected, the forward jets as they are (all available)")
        # [GNC_UNIV_PTG]: TGT ID +2, BODY VECT +5, P +180, Y +0, OM +0, ERR TOT, TRK
        self.do("sep-univptg", "+1     keys RESUME\n"
                               "+3     keys ITEM 8 + %s EXEC\n"
                               "+3     keys ITEM 1 4 + %s EXEC\n"
                               "+3     keys ITEM 1 5 + %s EXEC\n"
                               "+3     keys ITEM 1 6 + 0 EXEC\n"
                               "+3     keys ITEM 1 7 + %s EXEC\n"
                               "+3     keys ITEM 2 3 EXEC\n"
                               "+3     keys ITEM 1 9 EXEC\n"
                               % (sp(UNDOCK_ATT[0]), sp(UNDOCK_ATT[1]), sp(UNDOCK_ATT[2]), sp(UNDOCK_ATT[3])),
                               15, "UNIV PTG")
        # DAP: A/AUTO/VERN, LO Z (the DAP panel, C3): the card's [5A] setting, now that UNIV PTG commands the attitude the stack is in (it was keyed before
        # UNIV PTG, with the capture's own attitude command still in force: ledger #425)
        D.dap_modes(self, "a", True)
        self.wait_sim(5)
        c = self.compare() or {}
        self.say("SEPCFG: DAP attitude error %s, PASS attitude vs the truth %s" % (c.get("dap_att_err"), c.get("pass_att_err_deg")))
        # ORBIT MNVR EXEC [5A]: TIG = the undock, any non-zero delta-V, the Orbiter's weight
        wt = self.orbiter_lb()
        met = met_of_gmt(UNDOCK_GMT)
        d, h, m, s = R.dhms_f(met)
        self.do("sep-mnvr", "+1     keys OPS 2 0 2 PRO\nwait crt 1 title 2021/ timeout 180\n"
                            "+3     keys RESUME\nwait crt 1 title MNVR EXEC timeout 60\n"
                            "+4     keys ITEM 9 + %s EXEC\n"
                            "+4     keys ITEM 1 0 + %s + %s + %s + %s EXEC\n"
                            "+4     keys ITEM 1 9 + 1 EXEC\n"
                            "+4     keys ITEM 2 2 EXEC\n"
                            "+4     keys ITEM 2 3 EXEC\n"
                            % (sp(round(wt)), sp(d), sp(h), sp(m), sp(round(s))), 10, "ORBIT MNVR EXEC loaded", timeout=300)
        self.do("sep-ops201", "+1     keys OPS 2 0 1 PRO\nwait crt 1 title 2011/ timeout 180\n", 10, "back in OPS 201")
        # DOCKING MECHANISM POWERUP (APDS)
        D.a7l(self, "power_on", tag="sep-apds-power")
        self.wait_sim(5)
        self.say("SEPCFG: A7L lights %s" % (D.a7l_lights(self),))
        self.say("SEPCFG done: UNDOCK GMT %d (MET %03d/%02d:%02d:%02d), Orbiter weight %d lb"
                 % (UNDOCK_GMT, d, h, m, s, round(wt)))


    def manual_watch(self, label, dv, what, least=None):
        """A PERSON FLIES THIS (--pilot-mode manual, STICK ONLY): nothing is sent to the hand controllers.  The program says what the app would
        have done, then watches the truth's relative velocity (LVLH) and goes on when the wanted change has been made -- within the larger of 0.12
        ft/s and 15% of it, or past it by that much -- or, for a pulse with no size (dv None), when the velocity has changed by `least`.  The
        wait is a person's, not the app's: FLY_MANUAL_LEG_S (default 90 min), after which the sequence goes on from wherever the vehicle is.
        The cue-card keystrokes and the DAP and switch changes between these steps stay the program's.  Returns the change got (LVLH, ft/s)."""
        limit = float(os.environ.get("FLY_MANUAL_LEG_S") or 5400.0)
        s0 = self.lvlh_state()
        t0 = self.truth()["t"]
        n = None if dv is None else float(np.linalg.norm(dv))
        tol = None if n is None else max(0.12, 0.15 * n)
        self.say("%s: MANUAL -- you fly this with the hand controllers; nothing is sent to them.  %s%s; the program goes on when it is done "
                 "(or after %.0f min)" % (label, what, "" if dv is None else ": delta-V %+.2f %+.2f %+.2f ft/s (LVLH), |%.2f|" % (*dv, n), limit / 60.0))
        while True:
            self.wait_sim(2)
            self._burn_tick()
            got = self.lvlh_state()[3:] - s0[3:]
            if dv is None:
                if float(np.linalg.norm(got)) >= (least or 0.08):
                    break
            elif float(np.linalg.norm(np.array(dv, float) - got)) <= tol or float(np.dot(got, dv)) / max(n, 1e-9) > n + tol:
                break
            if self.truth()["t"] - t0 > limit:
                self.say("%s: MANUAL -- the %.0f min ran out" % (label, limit / 60.0))
                break
        got = self.lvlh_state()[3:] - s0[3:]
        self.say("%s: MANUAL -- done: delta-V got %+.2f %+.2f %+.2f ft/s (|%.2f|)" % (label, *got, float(np.linalg.norm(got))))
        return got

    def thc_pulse(self, ax, sgn, n=1, gap=10.0, name="und-pulse"):
        """n THC pulses on the aft THC along body axis ax (x, y, z), sign sgn, gap seconds apart."""
        if pilotmode.is_manual():
            self.manual_watch(name, None, "give %d aft-THC pulse%s along body %s%s (the book's +Z pulse: out from the port)"
                              % (n, "" if n == 1 else "s", "+" if sgn > 0 else "-", ax.upper()), least=0.08 * n)       # the book's pulse is about 0.10 ft/s; the separation's own drift is 0.03 in the first minutes
            return
        st_ax, pos = D.AFT_STICK[ax]
        neg = "+" if pos == "-" else "-"
        stick = (pos if sgn > 0 else neg) + st_ax
        text = "".join("+%s   thc aft %s 0.30\n" % ("1.0" if i == 0 else "%.1f" % gap, stick) for i in range(n))
        self.play(text, name)
        self.script_done(name, 60 + n * (gap + 2))

    def rng(self):
        """The CG-CG range (ft) and range rate (ft/s) from the truth's relative state (rel(): the two feeds
        at one instant, a dropped-sample guard)."""
        s = self.lvlh_state()
        r = float(np.linalg.norm(s[:3]))
        return r, float(np.dot(s[:3], s[3:]) / max(r, 1e-6))

    def undock(self):
        self.say("UNDOCK: GMT %.1f; FREE drift at %d, hook drive at %d, the +Z pulse at %d"
                 % (self.truth()["gmt"], FREE_GMT, HOOK_GMT, UNDOCK_GMT))
        prefree = os.environ.get("UNDOCK_PREFREE", "")      # "save": do the DAP prep, capture "prefree" ~3 min before the book's A9/B9 step and stop (a start for a recorded run); "skip": a run restored from that capture
        if DAP62 and prefree != "skip":
            # the stored A9 / B9 made 6-2's NOW (the edit takes ~8 min of vehicle time), the stack back on A12/B12 until the book's A9/B9 at PET -3:00
            self.dap_to_62(9, self.DAP_PROX, "A9B9-undock")
            self.do("und-dap12", "+1     keys SPEC 2 0 PRO\nwait crt 1 title /020/ timeout 120\n"
                                 "+3     keys ITEM 1 + 1 2 EXEC\n+3     keys ITEM 2 + 1 2 EXEC\n+3     keys RESUME\n", 6, "SPEC 20, back on A12 B12")
        if prefree == "save":
            self.wait_gmt(FREE_GMT - 175)
            self.snapshot("prefree")
            self.say("UNDOCK: capture 'prefree' taken at GMT %.0f (150/%s); stopping" % (self.truth()["gmt"], __import__("time").strftime("%H:%M:%S", __import__("time").gmtime(self.truth()["gmt"] - 150 * 86400))))
            raise SystemExit(0)
        # [GNC_20] Config DAP A,B to A9,B9 -- UNDOCK PET -3:00 (the book), before the FREE drift
        self.wait_gmt(FREE_GMT - 150)
        self.do("und-dap9", "+1     keys SPEC 2 0 PRO\nwait crt 1 title /020/ timeout 120\n"
                            "+3     keys ITEM 1 + 9 EXEC\n+3     keys ITEM 2 + 9 EXEC\n", 10, "SPEC 20, DAP A9 B9")
        self.do("und-resume", "+1     keys RESUME\n", 4)
        # UNDOCKING OPERATIONS [6A] step 1, "When MCC-H and ISS issue GO for Undocking": ORB TO TGT -- the
        # docked pair is one point, and PASS's two propagated states had drifted apart (0.65 ft/s by now)
        self.wait_gmt(FREE_GMT - 60)
        self.do("und-orb2tgt", "+1     keys SPEC 3 3 PRO\n+4     keys ITEM 1 0 EXEC\n", 10, "SPEC 33 after ORB TO TGT")
        self.do("und-resume2", "+1     keys RESUME\n", 4)
        # DAP: B/FREE/ALT, NO LO Z, PULSE/PULSE/PULSE -- both stations in FREE drift (03:52:28)
        self.wait_gmt(FREE_GMT - 45)          # the DAP buttons take ~25 s of script and lamp checks
        D.dap_modes(self, "b", False)
        self.do("und-free", "+1     dap c3 free\n+2     dap c3 alt\n", 4)
        r, rd = self.rng()
        self.say("UNDOCK: DAP B/FREE/ALT at GMT %.0f, range %s ft" % (self.truth()["gmt"], r))
        # COMMAND UNDOCKING: APDS CIRC PROT OFF, then UNDOCKING (hook drive at 03:53:08)
        self.wait_gmt(HOOK_GMT - 6)
        D.a7l(self, "circ_prot_off", "undocking", tag="und-apds")
        t_cmd = self.truth()["gmt"]
        self.say("UNDOCK: UNDOCKING pb pressed, GMT %.0f (the command acts a second after the press)" % t_cmd)
        ok = D.a7l_wait(self, "UNDOCK COMPLETE", limit=240, label="the hooks opening")
        t_done = self.truth()["gmt"]
        lit = D.a7l_lights(self)
        self.say("UNDOCK: UNDOCK COMPLETE %s at GMT %.0f (%.0f s after the command, the MR drive 127 s); lights: %s"
                 % ("lit" if ok else "NEVER LIT", t_done, t_done - t_cmd, ", ".join(sorted(lit)) if lit else "?"))
        # the +Z pulse at 03:55:22
        self.wait_gmt(UNDOCK_GMT - 1)
        self.thc_pulse("z", +1, 1, name="und-pulse-1")
        self.wait_sim(3)
        r, rd = self.rng()
        self.say("UNDOCK: the +Z pulse at GMT %.0f: range %s ft rdot %s ft/s" % (self.truth()["gmt"], r, rd))
        # physical separation +1:00 and on: DAP A/VERN? the book's +Z pulses every 10 s to RDOT > 0.2 ft/s
        self.wait_gmt(UNDOCK_GMT + 60)
        # the book's +Z (out) pulses to RDOT > 0.2 ft/s: the DAP's pulses come out at ~0.04 ft/s here (the jets'
        # 0.16 s for the 0.10 ft/s the page says), so the speed is flown as a THC hold along the port's axis (+x)
        self.reselect_fwd_up_jets()
        s = self.lvlh_state()
        if ins.APPROACH == "rbar":
            # the port's axis is the nadir, not the V-bar: close at 0.35 ft/s along it
            a = self.port_axis_lvlh()
            along = float(np.dot(s[3:6], a))
            self.thc_burn(tuple((0.35 - along) * a), "und-sep")
        else:
            self.thc_burn((0.35 - s[3], 0.0, 0.0), "und-sep")
        r, rd = self.rng()
        self.say("UNDOCK: separating at RDOT %s ft/s, range %s ft" % (rd, r))
        t0 = self.truth()["t"]
        off = False
        while (self.rng()[0] or 0) < 150.0 and self.truth()["t"] - t0 < 1800:
            if not off and (self.rng()[0] or 0) > 100.0:
                # [STS-134 Rendezvous book, Undocking 5-24 and the timeline's step 5 "POWER OFF"]: When RNG > 100 ft: A7L POWER OFF pb - push, then the STATUS
                # lights (eighteen) are off.  (Before that LATCHES OPEN and RING FINAL POSITION stay lit: they are UNDOCKING PREP's docked state, 8-7.)
                off = True
                D.a7l(self, "power_off", tag="und-apds-off")
                self.say("UNDOCK: range > 100 ft, APDS POWER OFF; lights now: %s" % (", ".join(sorted(D.a7l_lights(self) or [])) or "none"))
            self.wait_sim(20)
        r, rd = self.rng()
        self.say("UNDOCK done: range %s ft, RDOT %s ft/s at GMT %.0f" % (r, rd, self.truth()["gmt"]))


    # ------------------------------------------------------------------------------------------------
    # THE LEGS AFTER THE UNDOCKING: fly-around, SEP1, SEP2 (this file), then the re-rendezvous
    # ------------------------------------------------------------------------------------------------
    def deselect_fwd_jets(self):
        """[5A] CONFIGURE FOR SEPARATION, as the book has it: SPEC 23, JET DES F1L F3L F2R F4R F1U F3U F2U -- ITEMs 9-21 EXEC (no *), i.e. the seven
        forward jets that plume the ISS DESELECTED (the same items with (*) on the return-to-flight-plan page put them back).  UNDOCK_FWD_DESELECT=1
        (f27): the capture has them all selected (FWD mask FFFF); this toggles them out at the start of the fly-around, and they stay out."""
        if not os.environ.get("UNDOCK_FWD_DESELECT") or getattr(self, "_fwd_out", False):
            return
        keys = "".join("+3     keys ITEM %s EXEC\n" % " ".join(str(i)) for i in (9, 11, 13, 15, 17, 19, 21))
        self.do("fa-fwd-out", "+1     keys SPEC 2 3 PRO\nwait crt 1 title /023/ timeout 120\n" + keys + "+4     keys RESUME\n", 8,
                "SPEC 23: F1L F3L F2R F4R F1U F3U F2U deselected")
        self._fwd_out = True

    def restore_fwd_jets(self):
        """The same seven items again (SPEC 23, ITEMs 9-21 EXEC) put the forward jets back after the SEP1-to-SEP2 leg (UNDOCK_FWD_RESTORE=1; f28):
        the unbalanced forward firings were only a problem on that leg, the later legs ran fine with them selected."""
        if not (os.environ.get("UNDOCK_FWD_DESELECT") and os.environ.get("UNDOCK_FWD_RESTORE")) or not getattr(self, "_fwd_out", False):
            return
        keys = "".join("+3     keys ITEM %s EXEC\n" % " ".join(str(i)) for i in (9, 11, 13, 15, 17, 19, 21))
        self.do("sep2-fwd-in", "+1     keys SPEC 2 3 PRO\nwait crt 1 title /023/ timeout 120\n" + keys + "+4     keys RESUME\n", 8,
                "SPEC 23: F1L F3L F2R F4R F1U F3U F2U selected again")
        self._fwd_out = False

    def reselect_fwd_up_jets(self):
        """SPEC 23: F1U, F3U and F2U back in (ITEMs 17, 19, 21).  SEPCFG deselects them as the book does, to keep
        their plumes off the ISS; with them out the DAP's +Z translation (the pulses and THC holds along the
        port's axis, 'out') fires only the aft up jets, the pitching moment is taken out with the down jets,
        and the Orbiter gets a tenth of the delta-V.  The simulation has no plume, so they go back in (a
        deviation, logged)."""
        if getattr(self, "_fwd_up_in", False) or not os.environ.get("UNDOCK_DESELECT_JETS"):
            return          # SEPCFG leaves the forward jets selected now (ledger #316); UNDOCK_DESELECT_JETS=1: the old keying
        self.do("fa-jets", "+1     keys SPEC 2 3 PRO\nwait crt 1 title /023/ timeout 120\n"
                           "+3     keys ITEM 1 7 EXEC\n+3     keys ITEM 1 9 EXEC\n+3     keys ITEM 2 1 EXEC\n"
                           "+4     keys RESUME\n", 8, "SPEC 23, F1U F3U F2U reselected")
        self._fwd_up_in = True

    def port_axis_lvlh(self):
        """The target's port axis in its LVLH (unit; the ISS's +X, Mir's +Z the nadir)."""
        tru, tgt = self.feeds()
        ex, ey, ez = ins.lvlh_axes(list(tgt["r"]), list(tgt["v"]))
        a = ins.to_m50(ins.qmat(tgt["q"]), list(ins.PORT_AX))
        return np.array([ins.dot(a, e) for e in (ex, ey, ez)])

    def sepx(self):
        """THE SEPARATION BURN of a flight with no fly-around and re-rendezvous (STS-81: the +X separation, 3.0
        ft/s, Mission Report 020:04:02:00): a THC burn along the Orbiter's +X, the DAP on A/AUTO/PRI,
        then the range watched until it opens past a mile."""
        if SEPX is None:
            self.say("SEPX: no separation burn in this flight's mission file")
            return
        tig, dv = SEPX
        # the burn's direction in the target's LVLH: the Orbiter's +X in the attitude it holds
        axes, q = self.body_axes_lvlh()
        bx = ins.to_m50(ins.qmat(q), [1.0, 0.0, 0.0])
        d = [dv * ins.dot(bx, e) for e in axes]
        if ISS_FA:
            # the ISS's SEP BURNS [8B] (JSC-48072-117 p 2-8): the radial burn is +X (up) 1.5 ft/s in 6 s, i.e. 0.25 ft/s per s; flown 5.2 s on STS-117
            d = [0.0, 0.0, -0.25 * ISS_SEP1_S]
        elif FLY81:
            # the Flight Plan's final burn: "+X RETRO" from the +R-bar (attitude LVLH R 180 P 180 Y 0, +X toward -V) -- the burn is flown
            # retrograde along the V-bar from the attitude the fly-around leaves (the Flight Plan's final LVLH maneuver is not keyed here)
            d = [-dv, 0.0, 0.0]
        self.say("SEPX: %.1f ft/s along +X, LVLH %+.2f %+.2f %+.2f, TIG GMT %.0f (now %.0f)"
                 % (dv, *d, tig, self.truth()["gmt"]))
        if self.truth()["gmt"] < tig - 90.0:
            self.wait_gmt(tig - 90.0)
        got = self.thc_burn(tuple(d), "sepx", tig=tig)
        self.wait_sim(120)
        s = self.lvlh_state()
        self.say("SEPX done: range %.0f ft, x %.0f y %.0f z %.0f, GMT %.0f; dv got %s"
                 % (float(np.linalg.norm(s[:3])), s[0], s[1], s[2], self.truth()["gmt"], [round(float(x), 2) for x in got]))

    def sep2x(self):
        """The ISS flight's final separation burn (cue card [8B] 3: -X (down) 4 s, 1.0 ft/s, 28 min after the radial burn; STS-117 flew 3.9 s)."""
        tig = RR.T["SEP2"]
        d = [0.0, 0.0, 0.25 * ISS_SEP2_S]
        self.say("SEP2X: %.2f ft/s radially down, LVLH %+.2f %+.2f %+.2f, TIG GMT %.0f (now %.0f)" % (-d[2], *d, tig, self.truth()["gmt"]))
        if self.truth()["gmt"] < tig - 90.0:
            self.wait_gmt(tig - 90.0)
        got = self.thc_burn(tuple(d), "sep2x", tig=tig)
        self.wait_sim(120)
        s = self.lvlh_state()
        self.say("SEP2X done: range %.0f ft, x %.0f y %.0f z %.0f, GMT %.0f; dv got %s"
                 % (float(np.linalg.norm(s[:3])), s[0], s[1], s[2], self.truth()["gmt"], [round(float(x), 2) for x in got]))

    def lvlh_state(self):
        """The Orbiter's centre of mass against the ISS: (x, y, z, xdot, ydot, zdot) in ft, ft/s, LVLH
        (x ahead, y right, z down), the rotating frame's rates (rndz_manual.rel)."""
        r = self.rel("cg", noisy=False)
        return np.array(list(r["r"]) + list(r["v"]))

    def body_axes_lvlh(self):
        """The truth's attitude: (LVLH axes, q)."""
        tru, tgt = self.feeds()
        ex, ey, ez = ins.lvlh_axes(list(tgt["r"]), list(tgt["v"]))
        return (ex, ey, ez), tru["q"]

    def mir_pitch_err(self):
        """Mir's direction in the Orbiter's X-Z plane, deg from -Z toward +X (positive: toward the nose), from the truth."""
        tru, tgt = self.feeds()
        los = [tgt["r"][i] - tru["r"][i] for i in range(3)]
        b = ins.to_body(ins.qmat(tru["q"]), los)
        return math.degrees(math.atan2(b[0], -b[2]))

    def rhc_control(self):
        """UNDOCK_FA_RHC: the pitch is flown as the crew would (TD165 p. 4-22): DAP INRTL, pitch DISCRETE RATE (the DAP rate, 0.130 deg/s), the aft RHC deflected in bursts.
        A burst chases Mir when it is more than the deadband off -Z and stops once the bay has gone past -Z by half the deadband; between bursts the attitude holds and Mir
        drifts back out.  The sign of the RHC's pitch is learned from the first burst (e must fall)."""
        st = self._rhc
        e = self.mir_pitch_err()
        gmt = self.truth()["gmt"]
        if not st["on"]:
            return
        if pilotmode.is_manual():                  # a person flies the pitch (the RHC is theirs); the program only reports the error
            if not st.get("manual_said") or gmt - st["manual_said"] >= 300.0:
                st["manual_said"] = gmt
                self.say("FLYAROUND RHC: MANUAL -- you fly the pitch with the aft RHC; Mir is %+.1f deg off -Z" % e)
            return
        if False and st["dir"] and st["e0"] is not None and st["t0"] is not None and gmt - st["t0"] > 5.0 and not st["checked"]:      # the learning flipped a right sign on Mir's own drift (fa22): the sign is fixed now
            if (e - st["e0"]) * st["dir"] > 0.5:                # it moved the wrong way
                st["sign"] = -st["sign"]
                self.say("FLYAROUND81 RHC: the burst moved Mir %+.1f deg the wrong way; pitch sign now %+d" % (e - st["e0"], st["sign"]))
            st["checked"] = True
        if st["dir"] == 0 and abs(e) > FA_RHC:
            st["dir"] = 1 if e > 0 else -1
            st["checked"] = False
        elif st["dir"] and e * st["dir"] < -0.5 * FA_RHC:
            st["dir"] = 0
        if st["dir"]:
            T = min(20.0, max(3.0, abs(e + 0.5 * FA_RHC * st["dir"]) / 0.065))
            st["e0"], st["t0"] = e, gmt
            name = "fa81-rhc-%d" % st["n"]
            st["n"] += 1
            self.play("+0.0   rhc aft pitch %.2f %.1f\n" % (0.35 * st["sign"] * st["dir"], T), name)
            self.script_done(name, 120)
            self.say("FLYAROUND81 RHC: Mir %+.1f deg off -Z; burst %+d for %.0f s" % (e, st["sign"] * st["dir"], T))
        else:
            self.say("FLYAROUND81 RHC: Mir %+.1f deg off -Z; coasting" % e)

    def th_lead(self, s):
        """The circle angle (deg, from the +R-bar toward the +V-bar) the Orbiter will be at FA_P_LEAD_S seconds from now, from its ACTUAL position and rate (the
        LVLH state s), less 2 deg so that a climb straight up the R-bar (angle and rate zero) holds P 270.  Steps timed from the nominal schedule or from a fixed
        angle fired early (the first quadrant started late, the first leg's targets lag it: fa9-fa11 had the bay 25-28 deg off there)."""
        x, z, vx, vz = float(s[0]), float(s[2]), float(s[3]), float(s[5])
        r2 = x * x + z * z
        om = (z * vx - x * vz) / r2 if r2 > 1.0e4 else 0.0              # rad/s
        return math.degrees(math.atan2(x, z)) + math.degrees(om) * FA_P_LEAD_S - 2.0

    def p_for(self, x, z, current=None, th_deg=None):
        """UNIV PTG's P (BODY VECT 5, TGT ID 2) for the fly-around's next quarter turn: P 180 for the ISS behind, 90
        below, 0 ahead, 270 above (the book's P 180 +VBAR, 90 -RBAR, 0 -VBAR, 270 +RBAR).  The quarter turn is
        flown at the DAP's vernier rate, 0.19 deg/s (f8: the error fell 28 deg in 446 s), which takes 474 s,
        62 deg of the circle, so it is started FA_P_LEAD deg of the circle after the crossing -- the turn then
        straddles the quadrant and the bay stays within ~15 deg of the ISS (the book's +-15 deg vertical on the
        centreline camera, [9A] 1).  f8 changed P at the quadrant's end (53 deg after the crossing) and the bay
        was 22 to 53 deg off for the whole revolution."""
        if FLY81:
            # STS-81: the Flight Plan steps the pitch 90, 180, 270, 0 ~6.5 min (51 deg of the circle) after the crossings from the +R-bar start.  In this
            # simulator's UNIV PTG the P is a fixed attitude (the bay's direction in the LVLH plane is P - 90, measured from the radial down toward +V), and
            # the Flight Plan's numbers, as first used, turned the Orbiter belly-up to Mir (-Z 173 deg off, the owner's run of 2026-11-28; fa6 confirmed it:
            # the bay swings 0 -> 171 deg after P 180).  What keeps the bay on Mir (the mission's undock attitude P 270 holds it on Mir through the
            # departure) is P = 270 + theta: 270 at the +R-bar start, then 0, 90, 180 -- the Flight Plan's sequence shifted by 180 deg.  theta is the
            # circle's angle from the +R-bar toward the +V-bar.
            th = math.degrees(math.atan2(x, z)) if th_deg is None else th_deg      # th_deg: the nominal schedule's angle before the circle starts (the radial climb leaves the geometric angle at 0)
            # The quarter turn runs at the DAP's 0.130 deg/s, 11.5 min -- the whole quadrant -- so commanded at the crossing it keeps in step with Mir (fa7,
            # commanded 51 deg later as the Flight Plan has it, held the bay a steady 60-73 deg off, never catching up).
            # fa8, commanded AT the crossings: the bay 1-24 deg off Mir (mean 9-14), and the owner's run had it 20+ for minutes -- the overhead windows (53 deg
            # wide, their sight line 5 deg aft of -Z) lose Mir beyond ~21 deg.  The lag is the turn's start (the DAP keying and the settle, ~100 s at 0.13 deg/s),
            # so each step is sent FA_P_LEAD_S seconds ahead (th_lead: the actual angle and rate).
            if FA_P_STEP > 0.0:
                return int(round(270.0 + FA_P_STEP * round(th / FA_P_STEP))) % 360     # the pitch follows the circle angle (P 270 at the +R-bar, +1 deg a degree of circle)
            return (90 * int((th % 360.0) // 90.0)) % 360        # th_deg already carries the lead (th_lead)
        ang = (math.degrees(math.atan2(-z, -x)) - FA_P_LEAD) % 360.0   # the ISS's direction from the Orbiter, +x toward +z(down), less the lead
        want = {180: 180.0, 90: 90.0, 0: 0.0, 270: 270.0}
        def dist(p):
            d = abs((ang - want[p] + 180.0) % 360.0 - 180.0)
            return d
        best = min(want, key=dist)
        if getattr(self, "_p90_at_done", False):
            return 90                   # the settled P 90 stays: no further stepping before the burn
        if os.environ.get("UNDOCK_FA_NO_P90") and best == 90 and current is not None:
            return current              # the burn is done "in +Vbar attitude" ([9A] 7): the next quarter turn (P 90) is commanded AFTER SEP1, not during the last leg
        if current is not None and current in want and dist(current) <= dist(best) + 2.0:
            return current
        return best

    def p_cont(self, s, p_now):
        """The ISS fly-around's UNIV PTG P as a continuous pitch (TD 165 p 4-22), in ISS_P_STEP-degree steps: P is the direction of the ISS from the Orbiter in the
        LVLH x-z plane (180 ISS behind, 90 below, 0 ahead, 270 above, as p_for's quadrants), predicted ISS_P_LEAD_S ahead from the state's own rates."""
        if getattr(self, "_p90_at_done", False):
            return 90
        x, z, vx, vz = float(s[0]), float(s[2]), float(s[3]), float(s[5])
        r2 = max(x * x + z * z, 1.0e4)
        ang = math.degrees(math.atan2(-z, -x)) + math.degrees((x * vz - z * vx) / r2) * ISS_P_LEAD_S
        return int(round(ang / ISS_P_STEP) * ISS_P_STEP) % 360

    def p90_at(self, p_now):
        """UNDOCK_P90_T=s: the final quarter turn (P 90, -RBAR) commanded exactly s seconds before SEP1's TIG ([9A] 6 'prior to +Vbar crossing'; [8C] burns +X up in the P 90 attitude),
        so it is settled by the burn at any rate; used with UNDOCK_FA_NO_P90.  Returns the P now in force."""
        t = float(os.environ.get("UNDOCK_P90_T", "0"))
        if t > 0 and not getattr(self, "_p90_at_done", False) and self.truth()["gmt"] >= RR.T["SEP1"] - t:
            self._p90_at_done = True
            self.set_p(90, "fa-p90-at")
            self.say("FLYAROUND: P 90 commanded at TIG -%.0f s" % (RR.T["SEP1"] - self.truth()["gmt"]))
            return 90
        return p_now

    def set_p(self, p, name):
        """UNIV PTG: BODY VECT 5 at pitch P, TRK."""
        self.do(name, "+1     keys RESUME\n"
                      "+3     keys ITEM 1 5 + %s EXEC\n"
                      "+3     keys ITEM 1 9 EXEC\n" % sp(p), 4)
        self.say("UNIV PTG: TGT ID 2, BODY VECT 5, P %d" % p)

    def lvlh_pulses(self, dv, label, nmax=12):
        """dv (ft/s, LVLH) as aft-THC pulses along the body axes (the learned pulse size each)."""
        if pilotmode.is_manual():
            self.manual_watch(label, dv, "make this change with aft-THC pulses")
            return [0, 0, 0]
        axes, q = self.body_axes_lvlh()
        return D.thc_pulses_aft(self, list(dv), axes, q, label, nmax=nmax)

    def dap_both(self, buttons, name):
        """The DAP buttons on both panels, C3 (forward) and A6U (aft): the aft THC takes its translation mode
        from A6U, the forward from C3, and the aft station's burns were not moving the Orbiter with C3 alone."""
        lines = ""
        for i, b in enumerate(buttons):
            lines += "+%d     dap c3 %s\n+0.5   dap a6u %s\n" % (1 if i == 0 else 2, b, b)
        self.play(lines, name)
        self.script_done(name, 90)
        self.wait_sim(2)

    def thc_burn(self, dv, label, tig=None, fixed_hold=None, trim_lvlh=None):
        """A THC burn of dv (ft/s, LVLH) flown as continuous holds on the aft THC, DAP A/AUTO/PRI, TRANS
        NORM: each body axis held for its share of the time (the acceleration seeded from the MC burns,
        scaled to this Orbiter's mass), checked against the truth's relative rates and finished with one
        correcting hold.  Returns the delta-V got (ft/s, LVLH).
        fixed_hold: one +X hold of exactly this many seconds, no sizing and no correction passes (SEP1 as flown: the Mission
        Report's 6.48 s of L1A+R1A).
        tig: the GMT the first hold starts at.  The DAP keying takes ~25 s of simulated time, so the caller
        starts the burn that long before TIG; without tig the keying comes first and the burn after it
        (f8: SEP1 started 26 s after its TIG)."""
        dv = np.array(dv, float)
        self.dap_both(("a", "inrtl" if getattr(self, "_rhc", None) and self._rhc["on"] else "auto", "pri", "x_norm", "y_norm", "z_norm"), label + "-norm")
        self._burn_tick()
        if tig is not None:
            if self.truth()["gmt"] > tig + 2.0:
                self.say("%s: the DAP keying ran %.0f s past TIG" % (label, self.truth()["gmt"] - tig))
            self.wait_gmt(tig)
        s0 = self.lvlh_state()
        want = dv.copy()
        mass_scale = 120.7 / 97.4
        manual = pilotmode.is_manual()
        if manual:                                  # a person flies the burn (the DAP keying and the wait for TIG above stay the program's)
            self.manual_watch(label, dv, "fly this burn with the aft THC" + ("" if fixed_hold is None else " (as flown: +X for %.2f s)" % fixed_hold))
        for attempt in range(0 if manual else 3):
            axes, q = self.body_axes_lvlh()
            m = [float(sum(want[k] * axes[k][i] for k in range(3))) for i in range(3)]
            b = ins.to_body(ins.qmat(q), m)
            lines, gap, plan = [], 0.0, []
            for k, ax in enumerate("xyz"):
                if abs(b[k]) < 0.04:
                    continue
                key = ("+" if b[k] > 0 else "-") + ax
                acc = (getattr(self, "thc_acc", None) or {}).get(key) or R.THC_ACC_SEED[key] * mass_scale
                hold = min(max(abs(b[k]) / acc * (0.85 if attempt == 0 else 1.0), 0.1), 20.0)
                st_ax, pos = D.AFT_STICK[ax]
                neg = "+" if pos == "-" else "-"
                stick = (pos if b[k] > 0 else neg) + st_ax
                lines.append("+%.2f   thc aft %s %.2f" % (gap, stick, hold))
                plan.append("%s %.2f s" % (key.upper(), hold))
                gap = hold + 0.3
            if fixed_hold is not None:
                st_ax, pos = D.AFT_STICK["x"]
                lines, gap, plan = ["+0.00   thc aft %s %.2f" % (pos + st_ax, fixed_hold)], fixed_hold + 0.3, ["+X %.2f s (as flown)" % fixed_hold]
                if trim_lvlh is not None and abs(trim_lvlh) >= 0.04:      # the part of the solution the +X hold's cant does not give: a short hold on the body axis nearest the V-bar
                    mt = [float(sum(np.array([trim_lvlh, 0.0, 0.0])[kk] * axes[kk][i] for kk in range(3))) for i in range(3)]
                    bt = ins.to_body(ins.qmat(q), mt)
                    kz = max(range(1, 3), key=lambda i: abs(bt[i])) if abs(bt[2]) >= abs(bt[1]) else 1
                    axn = "xyz"[kz]
                    keyz = ("+" if bt[kz] > 0 else "-") + axn
                    accz = (getattr(self, "thc_acc", None) or {}).get(keyz) or R.THC_ACC_SEED[keyz] * mass_scale
                    holdz = min(max(abs(bt[kz]) / accz, 0.1), 3.0)
                    st_z, pos_z = D.AFT_STICK[axn]
                    neg_z = "+" if pos_z == "-" else "-"
                    lines.append("+%.2f   thc aft %s %.2f" % (gap, (pos_z if bt[kz] > 0 else neg_z) + st_z, holdz))
                    plan.append("%s %.2f s (trim %+.2f ft/s along the V-bar)" % (keyz.upper(), holdz, trim_lvlh))
                    gap = gap + holdz + 0.3
            if not lines:
                break
            self.say("%s: THC burn pass %d: want %+.2f %+.2f %+.2f ft/s (LVLH) = body %+.2f %+.2f %+.2f; holds %s"
                     % (label, attempt, *want, *b, ", ".join(plan)))
            name = "%s-hold-%d" % (label, attempt)
            self.play("\n".join(lines) + "\n", name)
            self.script_done(name, 120)
            self.thc_moved_check(label)
            self.wait_sim(gap + 1.0)
            self._burn_tick()
            s1 = self.lvlh_state()
            got = s1[3:] - s0[3:]
            # the rotating frame turns: xdot, zdot change by 2 n z... over the burn (a few s) -- negligible
            want = dv - got
            # a THC hold has a floor: the shortest (0.1 s) gives 0.12-0.17 ft/s, so a correction smaller than that
            # is not made -- it came out larger than the error it was for (f3, c1)
            if fixed_hold is not None or np.max(np.abs(want)) < 0.12:
                break
        got = self.lvlh_state()[3:] - s0[3:]
        self.say("%s: delta-V got %+.2f %+.2f %+.2f ft/s (|%.2f|), wanted %+.2f %+.2f %+.2f (|%.2f|)"
                 % (label, *got, np.linalg.norm(got), *dv, np.linalg.norm(dv)))
        after = os.environ.get("UNDOCK_FA_JETS") or ("vern" if SEP1_VERN and label.startswith("sep1") else (("pri" if label.startswith(("fa-", "sep1")) else "alt") if NO_VERN else "vern"))
        self.dap_both((after, "x_pulse", "y_pulse", "z_pulse"), label + "-after")      # UNDOCK_FA_JETS=pri: the book's loss-of-VRCS substitute for VERN(PRI) ([9A], [8C]; p. 1-4)
        self._burn_tick()
        return got

    def _burn_tick(self):
        """Between a burn's keying and passes: the fly-around's pitch schedule (a leg burn takes up to ~3 min, and a step falling due in it waited for the end:
        the bay lagged Mir by up to 26 deg, fa10)."""
        f = getattr(self, "_ptick", None)
        if f is not None:
            f()

    def truth_trim(self, label, t_next, aim, tol=0.06, passes=3):
        """After a burn, correct what the burn did NOT deliver: the burn's own error (the DAP's attitude jets in the hold, the hold's acceleration, PASS's VGO
        against the truth: 0.05-0.15 ft/s, 15 kft per ft/s over the next leg) is measured on the TRUTH -- the state now, flown to the aim at t_next -- and made up
        with THC pulses (the DAP's 0.1 ft/s PRI pulse), up to `passes` times, until the remaining solution is under `tol` ft/s.  The coasts themselves are ballistic
        to ~0.03 ft/s (the 3-point test, f75a/f76a), so this is where a burn's error enters.  UNDOCK_TRUTH_TRIM=1 turns it on (off by default until tested; the f80a run started with it on)."""
        if os.environ.get("UNDOCK_TRUTH_TRIM", "0") in ("0", ""):
            return
        self.do(label.lower() + "-ttrim-mode", "+1     dap c3 x_pulse\n+2     dap c3 y_pulse\n+2     dap c3 z_pulse\n", 2)
        for k in range(passes):
            s = self.lvlh_state()
            now = self.truth()["gmt"]
            if t_next == "coell":      # NSR: the coelliptic state -- no radial rate, and the along-track rate 1.5 n z that holds the height (no secular drift): f76a's NSR left 0.11 ft/s short and the height drifted 4,631 -> 4,041 ft by TPI (the flight's 4,524 -> 4,733)
                dv = np.array([1.5 * RR.N_ISS * s[2] - s[3], 0.0, -s[5]])
                tgt_txt = "the coelliptic state"
            else:
                dv = RR.targeted_dv(s, now, t_next, aim)
                tgt_txt = "the aim at GMT %.0f" % t_next
            mag = float(np.linalg.norm(dv))
            self.say("%s truth trim %d: the state at GMT %.0f needs %+.2f %+.2f %+.2f ft/s (|%.2f|) to reach %s" % (label, k, now, *dv, mag, tgt_txt))
            if mag < tol:
                break
            self.lvlh_pulses(tuple(dv), label.lower() + "-ttrim%d" % k, nmax=8)
            self.wait_sim(8)

    def gburn(self, name, tig_gmt, dv, lead=420.0, aim=None):
        """RE-RNDZ RCS BURN (+X, -X, Multi-axis) (CC 9-26) with MCC's solution: OPS 202 PRO, RCS SEL (ITEM 4),
        WT (ITEM 9), TIG (ITEM 10) and the EXT delta-Vs (ITEMs 19-21, LVLH) keyed, LOAD (22), TIMER (23); at
        TIG - 30 s DAP A/AUTO/PRI, TRANS NORM; at TIG the burn flown on the THC to null VGO (null_vgo, as the
        midcourses); then DAP ALT, TRANS PULSE, OPS 201 PRO and the -Z target track again.  Returns the
        delta-V the truth got (ft/s, LVLH)."""
        dv = [float(x) for x in dv]
        if self.truth()["gmt"] < tig_gmt - lead:
            self.wait_gmt(tig_gmt - lead)
        wt = self.orbiter_lb()
        d, h, m, sec = R.dhms_f(met_of_gmt(tig_gmt))
        self.say("== %s: RCS BURN, TIG GMT %.0f (MET %03d/%02d:%02d:%04.1f), %+.2f %+.2f %+.2f ft/s (|%.2f|), WT %d lb"
                 % (name, tig_gmt, d, h, m, sec, *dv, math.sqrt(sum(x * x for x in dv)), round(wt)))
        self.do(name.lower() + "-load",
                "+1     keys OPS 2 0 2 PRO\nwait crt 1 title 2021/ timeout 180\n"
                "+3     keys RESUME\nwait crt 1 title MNVR EXEC timeout 60\n"
                "+3     keys ITEM 4 EXEC\n"
                "+4     keys ITEM 9 + %s EXEC\n"
                "+4     keys ITEM 1 0 + %s + %s + %s + %s EXEC\n"
                "+4     keys ITEM 1 9 %s %s %s EXEC\n"
                "+3     keys ITEM 2 2 EXEC\n"
                "+4     keys ITEM 2 3 EXEC\n"
                % (sp(round(wt)), sp(d), sp(h), sp(m), " ".join("%.1f" % sec), R.keys_num(dv[0], "%.1f"),
                   R.keys_num(dv[1], "%.1f"), R.keys_num(dv[2], "%.1f")), 6, name + " loaded", timeout=400)
        mem = self.probe(name.lower() + "-loaded")
        if mem:
            self.say("%s LOADed, TIMER: VGO %+.2f %+.2f %+.2f ft/s (body)" % ((name,) + tuple(mem.svec(mem.A["VGO_BODY"]))))
        if self.truth()["gmt"] < tig_gmt - 30.0:
            self.wait_gmt(tig_gmt - 30.0)
        self.do(name.lower() + "-tig30", "+1     dap c3 a\n+2     dap c3 auto\n+2     dap c3 pri\n"
                                          "+2     dap c3 x_norm\n+2     dap c3 y_norm\n+2     dap c3 z_norm\n", 2)
        self.wait_gmt(tig_gmt)
        s0 = self.lvlh_state()
        self.say("%s: TIG, state x %.0f y %.0f z %.0f ft, rates %+.2f %+.2f %+.2f" % (name, *s0[:3], *s0[3:]))
        vgo = self.null_vgo(name.lower(), 6)
        self.wait_sim(5)
        if aim is not None:
            self.truth_trim(name, aim[0], aim[1])
        s1 = self.lvlh_state()
        got = s1[3:] - s0[3:]
        self.say("%s: the truth's delta-V %+.2f %+.2f %+.2f ft/s (LVLH, |%.2f|) against the %+.2f %+.2f %+.2f asked; VGO left %s"
                 % (name, *got, float(np.linalg.norm(got)), *dv,
                    ("%+.2f %+.2f %+.2f" % (vgo["x"], vgo["y"], vgo["z"])) if vgo else None))
        self.rr_burns = getattr(self, "rr_burns", {})
        self.rr_burns[name] = [float(x) for x in got]
        self.do(name.lower() + "-post", "+1     dap c3 alt\n+2     dap c3 x_pulse\n+2     dap c3 y_pulse\n+2     dap c3 z_pulse\n", 2)
        self.ops201_track(name.lower() + "-track", 300.0)
        return got

    def flyaround(self):
        """SEP/FLYAROUND [8A] to [9A]: from 150 ft to 650 ft ahead on the +V-bar by 04:20:00 (the Mission
        Report's fly-around pulse), the radial-up pulse that starts the half-orbit 2:1 ellipse about the ISS
        (rerndz.flyaround_dv), the UNIV PTG pitch stepped to keep the bay toward the ISS, ending just before
        SEP1.  The ISS is not in the Ku radar's lock at the end here, nor in the TCS."""
        if FLY81:
            return self.flyaround81()
        t_fa = RR.T["FA"]
        if DAP62 and os.environ.get("UNDOCK_DAP62_AT_FA"):    # a run that starts HERE (the undock capture's A9/B9 are the tape's generic ones)
            self.dap_to_62(9, self.DAP_PROX, "A9B9-fa")
        self.reselect_fwd_up_jets()
        self.deselect_fwd_jets()
        if NO_VERN:
            self.press_jets("alt", "fa-alt")          # [6A] 4: VERN(ALT) after the separation, ALT for it
        n = RR.N_ISS
        # 1. THE TRANSFER to 650 ft ahead on the +V-bar, arriving at T_FA: along-track speed on the V-bar costs
        #    height (zddot = -2 n xdot, ~500 ft in 20 min at 0.3 ft/s), so the burn is the CW one for the point
        #    (650, 0, 0), not a speed along x.
        self.uplink()
        self.wait_sim(5)
        s = self.lvlh_state()
        dt = t_fa - self.truth()["gmt"] - 30.0
        dv1 = RR.transfer_dv(RR.prop(s, 30.0), dt, (FA_RHO0, 0.0, 0.0))
        self.say("FLYAROUND: x %.0f z %.0f ft; the transfer to %.0f ft ahead at 04:20:00 (%.0f s): %+.2f %+.2f %+.2f ft/s"
                 % (s[0], s[2], FA_RHO0, dt, *dv1))
        self.thc_burn(tuple(dv1 - 0.0), "fa-transfer")
        # 2. THE MIDCOURSE halfway, if the transfer was off
        self.wait_gmt(t_fa - 0.5 * dt - 30.0)
        self.uplink()
        self.wait_sim(5)
        s = self.lvlh_state()
        dt2 = t_fa - self.truth()["gmt"] - 10.0
        dv2 = RR.transfer_dv(RR.prop(s, 10.0), dt2, (FA_RHO0, 0.0, 0.0))
        self.say("FLYAROUND: halfway, x %.0f z %.0f ft; the midcourse %+.2f %+.2f %+.2f ft/s" % (s[0], s[2], *dv2))
        if float(np.linalg.norm(dv2)) > 0.06:
            self.thc_burn(tuple(dv2), "fa-mc")
        if not os.environ.get("UNDOCK_ELLIPSE"):
            return self._circle(t_fa)
        # 3. THE FLY-AROUND: at 04:20:00 one burn that stops the transfer's rates and starts the half-orbit 2:1
        #    ellipse about the ISS (zdot = -n x/2, up) -- the Mission Report's +X pulse of L3A and R3A
        self.wait_gmt(t_fa - 40.0)
        self.uplink()
        self.wait_gmt(t_fa)
        for k in range(3):
            s = self.lvlh_state()
            dv = RR.flyaround_dv_state(s)
            self.say("FLYAROUND: at x %.0f y %.0f z %.0f ft, rates %+.2f %+.2f %+.2f; the fly-around burn %+.2f %+.2f %+.2f ft/s at GMT %.0f"
                     % (*s[:3], *s[3:], *dv, self.truth()["gmt"]))
            if float(np.linalg.norm(dv)) < 0.06 and k > 0:
                break
            self.thc_burn(tuple(dv), "fa-pulse%d" % k)
            self.wait_sim(5)
        self.uplink()
        s = self.lvlh_state()
        self.fa_s0, self.fa_t0 = s, self.truth()["gmt"]
        self.say("FLYAROUND: now x %.0f z %.0f ft, rates %+.3f %+.3f %+.3f ft/s; half an orbit on: %s"
                 % (s[0], s[2], *s[3:], np.round(RR.prop(s, math.pi / n)[:3], 0)))
        p_now = 180
        # the attitude, quarter by quarter, until SEP1 minus 90 s -- and the range kept: [9A] has the crew hold
        # 650 +- 50 ft with the THC all the way round, and the DAP's own maneuvers (the quarter turns, and the
        # verniers' small net force) take the Orbiter off the ellipse by ~0.8 ft/s over the half orbit.  Every
        # 4 minutes the state is brought back toward where the ellipse would have it at SEP1.
        # the centred ellipse itself, from T_FA: x = 650 cos(n t), z = -325 sin(n t) (the half orbit that ends
        # 650 ft behind on the -V-bar), not the one the state after the fly-around burn would fly -- that one is
        # as off as the burn was (-0.4 ft/s of xdot left in c1), and trimming to it kept the error
        t_end = RR.T["SEP1"] - 90.0
        a_end = n * (t_end - t_fa)
        s_end = np.array([650.0 * math.cos(a_end), 0.0, -325.0 * math.sin(a_end), 0.0, 0.0, 0.0])
        next_trim = self.truth()["gmt"] + 240.0
        while self.truth()["gmt"] < RR.T["SEP1"] - 90.0:
            s = self.lvlh_state()
            p_now = self.p90_at(p_now)
            p = self.p_for(s[0], s[2], p_now)
            if p != p_now:
                self.set_p(p, "fa-p%d" % p)
                p_now = p
                self.say("FLYAROUND: x %.0f z %.0f ft (range %.0f), P %d" % (s[0], s[2], math.sqrt(s[0] ** 2 + s[2] ** 2), p))
            if self.truth()["gmt"] >= next_trim and RR.T["SEP1"] - 90.0 - self.truth()["gmt"] > 420.0:
                s = self.lvlh_state()
                left = RR.T["SEP1"] - 90.0 - self.truth()["gmt"] - 20.0
                dv = RR.transfer_dv(RR.prop(s, 20.0), left, s_end[:3])
                a_now = n * (self.truth()["gmt"] - t_fa)
                ideal = np.array([650.0 * math.cos(a_now), 0.0, -325.0 * math.sin(a_now)])
                self.say("FLYAROUND: trim, x %.0f z %.0f (the ellipse x %.0f z %.0f); %+.2f %+.2f %+.2f ft/s"
                         % (s[0], s[2], ideal[0], ideal[2], *dv))
                if float(np.linalg.norm(dv)) > 0.05:
                    self.thc_burn(tuple(dv), "fa-trim")
                next_trim = self.truth()["gmt"] + 240.0
            self.wait_sim(20)
        s = self.lvlh_state()
        self.say("FLYAROUND done: x %.0f z %.0f ft, xdot %+.2f zdot %+.2f, range %.0f ft"
                 % (s[0], s[2], s[3], s[5], math.sqrt(s[0] ** 2 + s[2] ** 2)))

    def flyaround81(self):
        """STS-81's FLY-AROUND (Flight Plan JSC-48000-81 attitude timeline, PET 00:13 to 01:45 after the undock; Mission Report: +X separation
        020:04:02:00): a twice-orbital-rate circle about Mir in its orbital plane, from 475 ft on the +R-bar (Mir above the Orbiter), +V-bar,
        -R-bar, -V-bar and back to the +R-bar, TWO revolutions of 46 minutes (the attitude rate 0.130 deg/s = 2 n), the final separation on
        the +R-bar, the +X retro burn a minute after the last crossing.  The Orbiter tracks Mir with the UNIV PTG pitch stepped 90, 180,
        270, 0 at the quadrants (p_for: 90 below, 180 behind, 270 above, 0 ahead -- the Flight Plan's P 90 at the +R-bar start).

        The range is kept in the band 475 to 560 ft (the Flight Plan's initiation range and the flown ~560 ft of the Flight Day 9 record;
        the owner's rule: stay within it, do not spend propellant matching 475): each of the 12 legs per revolution is a CW transfer to
        the circle's angle at the leg's end, and the radius of that waypoint is the one in the band for which the burn is smallest and
        the free path in between stays in the band.  Mir's attitude is not changed to the inertial orientation (it holds the LVLH
        attitude of the targets file)."""
        fa = FLY81
        if DAP62 and os.environ.get("UNDOCK_DAP62_AT_FA"):
            self.dap_to_62(9, self.DAP_PROX, "A9B9-fa")
        self.reselect_fwd_up_jets()
        self.deselect_fwd_jets()
        tgt = self.feeds()[1]
        r_, v_ = np.array(tgt["r"], float), np.array(tgt["v"], float)
        n = float(np.linalg.norm(np.cross(r_, v_)) / np.dot(r_, r_))
        w = 2.0 * n
        lo, hi = float(fa["rho_min"]), float(fa["rho_max"])
        mg = float(fa.get("margin", 8.0))        # planned inside the band by this much: the burns and the DAP's own motion scatter ~10 ft
        revs, per = int(fa.get("revs", 2)), int(fa.get("legs_per_rev", 12))
        legs = revs * per
        t_end = SEPX[0] - float(fa.get("end_lead", 60.0))
        t_fa = t_end - revs * 2.0 * math.pi / w
        dl = (t_end - t_fa) / legs
        now = self.truth()["gmt"]
        self.say("FLYAROUND81: Mir's n %.6e rad/s (period %.1f min); %d revolutions of %.1f min from GMT %.0f to %.0f (the +X retro burn at %.0f); band %.0f-%.0f ft; now %.0f"
                 % (n, 2 * math.pi / n / 60.0, revs, 2 * math.pi / w / 60.0, t_fa, t_end, SEPX[0], lo, hi, now))
        if t_fa < now + 100.0:
            raise RuntimeError("FLYAROUND81: the fly-around is due to start at GMT %.0f, %.0f s from now -- too late for the transfer" % (t_fa, t_fa - now))
        # 1. THE TRANSFER from the backaway to 475 ft on the +R-bar, arriving at t_fa, where the first leg's burn is.  Each burn is given its TIG: the DAP keying
        #    takes ~30 s and the holds ~60 s, which an untimed burn left unaccounted (the first run arrived 80 s late and 115 ft high)
        t_arr = t_fa
        self.uplink()
        self.wait_sim(5)
        s = self.lvlh_state()
        tig = self.truth()["gmt"] + 40.0
        dv1 = RR.transfer_dv(RR.prop(s, 40.0, n), t_arr - tig, (0.0, 0.0, lo + mg), n)
        self.say("FLYAROUND81: x %.0f y %.0f z %.0f ft; the transfer to %.0f ft on the +R-bar (%.0f s): %+.2f %+.2f %+.2f ft/s"
                 % (*s[:3], lo + mg, t_arr - tig, *dv1))
        self.thc_burn(tuple(dv1), "fa81-transfer", tig=tig)
        self.uplink()                                 # the state-vector uplink and the Flight Plan's P 90 are done here, not just before the first leg
        self.set_p(270, "fa81-p270-0")                # (test 4: they delayed the first leg's burn by 81 s); the Orbiter is below Mir all the way up the R-bar: Mir above, P 270
        p_now = 270
        pn = [0]
        self._rhc = dict(on=False, dir=0, sign=1, e0=None, t0=None, checked=True, n=0)
        if FA_RHC > 0.0:
            for _ in range(24):                                  # the first maneuver to P 270 settles, then the DAP goes to INRTL / pitch DISC RATE and the bursts take over
                if abs(self.mir_pitch_err()) < 6.0:
                    break
                self.wait_sim(5)
            self.dap_both(("a", "inrtl", "pitch_disc"), "fa81-rhc-mode")
            self._rhc["on"] = True
            self.say("FLYAROUND81: pitch by RHC bursts, deadband %.1f deg, DAP INRTL, pitch DISC RATE" % FA_RHC)
        # UNDOCK_FA_LITERAL=1: the Flight Plan flown as written (FLT PLN/81/FIN Attitude Timeline p. 8-5): UNIV PTG TGT 2, BV 5, OM 180, P 90 / 180 / 270 / 0 / 90 / 180 / 270 at
        # MET 17:07, 17:25, 17:36, 17:48, 17:59, 18:11, 18:22 -- 13, 31, 42, 54, 65, 77 and 88 minutes after the undocking (MET 16:54) -- whatever that does to the bay.
        # fly_undock reads the mission file's flyaround "attitude": "flight_plan" (the Flight Plan as written, the documented STS-81 profile) or "bay_to_target" (the bay held
        # on Mir by P = 270 + the circle angle, th_lead -- a display choice, NOT flown); UNDOCK_FA_LITERAL=1/0 overrides it.
        mode_ = os.environ.get("UNDOCK_FA_LITERAL")
        lit = (mode_ == "1") if mode_ in ("0", "1") else (str(fa.get("attitude", "flight_plan")) == "flight_plan")
        lit_steps = [(UNDOCK_GMT + 60.0 * m, pp) for m, pp in ((13, 90), (31, 180), (42, 270), (54, 0), (65, 90), (77, 180), (88, 270))]

        def lit_p(gmt):
            cur = 270
            for t_, pp in lit_steps:
                if gmt >= t_:
                    cur = pp
            return cur

        def ptick():
            nonlocal p_now
            if FA_RHC > 0.0:
                self.rhc_control()
                return
            gmt_ = self.truth()["gmt"]
            s_ = self.lvlh_state()
            p_ = lit_p(gmt_) if lit else self.p_for(s_[0], s_[2], p_now, th_deg=self.th_lead(s_))
            if p_ != p_now:
                pn[0] += 1
                self.set_p(p_, "fa81-p%d-b%d" % (p_, pn[0]))
                p_now = p_
                self.say("FLYAROUND81: (in a burn) x %.0f z %.0f ft, P %d" % (s_[0], s_[2], p_))
        self._ptick = ptick
        self.wait_gmt(0.5 * (tig + t_arr) - 45.0)
        self.wait_sim(5)
        s = self.lvlh_state()
        tig = self.truth()["gmt"] + 40.0
        dv2 = RR.transfer_dv(RR.prop(s, 40.0, n), t_arr - tig, (0.0, 0.0, lo + mg), n)
        self.say("FLYAROUND81: halfway, x %.0f z %.0f ft; the midcourse %+.2f %+.2f %+.2f ft/s" % (s[0], s[2], *dv2))
        if float(np.linalg.norm(dv2)) > 0.06:
            self.thc_burn(tuple(dv2), "fa81-mc", tig=tig)
        rmin, rmax, used = 1e9, 0.0, 0.0
        keying = 45.0                                   # s from the start of a burn's DAP keying to its TIG (the keying ~30 s)
        for k in range(legs):
            # leg k: burn at TIG t_fa + k dl (the waypoint of the leg before), to the circle's point at t_fa + (k+1) dl -- every time absolute:
            # the first run planned each leg for a full dl from wherever the last burn ended, and slipped 54 s a leg (SEPX 1312 s late)
            tig = t_fa + k * dl
            while self.truth()["gmt"] < tig - keying - 1.0:
                s = self.lvlh_state()
                rg = math.hypot(s[0], s[2])
                rmin, rmax = min(rmin, rg), max(rmax, rg)
                gmt_ = self.truth()["gmt"]
                # Before the circle starts the Orbiter climbs the R-bar and its geometric angle stays 0, so the 15 deg advance fired at once and the turn to P 0 began
                # 4 minutes early with Mir still overhead (the owner's run of 2026-11-28: the bay 34 deg off).  Until t_fa the nominal schedule's angle is used.
                if FA_RHC > 0.0:
                    self.rhc_control()
                    self.wait_sim(10)
                    continue
                p = lit_p(self.truth()["gmt"]) if lit else self.p_for(s[0], s[2], p_now, th_deg=self.th_lead(s))
                if p != p_now:
                    self.set_p(p, "fa81-p%d-%d" % (p, k + 1))
                    p_now = p
                    self.say("FLYAROUND81: x %.0f z %.0f ft (range %.0f), P %d" % (s[0], s[2], rg, p))
                self.wait_sim(10)
            s = self.lvlh_state()
            lead = max(tig - self.truth()["gmt"], 1.0)
            th = w * (k + 1) * dl
            sk = RR.prop(s, lead, n)
            dtl = dl
            best = None
            slack = (-15.0, -10.0, -5.0, 0.0, 5.0, 10.0, 15.0) if k < legs - 2 and os.environ.get("UNDOCK_FA_SLACK") else (0.0,)     # UNDOCK_FA_SLACK=1: the old +-15 deg of angular slack per leg -- it swept Mir's line of sight at up to 0.27 deg/s (leg 1 to 15 deg, leg 2 to 75), which the 0.130 deg/s pitch cannot follow: fa17 bay-to-Mir mean 12 deg and 808 lb of RCS, against fa25 (every leg on the clock's point of the circle) mean 1.1 deg, never above 5 after the start, 646 lb      # the crossings may come a few minutes early or late (the Flight Plan's times are planned); the last two legs are on the schedule
            for dth in slack:
                for rho in np.arange(lo + mg, hi - mg + 0.1, 5.0):
                    thk = th + math.radians(dth)
                    tg = (rho * math.sin(thk), 0.0, rho * math.cos(thk))
                    dv = RR.transfer_dv(sk, dtl, tg, n)
                    s2 = RR.kick(sk, dv)
                    exc = 0.0
                    for tt in np.arange(10.0, dtl, 10.0):
                        pp = RR.prop(s2, tt, n)[:3]
                        rr = math.hypot(pp[0], pp[2])
                        exc = max(exc, lo + mg - rr, rr - (hi - mg))
                    score = float(np.linalg.norm(dv)) + 1.0 * max(exc, 0.0) + 0.002 * abs(dth)
                    if best is None or score < best[0]:
                        best = (score, rho, dv, exc, dth)
            _, rho, dv, exc, dth = best
            self.say("FLYAROUND81 leg %d/%d: at x %.0f y %.0f z %.0f ft (range %.0f), rates %+.2f %+.2f %+.2f; to %.0f ft at %.0f deg in %.0f s (path excursion %.0f ft): %+.2f %+.2f %+.2f ft/s"
                     % (k + 1, legs, *s[:3], math.hypot(s[0], s[2]), *s[3:], rho, (math.degrees(th) + dth) % 360.0, dtl, exc, *dv))
            if float(np.linalg.norm(dv)) > 0.05:
                self.thc_burn(tuple(dv), "fa81-leg%d" % (k + 1), tig=tig)
                used += float(np.linalg.norm(dv))
        while self.truth()["gmt"] < t_end - 2.0:
            s = self.lvlh_state()
            rg = math.hypot(s[0], s[2])
            rmin, rmax = min(rmin, rg), max(rmax, rg)
            self.wait_sim(10)
        self._ptick = None
        s = self.lvlh_state()
        self.say("FLYAROUND81 done: x %.0f z %.0f ft, range %.0f ft; range seen %.0f to %.0f ft; sum of leg burns %.2f ft/s (excluding the transfer)"
                 % (s[0], s[2], math.hypot(s[0], s[2]), rmin, rmax, used))

    def _circle(self, t_fa):
        """THE FLY-AROUND as [9A] and the History (JSC-63400 ch. 21, p. 150) have it: one full revolution of 650 ft
        (CG-CG, +-50) about the ISS from the +V-bar at 04:20:00 to the +V-bar at SEP1 (05:06:02, 2,762 s -- 1.98 n,
        so forced, not the free 2:1 ellipse): up first (-Rbar, -Vbar, +Rbar, +Vbar crossings, the bay toward the ISS
        by the quarter-turn P 180/90/0/270).  The first burn is the +X pulse (radial up, ~1.5 ft/s); then twelve
        CW legs of 230 s, each burned from the truth's state to the next point of the circle (~0.35 ft/s each,
        4 ft/s in all, the range held within ~15 ft by the geometry).  Ledger #316: the earlier half-orbit ellipse
        ended on the -V-bar, which put SEP2 3,200 ft from Figure 21.1's."""
        n, legs = RR.N_ISS, 12
        tf = RR.T["SEP1"] - t_fa
        w = 2.0 * math.pi / tf
        end = os.environ.get("UNDOCK_FA_END", "633,90")      # "x,z" ("" = the +V-bar crossing, the old behaviour): where on the circle SEP1 fires; Stuit's Fig 22/23 diamond is x 633 z +90 (the Orbiter is still 90 ft below the +V-bar), not the crossing
        if end:
            ex, ez = (float(c) for c in end.split(","))
            w = (math.atan2(-ez, ex) % (2.0 * math.pi)) / tf
        dl = tf / legs
        p0 = float(os.environ.get("UNDOCK_FA_P0_T", "90"))      # s before 04:20:00 that the first quarter turn is commanded: the turns run at the DAP's 0.130 deg/s (6-2) back to back, so the lap's
        p_now = 180                                             # last turn (the +Vbar attitude of [8C]) is only done at TIG +70 s if the first one starts at 04:20:00; 0 = the old behaviour
        if p0 > 0 and ISS_P_STEP <= 0.0:
            self.wait_gmt(t_fa - p0)
            self.set_p(90, "fa-p90-0")
            p_now = 90
        self.wait_gmt(t_fa - 40.0)
        self.uplink()
        self.wait_gmt(t_fa)
        for k in range(legs):
            s = self.lvlh_state()
            th = w * (k + 1) * dl
            rho = FA_RHO0 + (FA_RHO1 - FA_RHO0) * min(th / FA_OPEN, 1.0)
            tgt = (rho * math.cos(th), 0.0, -rho * math.sin(th))
            if end and k == legs - 1:
                tgt = (ex, 0.0, ez)
            lead = 10.0
            dv = RR.transfer_dv(RR.prop(s, lead), dl - lead, tgt)
            self.say("FLYAROUND leg %d/%d: at x %.0f y %.0f z %.0f ft (range %.0f), rates %+.2f %+.2f %+.2f; to x %.0f z %.0f in %.0f s: %+.2f %+.2f %+.2f ft/s"
                     % (k + 1, legs, *s[:3], math.sqrt(s[0] ** 2 + s[2] ** 2), *s[3:], tgt[0], tgt[2], dl - lead, *dv))
            t_end = t_fa + (k + 1) * dl
            if float(np.linalg.norm(dv)) > 0.05:
                self.thc_burn(tuple(dv), "fa-leg%d" % (k + 1))
            while self.truth()["gmt"] < t_end - (75.0 if k == legs - 1 else 25.0):      # the last leg: SEP1's keying (~25 s) is done by TIG
                s = self.lvlh_state()
                p_now = self.p90_at(p_now)
                p = self.p_cont(s, p_now) if ISS_P_STEP > 0.0 else self.p_for(s[0], s[2], p_now)
                if p != p_now:
                    off = self.mir_pitch_err()
                    self.set_p(p, "fa-p%d-%d" % (p, k + 1))
                    p_now = p
                    self.say("FLYAROUND: x %.0f z %.0f ft (range %.0f), P %d; the ISS was %+.1f deg off -Z in pitch (+ toward the nose)" % (s[0], s[2], math.sqrt(s[0] ** 2 + s[2] ** 2), p, off))
                self.wait_sim(15)
        s = self.lvlh_state()
        self.say("FLYAROUND done: x %.0f z %.0f ft, xdot %+.2f zdot %+.2f, range %.0f ft"
                 % (s[0], s[2], s[3], s[5], math.sqrt(s[0] ** 2 + s[2] ** 2)))

    # THE PROX OPS DAP CONFIGURATIONS A9 / B9, the RNDZ book's p. 6-2 ("ISS RNDZ OPS DAP CONFIGURATIONS"): the book has the crew config DAP A,B to A9,B9 at
    # the undock (-3:00) and they stay through SEP1 until SEP2 Preliminary's "Config DAP A, B to A7, B7".  THIS TAPE'S stored A9 / B9 are generic I-loads
    # (f41a read SPEC 20 at SEP1: A9 ROT RATE 0.2000, ATT DB 5.00, P/Y OPTION ALL, VERN ROT RATE 0.2000, ROT PLS 0.010; B9 ROT RATE 0.5000, VERN ROT PLS
    # 0.002 ... against 6-2's 0.130, 2.00, TAIL, 0.130, 0.050 / 0.130, 0.020), the same situation fly_rndz134.dap_config corrects for A7/B7.
    DAP_PROX = {
        "A": {10: 0.130, 11: 2.00, 12: 0.10, 13: 0.10, 14: 0.0, 15: "TAIL", 16: "TAIL", 17: 0.05,
              18: 0.10, 19: "TAIL", 20: 2, 21: 0.08, 22: 0.00,
              23: 0.130, 24: 1.00, 25: 0.020, 26: 0.050, 27: 0.0, 28: 0},
        "B": {30: 0.130, 31: 2.00, 32: 0.10, 33: 0.04, 34: 0.0, 35: "TAIL", 36: "TAIL", 37: 0.01,
              38: 0.10, 39: "TAIL", 40: 2, 41: 0.08, 42: 10.00,
              43: 0.130, 44: 1.00, 45: 0.020, 46: 0.020, 47: 0.0, 48: 0},
    }

    def dap_to_62(self, n, table, label):
        """Config DAP A,B to An,Bn with the stored configurations made p. 6-2's (DAP EDIT: DAP A/B - ITEM 3/4 +n, the edit column's items 50+row
        keyed, LOAD - ITEM 5; an option item cycles, so it is pressed until it reads right), then selected (ITEM 1/2 +n) and read back."""
        def mism(vals, side):
            bad = {}
            for i, want in table[side].items():
                got = vals.get(i)
                if isinstance(want, str) or got is None or isinstance(got, str):
                    if got != want:
                        bad[i] = (got, want)
                elif abs(got - want) > 0.0006:
                    bad[i] = (got, want)
            return bad
        page = self.spec20_page("dap62-%s-0" % label)
        sel, vals = R.parse_spec20(page)
        self.say("DAP CONFIG %s: SPEC 20 selected A%s B%s; stored A%d / B%d differ from 6-2 in: A %s | B %s" % (label, sel.get("A"), sel.get("B"), n, n,
                 sorted(mism(vals, "A")) if sel.get("A") == "%02d" % n else "(not selected)", sorted(mism(vals, "B")) if sel.get("B") == "%02d" % n else "(not selected)"))
        for side, item, edit, base in (("A", 1, 3, 10), ("B", 2, 4, 30)):
            # select the configuration so its values are on the page, copy it to the edit column
            self.play("+1     keys ITEM %d + %d EXEC\n+3     keys ITEM %d + %d EXEC\n" % (item, n, edit, n), "dap62-%s-%s-copy" % (label, side))
            self.script_done("dap62-%s-%s-copy" % (label, side), 120)
            self.wait_sim(5)
            page = self.spec20_page("dap62-%s-%s-pg" % (label, side))
            sel, vals = R.parse_spec20(page)
            bad = mism(vals, side)
            if not bad:
                self.say("DAP %s%d already 6-2's" % (side, n)); continue
            keys = ""
            for i, (got, want) in sorted(bad.items()):
                row = i - base
                if isinstance(want, str):
                    continue
                keys += "+3     keys ITEM %s %s EXEC\n" % (" ".join(str(50 + row)), R.keys_short(want, R.DAP_FMT[row]))
            if keys:
                self.play("+1" + keys[2:], "dap62-%s-%s-num" % (label, side))
                self.script_done("dap62-%s-%s-num" % (label, side), 300)
                self.wait_sim(6)
            # the option rows: the edit column's item cycles on each press, and the edit column shows the result before it is loaded
            # (items 50 + row), so the item is pressed until THAT reads right -- LOAD (ITEM 5) is keyed once for the whole edit column
            for i, (got, want) in sorted(bad.items()):
                if not isinstance(want, str):
                    continue
                row = i - base
                for k in range(4):
                    page = self.spec20_page("dap62-%s-%s-opt%d-%d" % (label, side, i, k))
                    sel, vals = R.parse_spec20(page)
                    if vals.get(50 + row) == want:
                        break
                    self.play("+1     keys ITEM %s EXEC\n" % " ".join(str(50 + row)), "dap62-%s-%s-opt%d-press%d" % (label, side, i, k))
                    self.script_done("dap62-%s-%s-opt%d-press%d" % (label, side, i, k), 120)
                    self.wait_sim(5)
            self.play("+1     keys ITEM 5 EXEC\n", "dap62-%s-%s-load" % (label, side))
            self.script_done("dap62-%s-%s-load" % (label, side), 120)
            self.wait_sim(5)
        # select the (now 6-2) configurations and read them back
        self.play("+1     keys ITEM 1 + %d EXEC\n+3     keys ITEM 2 + %d EXEC\n" % (n, n), "dap62-%s-sel" % label)
        self.script_done("dap62-%s-sel" % label, 120)
        self.wait_sim(6)
        page = self.spec20_page("dap62-%s-final" % label)
        sel, vals = R.parse_spec20(page)
        self.dump_screen("SPEC 20 DAP CONFIG after dap_to_62 (%s)" % label)
        bad = {s: mism(vals, s) for s in ("A", "B")}
        self.say("DAP CONFIG %s: SPEC 20 shows A%s B%s -- %s" % (label, sel.get("A"), sel.get("B"),
                 "every item as 6-2" if not (bad["A"] or bad["B"]) else "STILL DIFFERENT: %s" % bad))
        self.play("+1     keys RESUME\n", "dap62-%s-resume" % label)
        self.script_done("dap62-%s-resume" % label, 60)

    def sep1(self):
        """SEP1 BURN [8C]: 1.5 ft/s radially up (the jets' +X in the Mission Report), DAP TRANS NORM,
        THC, then A/AUTO/VERN, TRANS PULSE.  TIG 05:06:02 -- the first hold starts AT TIG (the keying is done
        before it).  The fly-around ends on its circle: the burn is the 1.5 ft/s on top of the circle's own rate
        at the +V-bar (rho w, up), so the legs' position-only aim leaves no short rate behind it (f8: the
        circle ended at 1.27 ft/s up against its 1.48, and SEP1 came 0.2 ft/s short of Figure 21.1's)."""
        tig = RR.T["SEP1"]
        if not getattr(self, "_ku_low_done", False):
            self._ku_low_done = True
            self.ku_switches("ku-output-low", radar_output="LOW")      # RADAR OUTPUT LOW at ~700 ft, thrown here in sequence (under the panel lock)
        if DAP62 and os.environ.get("UNDOCK_DAP62_AT_SEP1"):   # only for a run started AT SEP1: it delays the burn by ~8 min
            self.dap_to_62(9, self.DAP_PROX, "A9B9-sep1")
        if os.environ.get("UNDOCK_DAP_DUMP"):                       # read back the DAP configuration actually in effect (SPEC 20: the active A and B columns)
            pg = self.spec20_page("dap-spec20-sep1")
            self.dump_screen("SPEC 20 DAP CONFIG at SEP1 (A12/B12 in effect)")
        self.deselect_fwd_jets()          # a no-op if the fly-around already did it
        p90_lead = float(os.environ.get("UNDOCK_P90_LEAD", "0"))   # [9A] 6: "prior to +Vbar crossing ... P +90 (-RBAR)": the quarter turn commanded this many s BEFORE TIG (0: after the burn, as before)
        if p90_lead > 0:
            self.wait_gmt(tig - p90_lead)
            self.set_p(90, "sep1-p90-early")
        self.wait_gmt(tig - 70)
        s = self.lvlh_state()
        dt = tig - self.truth()["gmt"]
        st = RR.prop(s, dt)
        w = 2.0 * math.pi / (tig - RR.T["FA"])
        v_circ = (0.0, 0.0, -FA_RHO1 * w)
        trim = np.array([v_circ[0] - st[3], -st[4], v_circ[2] - st[5]])
        dv = trim + np.array([0.0, 0.0, -RR.PLAN["SEP1"]])
        if SEP1_JETS:
            # The burn AS FLOWN: the Mission Report's 6.48 s of L1A + R1A (vehdyn.c REF_FORCE sum 1713.6 lbf body +X, 302.2 lbf body +Z, ~96,900 kg)
            # is 1.672 ft/s radial up and 0.295 ft/s ahead (body +Z is away from the ISS at the burn), |1.70|; the 1.5 ft/s is the planned figure
            # (Stuit).  CW from the circle to Figure 21.1's SEP2 point needs 1.72 up (+0.13 ahead) -- sep1fit.py, ledger #316.  No circle trim.
            dv = np.array([0.295, 0.0, -1.672])
            if os.environ.get("UNDOCK_SEP1_DV"):      # "ahead,up" ft/s: the bisection / correction runs (f26)
                a_, u_ = (float(q) for q in os.environ["UNDOCK_SEP1_DV"].split(","))
                dv = np.array([a_, 0.0, -u_])
        self.say("SEP1: x %.0f z %.0f ft, xdot %+.2f zdot %+.2f at GMT %.0f; at TIG x %.0f z %.0f xdot %+.2f zdot %+.2f; the circle's rate "
                 "%+.2f up, trim %+.2f %+.2f %+.2f + the book's 1.5 = %+.2f %+.2f %+.2f ft/s"
                 % (s[0], s[2], s[3], s[5], self.truth()["gmt"], st[0], st[2], st[3], st[5], -v_circ[2], *trim, *dv))
        flown_hold = float(os.environ.get("UNDOCK_SEP1_HOLD", "6.48")) if SEP1_JETS else 0.0
        # SEP1 IS RECALCULATED LIKE EVERY OTHER BURN: from this run's own state at TIG, the burn that puts the Orbiter at the flown SEP2 position
        # (Stuit Fig 23: x -6009, z -2452 at 16:37:36) at SEP2's time.  The +X hold (L1A/R1A, 1.672 ft/s radial in 6.48 s) is scaled to the vertical part
        # of that solution; the ahead part is what the jets' cant and the attitude give (0.295 ft/s at 6.48 s).  UNDOCK_SEP1_TARGET="" restores the fixed
        # 6.48 s burn.  Flown pre-burn velocity differs from the circle's (f68a: the flown SEP2 needs a post-SEP1 velocity of (+0.19,-2.83) ft/s from any of our SEP1 states, 0.25-0.3 ft/s less up than the fixed burn gives).
        tgt = os.environ.get("UNDOCK_SEP1_TARGET", "-6009,-2452")
        if tgt and SEP1_JETS and not os.environ.get("UNDOCK_SEP1_DV"):
            tx, tz = (float(q) for q in tgt.split(","))
            dv_t = RR.targeted_dv(st, tig, RR.T["SEP2"], (tx, 0.0, tz))
            scale = float(min(max(-dv_t[2] / 1.672, 0.5), 1.3))
            flown_hold = float(os.environ.get("UNDOCK_SEP1_HOLD", "6.48")) * scale
            self.say("SEP1 recalculated to hit the flown SEP2 point (%.0f, %.0f): dV %+.2f %+.2f %+.2f ft/s from the state at TIG; +X hold %.2f s (x%.3f of the 6.48 s burn)"
                     % (tx, tz, *dv_t, flown_hold, scale))
            dv = np.array([0.295 * scale, 0.0, -1.672 * scale])
        trim_ahead = None
        if tgt and SEP1_JETS and not os.environ.get("UNDOCK_SEP1_DV"):
            trim_ahead = float(dv_t[0]) - 0.295 * scale          # what the solution wants ahead less what the +X hold's cant gives
            if not os.environ.get("UNDOCK_SEP1_TRIM"):      # opt-in, untested: f75a hit the flown SEP2 within 62 ft without it
                trim_ahead = None
        got = self.thc_burn(tuple(dv), "sep1", tig=tig, fixed_hold=(flown_hold or None), trim_lvlh=trim_ahead)      # UNDOCK_SEP1_HOLD=0: the old sized holds + corrections
        if not float(os.environ.get("UNDOCK_P90_LEAD", "0")) > 0:
            self.set_p(90, "sep1-p90")        # [9A] 6: the next quarter turn (-RBAR), so the bay follows the ISS as the Orbiter climbs
        self.uplink()
        self.rr_burns = getattr(self, "rr_burns", {})
        self.rr_burns["SEP1"] = [float(x) for x in got]

    def sep2(self):
        """RE-RENDEZVOUS: the -Z axis target track [11A] after SEP1, the ground's SEP2 solution (rerndz:
        the direction for which NSR comes to 2.4 and TPI 3.4 ft/s), loaded and burned at 05:34:06."""
        self.wait_gmt(RR.T["SEP1"] + 240)
        a7_first = bool(os.environ.get("UNDOCK_A7_FIRST"))
        if DAP62 and a7_first:
            self.dap_config("[SEP2 Preliminary]")     # the old order: A7/B7 BEFORE the track maneuver
        self.uplink()                     # MCC UPLINK ORB SV, TGT SV
        self.wait_sim(10)
        if SEP1_VERN:
            self.TRACK_KEYS = self.TRACK_KEYS.replace("dap c3 alt", "dap c3 vern")
        # [11A]: "When maneuver to -Z axis TGT TRK complete, Config DAP A, B to A7, B7": the track maneuver is made at A9/B9's 0.130 deg/s; A7's vernier rate is
        # 0.0160 deg/s, and with A7 first the maneuver crawled (and the driver's "stopped turning" test called it complete 39 deg off the ISS: at SEP2 TIG
        # the -Z axis was 19-31 deg from the ISS in f68a/f70a/f75a; the flight's attitude fits the track to within ~+-10 deg)
        self.track_still_max_deg = 8.0
        self.ops201_track("sep2-track", 1200.0)
        if DAP62 and not a7_first:
            self.dap_config("[SEP2 Preliminary]")
        if SEP1_VERN:
            del self.TRACK_KEYS
        self.wait_gmt(RR.T["SEP2"] - 420)
        s = self.lvlh_state()
        self.say("SEP2: state x %.0f y %.0f z %.0f ft, xdot %+.2f ydot %+.2f zdot %+.2f; range %.0f ft"
                 % (*s[:3], *s[3:], np.linalg.norm(s[:3])))
        s2 = RR.prop(s, RR.T["SEP2"] - self.truth()["gmt"])
        ref = RR.ref()
        if FLOWN:
            d2 = np.array(RR.FLOWN_SEP2)
            ref = dict(ref, nh2_pos=np.zeros(3))
        else:
            d2 = RR.targeted_dv(s2, RR.T["SEP2"], RR.T["NH2"], ref["nh2_pos"])
        nominal = ref["sep2"]
        self.say("SEP2: the ground's solution %+.2f %+.2f %+.2f ft/s (LVLH, |%.2f|), aimed at the reference NH2 point x %.0f z %.0f ft; "
                 "the nominal chain's is %+.2f %+.2f %+.2f"
                 % (*d2, float(np.linalg.norm(d2)), ref["nh2_pos"][0], ref["nh2_pos"][2], *nominal))
        self.rr_plan = dict(SEP2=list(d2))
        self.gburn("SEP2", RR.T["SEP2"], d2, aim=(RR.T["NH2"], tuple(float(c) for c in ref["nh2_pos"])))
        self.restore_fwd_jets()


    # ------------------------------------------------------------------------------------------------
    # THE STORRM RE-RENDEZVOUS (Rendezvous book pp. 1-10, 1-11, 2-11 to 2-20; Mission Report FD15)
    # ------------------------------------------------------------------------------------------------
    def rr_uplink_track(self, name, before_tig):
        """MCC UPLINK ORB SV, TGT SV and the -Z axis target track [11A], some minutes before a burn."""
        self.wait_gmt(before_tig - 900)
        self.uplink()
        self.wait_sim(10)
        self.ops201_track(name + "-track", 300.0)

    def nh2(self):
        """NH2 (2.0 ft/s, 06:39:38): the ground's solution from the truth at the burn's time."""
        self.rr_uplink_track("nh2", RR.T["NH2"])
        self.wait_gmt(RR.T["NH2"] - 450)
        s = self.lvlh_state()
        s_t = RR.prop(s, RR.T["NH2"] - self.truth()["gmt"])
        if FLOWN:
            ref = dict(nsr_pos=np.array(RR.NSR_POINT))
            dv = np.array(RR.FLOWN_NH2)
        elif FLOWN_BURNS:
            ref = RR.ref()
            dv = np.array(RR.FLOWN_NH2)
            if os.environ.get("UNDOCK_NH2_X"):
                dv[0] = float(os.environ["UNDOCK_NH2_X"])      # the experiment: a larger NH2 than the flown -1.8 ft/s
        else:
            ref = RR.ref()
            dv = RR.targeted_dv(s_t, RR.T["NH2"], RR.T["NSR"], ref["nsr_pos"])
        rep = RR.chain(RR.kick(s_t, dv), RR.T["NH2"])
        rep["z_nsr"] = float(ref["nsr_pos"][2])
        self.say("NH2: state x %.0f z %.0f ft; at TIG x %.0f z %.0f; solution %+.2f %+.2f %+.2f ft/s (|%.2f|, the book 2.0), aimed at the "
                 "reference NSR point x %.0f z %.0f; predicted NSR %.2f TPI %.2f ft/s, range at TPI %.0f ft"
                 % (s[0], s[2], s_t[0], s_t[2], *dv, float(np.linalg.norm(dv)), ref["nsr_pos"][0], ref["nsr_pos"][2],
                    rep["NSR"], rep["TPI"], rep["range_tpi"]))
        self.rr_plan = getattr(self, "rr_plan", {})
        self.rr_plan["z_nsr"] = rep["z_nsr"]
        json.dump({"z_nsr": rep["z_nsr"]}, open(os.path.join(self.a.logs, "rr-plan.json"), "w"))
        self.gburn("NH2", RR.T["NH2"], dv, aim=(RR.T["NSR"], tuple(float(c) for c in ref["nsr_pos"])))

    def _z_nsr(self):
        try:
            return json.load(open(os.path.join(self.a.logs, "rr-plan.json")))["z_nsr"]
        except (OSError, ValueError, KeyError):
            return 4260.0

    def mc5(self):
        """MC5 (planned 0.0 ft/s, 06:59:08; flown 1.6 s of multi-axis jets): the correction that leaves the
        Orbiter at NH2's height with no radial rate when NSR comes; skipped under 0.1 ft/s."""
        self.wait_gmt(RR.T["MC5"] - 600)
        s = self.lvlh_state()
        s_t = RR.prop(s, RR.T["MC5"] - self.truth()["gmt"])
        if FLOWN:
            dv = RR.targeted_dv(s_t, RR.T["MC5"], RR.T["NSR"], RR.NSR_POINT)       # on-board Lambert to the NSR point
        elif FLOWN_BURNS:
            dv = np.array((0.1, 0.0, 0.5))      # the flown MC5 solution (History ch. 21 p. 154)
        else:
            dv = RR.mc5_dv(s_t, self._z_nsr())
        mag = float(np.linalg.norm(dv))
        self.say("MC5: at TIG x %.0f z %.0f ft; the correction %+.2f %+.2f %+.2f ft/s (|%.2f|)" % (s_t[0], s_t[2], *dv, mag))
        if mag < 0.1:
            self.say("MC5: under 0.1 ft/s -- no burn (the book plans 0.0)")
            return
        self.gburn("MC5", RR.T["MC5"], dv)

    def nsr(self):
        """NSR (2.4 ft/s, 07:24:08): the coelliptic burn, horizontal, at the apsis."""
        self.wait_gmt(RR.T["NSR"] - 900)
        self.uplink()
        self.wait_sim(10)
        s = self.lvlh_state()
        s_t = RR.prop(s, RR.T["NSR"] - self.truth()["gmt"])
        dv = RR.coelliptic_dv(s_t)
        self.say("NSR: at TIG x %.0f y %.0f z %.0f ft, rates %+.2f %+.2f %+.2f; the coelliptic burn %+.2f %+.2f %+.2f ft/s (|%.2f|)"
                 % (*s_t[:3], *s_t[3:], *dv, float(np.linalg.norm(dv))))
        self.gburn("NSR", RR.T["NSR"], dv, aim=("coell", None))

    def tpi_shift(self):
        """Seconds TPI slipped from the Mission Report's time (the book's TPI is Lambert-targeted on the 42 deg elevation
        angle with no TIG slip limit; the flown TIGs were 33 s early); TDA and SEP3 follow it (+15 min, +26:51)."""
        if hasattr(self, "_tpi_shift"):
            return self._tpi_shift
        try:
            return float(json.load(open(os.path.join(self.a.logs, "rr-plan.json"))).get("tpi_shift", 0.0))
        except (OSError, ValueError):
            return 0.0

    def tpi(self):
        """TPI (3.4 ft/s, 07:57:34, ~6,860 ft): the onboard targeted burn to the TDA point, 1,000 ft below and 333 ft
        behind the ISS, 26:51 later -- at the instant the ISS's elevation from the Orbiter's local horizontal reaches
        42 deg (the book's elevation-angle option, History ch. 21 p. 150), as the crew would load the TIG: predicted
        from the state 15 minutes ahead, within 10 minutes of the Mission Report's time either way, else its time.
        UNDOCK_TPI_FIXED=1: the fixed time (f1-f8)."""
        self.wait_gmt(RR.T["TPI"] - 900)
        self.uplink()
        self.wait_sim(10)
        s = self.lvlh_state()
        now = self.truth()["gmt"]
        tig = RR.T["TPI"]
        if not os.environ.get("UNDOCK_TPI_FIXED"):
            for tt in np.arange(RR.T["TPI"] - 300.0, RR.T["TPI"] + 600.0, 2.0):
                q = RR.prop(s, tt - now)
                if math.degrees(math.atan2(q[2], -q[0])) >= 42.0:
                    tig = float(tt)
                    break
        s_t = RR.prop(s, tig - now)
        dv = RR.transfer_dv(s_t, RR.T["TDA"] - RR.T["TPI"], RR.TDA_POINT)
        self._tpi_shift = tig - RR.T["TPI"]
        try:
            plan = json.load(open(os.path.join(self.a.logs, "rr-plan.json")))
        except (OSError, ValueError):
            plan = {}
        plan["tpi_shift"] = self._tpi_shift
        json.dump(plan, open(os.path.join(self.a.logs, "rr-plan.json"), "w"))
        self.say("TPI: elevation %.1f deg at the Mission Report's time; TIG %+.0f s from it (42 deg); at TIG x %.0f y %.0f z %.0f ft (range %.0f, the book ~6,860), "
                 "rates %+.2f %+.2f %+.2f; the burn %+.2f %+.2f %+.2f ft/s (|%.2f|)"
                 % (math.degrees(math.atan2(*(lambda q: (q[2], -q[0]))(RR.prop(s, RR.T["TPI"] - now)))), self._tpi_shift,
                    *s_t[:3], float(np.linalg.norm(s_t[:3])), *s_t[3:], *dv, float(np.linalg.norm(dv))))
        self.gburn("TPI", tig, dv, aim=(RR.T["TDA"], tuple(RR.TDA_POINT)))

    GATES = ((2000.0, -3.7), (1500.0, -2.9), (1000.0, -1.8), (600.0, 0.0))       # ft, the closing rate to brake to (ft/s)

    def tda(self):
        """The approach to TDA (08:24:25, ~1,050 ft): the braking gates (2000 ft to -3.7 ft/s, 1500 to -2.9, 1000
        to -1.8 and LOW Z, 600 to 0.0) acted on if the closing is faster; NORM Z again after 1000 ft going out."""
        gate_done = set()
        lowz = False
        while self.truth()["gmt"] < RR.T["TDA"] + self.tpi_shift() + 30:
            s = self.lvlh_state()
            rng = float(np.linalg.norm(s[:3]))
            rdot = float(np.dot(s[:3], s[3:]) / max(rng, 1.0))
            for g, rd in self.GATES:
                if rng <= g and g not in gate_done and rdot < 0:
                    gate_done.add(g)
                    self.say("TDA: braking gate %d ft: range %.0f, RDOT %+.2f ft/s (gate %+.1f)" % (g, rng, rdot, rd))
                    if g == 1000.0 and not lowz:
                        D.dap_modes(self, "a", True)
                        if NO_VERN:
                            self.press_jets("pri", "tda-pri")           # inside 2,000 ft: PRI for VERN
                        lowz = True
                    if rdot < rd:
                        u = s[:3] / rng
                        self.lvlh_pulses(tuple((rd - rdot) * -u), "tda-brake-%d" % g, nmax=20)
            self.wait_sim(10)
        s = self.lvlh_state()
        self.say("TDA: range %.0f ft (the book ~1,050), x %.0f z %.0f, GMT %.0f" % (float(np.linalg.norm(s[:3])), s[0], s[2], self.truth()["gmt"]))

    def sep3(self):
        """SEP3 (1.0 ft/s retrograde, 08:38:36, 15 min after TDA), DAP A, NORM Z, in the target track."""
        self.wait_gmt(RR.T["SEP3"] + self.tpi_shift() - 60)
        if lowz_on(self):
            D.dap_modes(self, "a", False)
            if NO_VERN:
                self.press_jets("alt", "sep3-alt")
        got = self.thc_burn(tuple(RR.sep3_dv()), "sep3", tig=RR.T["SEP3"] + self.tpi_shift())
        self.rr_burns = getattr(self, "rr_burns", {})
        self.rr_burns["SEP3"] = [float(x) for x in got]
        self.wait_sim(120)
        s = self.lvlh_state()
        self.say("SEP3 done: range %.0f ft, x %.0f z %.0f, GMT %.0f; burns got %s"
                 % (float(np.linalg.norm(s[:3])), s[0], s[2], self.truth()["gmt"], getattr(self, "rr_burns", {})))


def lowz_on(f):
    return bool(f.lamps().low_z_lit())


def main():
    R.Rendezvous = Undock
    if "--mission" in sys.argv:
        apply_mission_undock(sys.argv[sys.argv.index("--mission") + 1])
    # STS-81 (a fly-around, then the +X separation, no re-rendezvous): the fly-around comes BEFORE the separation burn
    order = ["SEPX", "FLYAROUND"] if not (FLY81 or ISS_FA) else ["FLYAROUND", "SEPX"]
    # the ISS flight without a re-rendezvous (STS-117): the two separation burns end it (SEPX = the radial burn, SEP2X = the final one)
    after = ["SEP2X"] if ISS_FA else ["SEP1", "SEP2", "NH2", "MC5", "NSR", "TPI", "TDA", "SEP3"]
    R.PHASES.extend(["START", "SEPCFG", "UNDOCK", *order, *after])      # after dock_autopilot's DOCK30, DOCK, STAY
    for a, v in (("--rhc", "both"), ("--station", "all"), ("--input", "virtual")):
        if a not in sys.argv:
            sys.argv += [a, v]
    R.main()


if __name__ == "__main__":
    main()
