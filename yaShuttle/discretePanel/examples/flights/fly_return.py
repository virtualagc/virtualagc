#!/usr/bin/env python3
"""STS-134 FD15 SEP3 to the wheels stopped at KSC (Phase 3 of the post-docking plan).

    fly_return.py --logs DIR --from COAST [--to LAND] --tape OI340700-v44boot-sts134-ksc6-rndz2.mmv
                  --targets .../sts134-targets-undock-0320.txt [--rate 3] [--crts 2]

THE COAST IS FLOWN (owner, 2026-10-24: from the SEP3 snapshot of an undocking run made without tricks, itself
without tricks, to the point where the deorbit preparations begin).  The 42 hours from SEP3 (150/08:38) to the
deorbit day are crossed by running the simulation at --rate, not by carrying the physics over the gap and booting
a fresh flight computer (undock_coast.py + make_return_start.py, the earlier path, still here for --from ORBIT
on such a capture).  COAST restores DIR/sts134r-sep3 and flies, by the Cooper shift reports and the Mission Report:
  150/09:10:19  DAP to LVLH for the end of the STORRM DTO: the water-dump attitude -ZLV +YVV (UNIV PTG TGT ID 2,
                BODY VECT 3, OM 310 -- the FD15 execution package's ORB ATT), DAP A/AUTO/VERN
  151/07:33:10  RAMBO-2: three +X firings of L1A and R1A (the Mission Report text: 10 s each; its table says 10.6)
  every 6 h     the ground's state-vector uplink (MCC UPLINK ORB SV); every 30 min a log line against the truth
  every 4 h     a capture, DIR/sts134r-coast-NN, from which --from COAST can be resumed with RETURN_COAST_FROM
NOT flown, and why (the blockers, not the effort; ledger entries): MAUI (150/11:43:18: four primary RCS firings
totalling 144 s over AMOS -- the direction and the split are in no document we have, and 144 s of two aft jets
would be 38 ft/s); the RCS hot-fire (151/03:30:57, all 38 jets: its procedure is not in the documents here);
the FCS checkout (151/02:24:36) and the water dumps (no model); FRCS logic/drivers OFF (150/11:50:46: no panel
control for them).  RETURN_COAST_END (default 152/01:29:03, the flown TIG - 4:00, where the Deorbit Prep checklist begins) is where the coast stops and ORBIT begins.

DEORBIT then targets the opportunity the Orbiter flew (orbit 248, landing 152/06:34:50) from the simulated
state, with TIG to EI the flown 34:03.

PHASES, fly_sts134's own, unchanged -- the Entry Checklist as that driver flies it:
  DEORBIT  the ground's targets for the first KSC 15 opportunity (deorbit_target.py from the ORBIT
           capture), single-G3 and OPS 301 at TIG-75, the DEORB MNVR targets, OPS 302, the burn, OPS 303
  ENTRY    OPS 304 at EI-5 and PASS flying to about TAEM
  LAND     TAEM, the approach and landing, the gear and the chute, the wheels stopped
The real deorbit burn was 152/05:29:03 (Mission Report); EI about 06:03, wheels stop 06:35:33.
Run with YAGPC_NAVAIDS=.../ksc-navaids.txt for the landing aids.
"""
import json
import math
import os
import sys
import time

import entry_iloads
import fly_sts134
nap = fly_sts134.nap
import fly_undock as U
import fly_rndz134 as R


def G(d, h, m, s=0.0):
    """A GMT of the 2011 year as the flight software counts it (seconds from day 0)."""
    return d * 86400.0 + h * 3600.0 + m * 60.0 + s


def gmt_arg(text, default):
    """RETURN_* environment: 'DDD/HH:MM[:SS]' -> GMT seconds."""
    t = os.environ.get(text)
    if not t:
        return default
    d, rest = t.split("/")
    parts = [float(x) for x in rest.split(":")] + [0.0, 0.0]
    return G(int(d), parts[0], parts[1], parts[2])


class Return(U.Undock):
    COAST_END = G(152, 1, 29, 3)        # TIG - 4:00 of the flown deorbit (152/05:29:03): "Begin NOMINAL DEORBIT PREP timeline at TIG-4 hr" (Deorbit Prep Rev Q, CONTINGENCY DELTAS)
    COAST_LOG_S = 1800.0
    COAST_UPLINK_S = 6 * 3600.0
    COAST_SNAP_S = 4 * 3600.0
    LVLH_KEYS = ("+3     keys ITEM 2 1 EXEC\n"
                 "+3     keys ITEM 8 + 2 EXEC\n"
                 "+3     keys ITEM 1 4 + 3 EXEC\n"
                 "+3     keys ITEM 1 7 + 3 1 0 EXEC\n"
                 "+3     dap c3 a\n"
                 "+2     dap c3 auto\n"
                 "+2     dap c3 vern\n"
                 "+3     keys ITEM 1 9 EXEC\n")
    # THE OPPORTUNITY THE ORBITER TOOK: orbit 248, KSC 15, wheels stopped 152/06:35:33, main gear 06:34:50 (Mission Report); TIG to EI
    # 34:03 (TIG 05:29:03, EI 06:03:06).  The pass is chosen by its closest approach to the runway nearest that landing; the burn is
    # then designed from the simulated state, the ground's way (deorbit_target.py), so TIG and the burn differ by the run's dispersion.
    # The target line is the one that reproduces the flown post-burn orbit (23.2 x 188.5 n.mi. above a 6,371 km sphere = 19.3 x 184.6 above the equatorial radius,
    # the reference deorbit_target.py prints -> EI gamma about -1.20 deg, not the -1.17 first read; STS-1's C1 gives -1.38 and
    # 394 ft/s where the flight burned 297), and EI is put at the flown 06:03:06 by the range from EI to the runway (REI solved, 4,438 n.mi.).
    # TFF 34.05 and gamma_t -0.96 (2026-11-05, ledger #328).  The flown burn is TIG 05:29:03.1, EI 06:03:06, so TIG to EI is 34:03, and the
    # same 34:03 appears in every ISS-era deorbit of JSC-37461 and its siblings (STS-121 35:54, -126 33:56, -129 35:30, -133 33:39,
    # -135 36:09) with a burn near the Hohmann dV.  A horizontal retrograde burn from a circular orbit at the ISS's height gets to EI in
    # 29.7 min; the long coast belongs to a burn pitched ~20-25 deg above the local horizon.  The earlier TFF 30.0 / gamma_t -1.14 was fitted
    # to the flown burn size and post-burn apsides alone, in the family of near-horizontal burns, and put TIG 05:33:05.7 (4 min late); the
    # flown TFF 34.05 with gamma_t -1.10 (deorb-1) costs 335 ft/s.  The pitched-up family at gamma_t -0.96 (achieved EI gamma -1.08) gives,
    # on this capture's orbit, TIG 05:29:02.5, 301.6 ft/s (flown 296.9-298.4), EI 06:03:06.0, REI 4,393 n.mi.  The post-burn apsides of the
    # impulsive design (188.3 x 32.1 n.mi. above the equatorial radius) are the state at TIG, not at the end of a 158 s burn, so they are not
    # comparable with the report's 188.5 x 23.2 to better than a few n.mi.; the reference of the report's heights is not documented.
    DEORBIT_ARGS = ["--tff", "34.05", "--gamma-ei", "-0.96", "--ei-gmt", "%.1f" % (152 * 86400.0 + 6 * 3600.0 + 3 * 60.0 + 6.0),
                    "--near-gmt", "%.1f" % (152 * 86400.0 + 6 * 3600.0 + 34 * 60.0 + 50.0)]
    RAMBO_PULSES = 3
    RAMBO_S = 10.0

    def start(self, resume=None):
        """RETURN_COAST_FROM=DIR: resume the coast from one of its own captures (sts134r-coast-NN).
        RETURN_RESUME_FROM=DIR: start from any capture, e.g. --from DEORBIT from sts134r-pre-ops301 (the ORBIT capture
        must still be in --logs: the ground's deorbit targets are made from it)."""
        # ONLY THE FIRST START: restart_from() (the OPS 3 I-load restart at sts134r-tig1) calls start() again, and
        # restoring the env var's capture there put the vehicle back at TIG-75 min (AB18, AB20, 2026-11-10)
        alt = None if getattr(self, "_started_once", False) else (os.environ.get("RETURN_COAST_FROM") or os.environ.get("RETURN_RESUME_FROM"))
        self._started_once = True
        # a capture taken in the deorbit sequence carries the ground's targets (fly_sts134.snapshot); the phases after
        # DEORBIT read them from --logs
        src = alt or resume
        tg = os.path.join(src, "deorbit-targets.json") if src else None
        dst = os.path.join(self.a.logs, "deorbit-targets.json")
        if tg and os.path.isfile(tg) and not os.path.isfile(dst):
            import shutil
            shutil.copy(tg, dst)
        return super().start(alt or resume)

    # --- the coast: SEP3 to the deorbit preparations, flown ---------------------------------------------------
    def coast_events(self):
        """(GMT, name, method): what the record has the crew do between SEP3 and the deorbit day that this
        simulation can fly.  See the module docstring for what it cannot."""
        return [(G(150, 9, 10, 19), "lvlh", self.ev_lvlh),
                (G(151, 7, 33, 10), "rambo", self.ev_rambo)]

    def ev_lvlh(self):
        """150/09:10:19 'DAP to LVLH at 150/09:10:19 GMT for conclusion of STORRM DTO' (FD15 shift report); the attitude
        is the execution package's -ZLV +YVV (UNIV PTG TGT ID 2, BODY VECT 3, OM 310).  The maneuver is flown on the
        primaries (A/AUTO/PRI, 0.2 deg/s: the verniers turn at 0.019 deg/s and would take an hour and a half for the
        ~110 deg), the verniers take over when the -Z axis is on the nadir (the truth's angle, since the maneuver is
        UNIV PTG's own), the hold the Orbiter keeps to the deorbit day."""
        self.play("+1     keys OPS 2 0 1 PRO\nwait crt 1 title 2011/ timeout 180\n" + self.LVLH_KEYS.replace("dap c3 vern", "dap c3 pri"), "coast-lvlh")
        self.script_done("coast-lvlh", 300)
        t0 = self.truth()["t"]
        still = 0
        err = None
        while self.truth()["t"] - t0 < 5400.0:
            nap(self, 10.0)
            tru = self.ears.snap()[0]
            if not tru:
                continue
            nadir = [-c / R.vnorm(tru["r"]) for c in tru["r"]]
            mz = [-c for c in R.body_axis(tru["q"], 2)]
            err = math.degrees(math.acos(max(-1.0, min(1.0, R.vdot(mz, nadir)))))
            if err < 2.0 and math.degrees(R.vnorm(tru["w"])) < 0.05 and self.truth()["t"] - t0 > 30:
                still += 1
                if still >= 3:
                    break
            else:
                still = 0
        self.press_jets("vern", "coast-lvlh-vern")
        self.say("COAST: the water-dump attitude (-ZLV +YVV): -Z axis %s deg from the nadir after %.0f s; DAP A/AUTO/VERN; DAP attitude error %s"
                 % ("%.2f" % err if err is not None else "?", self.truth()["t"] - t0, (self.compare() or {}).get("dap_att_err")))

    def ev_rambo(self):
        """151/07:33:10 RAMBO-2 'a set of three 10-sec +X firings using the L1A and R1A thrusters' (Mission Report
        FD16; its RCS table lists 10.6 s).  DAP A/AUTO/PRI for the firings, THC +X, then the verniers again."""
        self.press_jets("pri", "coast-rambo-pri")
        t0 = self.truth()["gmt"]
        lines = "".join("+%.1f   thc fwd +x %.1f\n" % (0.0 if i == 0 else 20.0 + self.RAMBO_S, self.RAMBO_S) for i in range(self.RAMBO_PULSES))
        self.play(lines, "coast-rambo")
        self.script_done("coast-rambo", 300)
        self.wait_sim(self.RAMBO_S + 5)
        self.press_jets("vern", "coast-rambo-vern")
        self.say("COAST: RAMBO-2, %d +X firings of %.0f s (L1A, R1A), GMT %.0f to %.0f" % (self.RAMBO_PULSES, self.RAMBO_S, t0, self.truth()["gmt"]))

    @staticmethod
    def gmt_str(g):
        d = int(g // 86400)
        r = g - d * 86400
        return "%03d/%02d:%02d:%02d" % (d, int(r // 3600), int(r % 3600 // 60), int(r % 60))

    def log_nav(self, why):
        c = self.compare() or {}
        tru = self.ears.snap()[0] or {}
        self.say("COAST %s: GMT %.0f (%s), PASS orbiter error %s ft, attitude vs the truth %s deg, DAP error %s, mass %.0f kg"
                 % (why, self.truth()["gmt"], self.gmt_str(self.truth()["gmt"]),
                    c.get("orb_err_ft"), c.get("pass_att_err_deg"), c.get("dap_att_err"), self.orbiter_lb() * 0.45359237))

    def coast(self):
        end = gmt_arg("RETURN_COAST_END", self.COAST_END)
        now = self.truth()["gmt"]
        events = sorted(e for e in self.coast_events() if e[0] > now - 1.0)
        next_log, next_up, next_snap = now + self.COAST_LOG_S, now + self.COAST_UPLINK_S, now + self.COAST_SNAP_S
        n_snap = 0
        self.say("COAST: from GMT %.0f to %.0f (%.1f h) at rate %.1f; events %s"
                 % (now, end, (end - now) / 3600.0, self.a.rate, [(e[1], round(e[0])) for e in events]))
        while True:
            nxt = min([end, next_log, next_up, next_snap] + [events[0][0]] if events else [end, next_log, next_up, next_snap])
            self.wait_gmt(nxt)
            now = self.truth()["gmt"]
            if events and now >= events[0][0] - 0.5:
                gmt, name, fn = events.pop(0)
                self.say("COAST: event %s (scheduled GMT %.0f, now %.0f)" % (name, gmt, now))
                fn()
                continue
            if now >= next_up:
                self.uplink()
                next_up += self.COAST_UPLINK_S
            if now >= next_snap:
                n_snap += 1
                self.snapshot("coast-%02d" % n_snap)
                next_snap += self.COAST_SNAP_S
            if now >= next_log:
                self.log_nav("check")
                next_log += self.COAST_LOG_S
            if now >= end - 0.5:
                break
        self.log_nav("end")

    def ready(self):
        """The overlaid capture itself (make_return_start.py); nothing to do."""

    def orbit(self):
        """MCC UPLINK ORB SV and the RNP epoch for the new orbit -- the fresh flight software's navigation state is
        the boot's, not the Orbiter's -- and the minutes for the filter to settle; then the capture, which is
        where DEORBIT starts.  (fly_sts134's ORBIT is one orbit of coasting, not needed here.)"""
        self.uplink()
        self.wait_sim(120)
        c = self.compare() or {}
        self.say("ORBIT: after the uplinks: PASS orbiter error %s ft, attitude vs the truth %s deg"
                 % (c.get("orb_err_ft"), c.get("pass_att_err_deg")))
        self.dump_screen("OPS 201 after the uplinks")

    def deorbit(self):
        """fly_sts134's DEORBIT, with the DAP set on BOTH panels first, then a check that the burn happened.

        The DAP: the maneuver to burn attitude never started in r2 (the DAP attitude error stayed -59 deg for the
        20 minutes before TIG): the script presses only C3's AUTO, and the DAP the fresh boot's panels leave is
        one the aft station's A6U also has a say in -- so A/AUTO/PRI on both.
        The check: the perigee of the truth's orbit under EI's altitude, without which a burn that never fired went
        on into ENTRY and LAND, which ran out of time 335 km up (c1/r1/r2, 2026-10-18)."""
        self.dap_both(("a", "auto", "pri"), "ret-dap")
        super().deorbit()
        self.check_burn()
        self.dump_screen("OPS 303 after the burn (the Mission Report has a forward RCS dump at TIG+15:56, 11.04 s)")

    def key_weight(self):
        """DEORB MNVR EXEC's WT (ITEM 9), then LOAD (22) and TIMER (23) again.  The page showed WT 0 at TIG-20 min on a
        fresh boot (r2, 2026-10-18) and PASS never started the maneuver; the ascent-run flows had the weight from the
        OMS 2 burn's display.  The crew's DEL PAD has it."""
        wt = self.orbiter_lb()
        self.say("DEORBIT: WT %d lb keyed (the display had 0)" % round(wt))
        self.play("+1     keys ITEM 9 + %s EXEC\n+4     keys ITEM 2 2 EXEC\n+4     keys ITEM 2 3 EXEC\n" % U.sp(round(wt)), "deorb-wt")
        self.script_done("deorb-wt", 120)
        self.wait_sim(6)

    def burn(self):
        """DEORBIT from the pre-mnvr capture (--from BURN): the sequence's tail, for iterating on the burn without the
        65 minutes before it."""
        t = json.load(open(os.path.join(self.a.logs, "deorbit-targets.json")))
        self.tgt = t
        tig = t["tig"]
        self.dap_both(("a", "auto", "pri"), "ret-dap2")
        self.key_weight()
        self.deorbit_hook("pre-mnvr-b")
        self.play(fly_sts134.DEORB_MNVR, "deorb-mnvr")
        self.script_done("deorb-mnvr", 120)
        self.deorbit_hook("post-mnvr")
        self.wait_gmt(tig - 15.0)
        self.play("+0     keys EXEC\n", "deorb-exec")
        self.say("crew: EXEC at TIG-15 s (TIG GMT %.1f)" % tig)
        self.wait_gmt(tig + 6 * 60.0)
        self.play("+1     keys OPS 3 0 3 PRO\nwait crt 1 title 3031/ timeout 120\n+3     keys ITEM 2 7 EXEC\n", "ops303")
        self.script_done("ops303", 180)
        self.say("crew: OPS 303, MNVR to EI attitude")
        self.check_burn()

    def ei(self):
        """The capture sts134r-ei (OPS 304 done, EI ahead) itself, taken inside ENTRY; nothing to do."""

    def eifly(self):
        """--from EIFLY: from sts134r-ei, EI to the TAEM interface, then LAND in the same run (run it with --to EIFLY, as
        EXEC is, since the stage is past LAND in the phase list)."""
        self.tgt = json.load(open(os.path.join(self.a.logs, "deorbit-targets.json")))
        self.pfd_on_crt2()
        self.entry_fly()
        self.snapshot("entry")
        self.say("== LAND")
        self.land()

    def tig1(self):
        """The capture sts134r-tig1 (TIG-60 s) itself, taken inside DEORBIT; nothing to do."""

    def exec(self):
        """--from EXEC: from sts134r-tig1, the burn (EXEC at TIG-15 s), OPS 303 and the maneuver to the EI attitude, then
        ENTRY and LAND in the same run (their captures are written as they would be from DEORBIT)."""
        t = json.load(open(os.path.join(self.a.logs, "deorbit-targets.json")))
        self.tgt = t
        tig = t["tig"]
        self.pfd_on_crt2()          # the capture has IDP 2 off (the DEORBIT phase never powers it), so no 8-ball on CRT 2
        self.wait_gmt(tig - 15.0)
        self.deorbit_hook("pre-exec")
        self.play("+0     keys EXEC\n", "deorb-exec")
        self.say("crew: EXEC at TIG-15 s (TIG GMT %.1f)" % tig)
        self.wait_gmt(tig + 6 * 60.0)
        self.play("+1     keys OPS 3 0 3 PRO\nwait crt 1 title 3031/ timeout 120\n+3     keys ITEM 2 7 EXEC\n", "ops303")
        self.script_done("ops303", 180)
        self.say("crew: OPS 303, MNVR to EI attitude")
        self.check_burn()
        self.snapshot("deorbit")
        self.say("== ENTRY")
        self.entry()
        self.snapshot("entry")
        self.say("== LAND")
        self.land()

    def check_burn(self):
        tru = self.ears.snap()[0]
        r, v = list(tru["r"]), list(tru["v"])
        rn = sum(x * x for x in r) ** 0.5
        mu = 3.986004418e14
        a = 1.0 / (2.0 / rn - sum(x * x for x in v) / mu)
        h = [r[1] * v[2] - r[2] * v[1], r[2] * v[0] - r[0] * v[2], r[0] * v[1] - r[1] * v[0]]
        e = max(0.0, 1.0 - sum(x * x for x in h) / (mu * a)) ** 0.5
        perigee_km = (a * (1.0 - e) - 6378137.0) / 1000.0
        self.say("DEORBIT: after the burn the truth's orbit is %.0f km x %.0f km (EI is at 122 km)"
                 % ((a * (1.0 + e) - 6378137.0) / 1000.0, perigee_km))
        if perigee_km > 110.0:
            raise SystemExit("fly_return: the deorbit burn did not happen (perigee %.0f km) -- stopping before ENTRY and LAND; "
                             "check the DAP (the attitude error), the forward RCS and the OMS" % perigee_km)

    def deorbit_hook(self, where):
        """The page and the DAP at the points of the sequence where the maneuver should start (r2: it never did)."""
        if where == "pre-ops301":
            # the last OPS 2 moment of the deorbit preparations: the request for OPS 301 is the next key.  RETURN_STOP_AT_OPS301=1
            # ends the run here (a tape without OPS 3, such as the OPS 2-only tier, cannot go on).
            self.snapshot("pre-ops301")
            if os.environ.get("RETURN_STOP_AT_OPS301"):
                self.say("DEORBIT: captured sts134r-pre-ops301 (TIG-75 min); stopping before the OPS 301 request")
                raise SystemExit(0)
            return
        if where == "post-ops301":
            # THE FLOWN ENTRY I-LOADS, live (ledger #306): OPS 3 is resident from here, and its generic I-loads are
            # written over in the running computers, with no restart.  (They were written into a capture and the
            # simulation started again from it, at TIG-105 s, which a viewer took for a crash -- owner, 2026-11-17.)
            if self.patch_memory(entry_iloads.request_text(), "entry I-loads") is None:
                # a yaGPC2 without the live patch: the old way, a capture patched and the simulation restarted ONCE, now
                self.snapshot("ops301")
                if entry_iloads.apply(os.path.join(self.a.logs, "sts134r-ops301"), self.say)[0]:
                    self.say("DEORBIT: the simulation restarts ONCE now, to take the flown entry I-loads; its windows close and "
                             "come back in about a minute")
                    self.restart_from("ops301")
                    self.pfd_up = False             # the restored capture has CRT 2 off
                    self.pfd_on_crt2()
            return
        if where == "pre-mnvr":
            self.snapshot("pre-mnvr")
            self.key_weight()
        self.wait_sim(4)
        self.dump_screen("deorbit %s" % where)
        c = self.compare() or {}
        self.say("DEORBIT %s: DAP attitude error %s, %s" % (where, c.get("dap_att_err"), c.get("dap_state")))
        if where == "post-mnvr":
            # the restore point for --from EXEC: the burn attitude held, TIG minutes off, EXEC not yet keyed.  A restart
            # costs the driver about 25 wall seconds before it can key anything (the sim runs on meanwhile): 75-100
            # sim seconds at rate 3, so a capture at TIG-60 s had EXEC go in after TIG and the burn start 37 s late
            # (P1, P2 of 2026-11-05, ledger #329).  Capture 45 wall seconds' worth of sim time earlier than that.
            lead = 60.0 + 45.0 * max(1.0, float(getattr(self.a, "rate", 1.0) or 1.0))
            self.wait_gmt(self.tgt["tig"] - lead)
            self.snapshot("tig1")
            self.say("DEORBIT: captured sts134r-tig1 at TIG-%.0f s (TIG GMT %.1f); --from EXEC resumes from it" % (lead, self.tgt["tig"]))
            # OPS 3 came from the volume's generic G3 during this phase; the flown entry I-loads go into the capture and the
            # run continues from it, as --from EXEC would (ledger #306)
            if entry_iloads.apply(os.path.join(self.a.logs, "sts134r-tig1"), self.say)[0]:
                # THE CAPTURE IS RIGHT NOW (a later --from EXEC resumes from it), BUT THE RUNNING COMPUTERS MAY HOLD A FEW OF THE GENERIC
                # VALUES AGAIN (OPS 3's own loads at the burn put two back: "2 written" here after post-ops301 had written 7), and the old
                # remedy, a restart from the capture, closed and re-placed every window in the middle of a run -- a recording ruined, the
                # windows straddling two monitors moved to wrong places (owner, 2026-12-15).  Write them live, as post-ops301 did;
                # restart only for an emulator that cannot (patch_memory -> None).
                if self.patch_memory(entry_iloads.request_text(), "entry I-loads at TIG-%.0f s" % lead) is None:
                    self.restart_from("tig1")       # an emulator without the live patch, or a run that began after post-ops301's
                    self.pfd_up = False
                    self.pfd_on_crt2()

    def __init__(self, a):
        # the arguments fly_sts134's own parser gives its phases and fly_rndz134's does not
        for k, v in (("g3_from_mm", False), ("abort", None), ("attach", False), ("incorporate_at_land", False),
                     ("land_time", float(os.environ.get("RETURN_LAND_TIME", "900"))), ("gps_auto_at_land", False)):
            if not hasattr(a, k):
                setattr(a, k, v)
        super().__init__(a)


# the capture each --from restores, where OPS 3 is already resident (MM 302 onward), so its G3 is never reloaded from the volume
OPS3_CAPTURES = {"EXEC": "tig1", "TIG1": "tig1", "BURN": "pre-mnvr", "ENTRY": "deorbit", "EIFLY": "ei", "LAND": "entry"}


def flown_entry_iloads():
    """Write STS-134's flown G3 entry I-loads into the capture --from restores (ledger #306), when that capture has OPS 3."""
    argv = sys.argv
    if "--from" not in argv or "--logs" not in argv:
        return
    cap = OPS3_CAPTURES.get(argv[argv.index("--from") + 1])
    if cap:
        entry_iloads.apply(os.path.join(os.path.expanduser(argv[argv.index("--logs") + 1]), "sts134r-" + cap))


def apply_mission_return(path):
    """--mission FILE's "return" block: the deorbit opportunity and the runway of another flight than STS-134's.
    "tff" (TIG to EI, min), "gamma_ei" (deg), "ei" and "landing" ('DDD/HH:MM:SS' GMT of EI and of the landing the
    opportunity is chosen by), "runway_slot" (the site file's, 1 KSC15, 2 KSC33) and "runway" ('15'/'33', the key
    at OPS 304); and U.apply_mission_undock for the undock block, which the coast's start shares."""
    m = json.load(open(path)).get("return")
    U.apply_mission_undock(path)
    if not m:
        return

    def g(t):
        d, rest = t.split("/")
        h, mi, sec = (rest.split(":") + ["0", "0"])[:3]
        return int(d) * 86400.0 + int(h) * 3600 + int(mi) * 60 + float(sec)
    args = ["--tff", str(m["tff"]), "--gamma-ei", str(m["gamma_ei"]), "--near-gmt", "%.1f" % g(m["landing"])]
    if "ei" in m:
        args += ["--ei-gmt", "%.1f" % g(m["ei"])]            # EI pinned to a time (STS-134's); else REI is the aim
    if "rei" in m:
        args += ["--rei", str(m["rei"])]
    if "runway_slot" in m:
        args += ["--runway", str(m["runway_slot"])]
    if "max_crossrange" in m:
        args += ["--max-crossrange", str(m["max_crossrange"])]       # the flown opportunity's crossrange may exceed the planner's 550 n.mi.
    Return.DEORBIT_ARGS = args
    if "runway" in m:
        os.environ["FLY_LANDING_RUNWAY"] = str(m["runway"])


def main():
    # THE LANDING AIDS (runways, MLS) are not optional: a run without them lands blind on PASS's own nav -- the same chain
    # that touched down at 191 kt / 1.2 ft/s with them floated to 127.6 kt / 12 ft/s without (AB21, AB22, 2026-11-10).
    # A caller's own YAGPC_NAVAIDS (another site) wins.
    navaids = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "yaGPC2", "tools", "sites",
                           "%s-navaids.txt" % (os.environ.get("FLY_LANDING_SITE", "").strip().lower() or "ksc"))
    if os.path.exists(navaids):
        os.environ.setdefault("YAGPC_NAVAIDS", os.path.normpath(navaids))
    # vehdyn's GROUND at the landing site's height (YAGPC_GROUND_ALT_FT, read once): without it the runway is at sea level in the truth while
    # PASS's table has it at 2,282 ft at Edwards, so PASS reads 2.3 kft low all the way down, flares 2.3 kft too early and stalls (STS-117's
    # first Edwards landing from the return chain, 2026-12-11; fly_sts134.main does this for its own flows)
    import fly_sts134 as _FS
    if _FS.land_site() and "YAGPC_GROUND_ALT_FT" not in os.environ:
        os.environ["YAGPC_GROUND_ALT_FT"] = "%g" % _FS.land_site()["alt"]
    R.Rendezvous = Return
    if "--mission" in sys.argv:
        apply_mission_return(sys.argv[sys.argv.index("--mission") + 1])
    flown_entry_iloads()
    setattr(Return, "pre-mnvr", lambda self: None)       # the capture --from BURN restores
    for ph in ("START", "SEPCFG", "UNDOCK", "FLYAROUND", "SEP1", "SEP2", "NH2", "MC5", "NSR", "TPI", "TDA", "SEP3",      # fly_undock's, so that COAST resumes from sts134r-sep3
               "COAST", "READY", "ORBIT", "DEORBIT", "ENTRY", "LAND", "EI", "EIFLY", "PRE-MNVR", "BURN", "TIG1", "EXEC"):
        if ph not in R.PHASES:
            R.PHASES.append(ph)
    for a, v in (("--rhc", "both"), ("--station", "all"), ("--input", "virtual")):
        if a not in sys.argv:
            sys.argv += [a, v]
    # THROUGH 100 FT, as the card flies it (dock_autopilot.py does this for its own runs): a mission file with "through_100" has the
    # V-bar closing go on through 100 ft without the stop and the 1-minute-plus HOLD the STS-81/134 runs made there
    if "--through-100" not in sys.argv and "--stop-at-100" not in sys.argv:
        _to = sys.argv[sys.argv.index("--to") + 1] if "--to" in sys.argv[:-1] else None
        # no --mission is STS-134 (STS134_CARD in fly_rndz134.py: the same card, no stop at 100 ft)
        _thru = (json.load(open(sys.argv[sys.argv.index("--mission") + 1])).get("through_100")
                 if "--mission" in sys.argv else True)
        if _thru and _to in (None, "DOCK30", "DOCK", "STAY"):
            sys.argv += ["--through-100"]
    R.main()


if __name__ == "__main__":
    main()
