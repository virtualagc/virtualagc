#!/usr/bin/env python3
"""STS-134's DEORBIT BURN FLOWN IN OPS 2, then nothing: the orbiter descends into the atmosphere, un-flown.

    fly_deorb_ops2.py <the arguments of the wizard's `landing` command, with  --to DEORBIT>

Starts from the same capture as the wizard's `landing` scenario (sts134r-pre-ops301, TIG-75 min, OPS 201, the payload bay doors
closed; sts134r-orbit beside it for the ground's targets) and does the same burn -- the ground's targets, TIG, the weight -- but
as an OPS 202 ORBIT MNVR EXEC burn with the ground's delta-V keyed as EXT DV (LVLH, from deorbit_target.py): both OMS, LOAD, TIMER,
MNVR, EXEC at TIG-15 s.  There is NO transition to OPS 3: no OPS 301, no entry I-loads, no OPS 303, no entry guidance, no landing.
After the cutoff there are no scripted actions of any kind (FLY_DEORB2_FREE=1 adds ONE: DAP FREE on both panels, attitude hold off).  PASS stays in OPS 202 holding the burn attitude with its orbit DAP
(and has no aerodynamics in it), while the physics -- vehdyn's atmosphere, drag, lift, aerodynamic moments, heating -- takes the
orbiter down.  The run ends when the vehicle reaches the surface (or after FLY_DEORB2_MAX_S sim seconds, default 6000), with a
line every 30 s of sim time: altitude, speed, dynamic pressure, flight-path angle.  Nothing is captured past the burn.
"""
import json
import math
import os
import sys
import time

import fly_return as FR
import fly_rndz134 as R
import fly_sts134

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import integrity

NAV_DT = 30.0


class DeorbOps2(FR.Return):
    def deorbit(self):
        self.dap_both(("a", "auto", "pri"), "ret-dap")
        t = self.deorbit_targets()
        self.tgt = t
        json.dump(t, open(os.path.join(self.a.logs, "deorbit-targets.json"), "w"), indent=1)
        lv = t.get("lvlh")
        if not lv:
            raise SystemExit("fly_deorb_ops2: deorbit_target.py printed no LVLH dV (an older yaShuttle?)")
        tig = t["tig"]
        self.say("DEORBIT in OPS 2: TIG GMT %.1f, LVLH dV X %+.1f Y %+.1f Z %+.1f ft/s (|dV| %.1f); NO OPS 3"
                 % (tig, lv[0], lv[1], lv[2], math.sqrt(sum(x * x for x in lv))))
        if self.truth()["gmt"] < tig - 20 * 60.0:
            self.wait_gmt(tig - 20 * 60.0)
        wt = self.orbiter_lb()
        d, h, m_, sx = R.dhms_f(tig - fly_sts134.T0)
        self.play("+1     keys OPS 2 0 2 PRO\n"
                  "wait crt 1 title 2021/ timeout 180\n"
                  "+3     keys RESUME\n"
                  "wait crt 1 title MNVR EXEC timeout 60\n"
                  "+3     keys ITEM 1 EXEC\n"
                  "+4     keys ITEM 9 + %s EXEC\n"
                  "+3     keys ITEM 1 0 + %s + %s + %s + %s EXEC\n"
                  "+4     keys ITEM 1 9 %s %s %s EXEC\n"
                  "+3     keys ITEM 2 2 EXEC\n"
                  "+4     keys ITEM 2 3 EXEC\n"
                  "+3     dap c3 a\n"
                  "+2     dap c3 auto\n"
                  "+2     dap c3 alt\n"
                  "+3     keys ITEM 2 7 EXEC\n"
                  "+3     dap c3 x_norm\n"
                  "+2     dap c3 y_norm\n"
                  "+2     dap c3 z_norm\n"
                  % (" ".join("%d" % round(wt)), " ".join("%d" % d), " ".join("%d" % h), " ".join("%d" % m_), " ".join("%.1f" % sx),
                     R.keys_num(lv[0], "%.1f"), R.keys_num(lv[1], "%.1f"), R.keys_num(lv[2], "%.1f")), "ops202-deorb")
        self.script_done("ops202-deorb", 300)
        self.say("crew: OPS 202, both OMS, WT %d lb, EXT DV keyed, LOAD, TIMER, MNVR to the burn attitude" % round(wt))
        self.wait_gmt(tig - 15.0)
        self.play("+0     keys EXEC\n", "deorb-exec")
        self.say("crew: EXEC at TIG-15 s (TIG GMT %.1f)" % tig)
        self.wait_gmt(tig + 240.0)
        self.check_burn()
        if os.environ.get("FLY_DEORB2_FREE"):
            # FLY_DEORB2_FREE=1: the one extra key -- DAP FREE (drift) on both panels at cutoff, so the attitude hold is off and
            # the jets fire only for the hand controller.  Everything after is yours.
            self.play("+1     dap c3 free\n+0.5   dap a6u free\n", "dap-free")
            self.script_done("dap-free", 60)
            self.say("crew: DAP FREE (attitude hold off) -- the last key")
        else:
            self.say("THE LAST SCRIPTED ACTION WAS THE EXEC.")
        self.say("From here the orbiter flies itself down; logging every %.0f s." % NAV_DT)
        self.descend(tig)

    def aero_text(self):
        """alpha, beta, q and bank from the newest vehdyn-entry line of the yaGPC2 log (written once there is an atmosphere)."""
        try:
            with open(os.path.join(self.a.logs, "logs", "yaGPC2.log"), "rb") as fh:
                fh.seek(0, 2)
                fh.seek(max(0, fh.tell() - 20000))
                tail = fh.read().decode("utf-8", "replace")
        except OSError:
            return ""
        import re
        for line in reversed(tail.splitlines()):
            m = re.match(r"vehdyn-entry: .*?M=([\d.]+) alpha=(-?[\d.]+) beta=(-?[\d.]+) q=([\d.]+) psf.* bank=(\S+)", line)
            if m:
                return "  M %s alpha %s beta %s q %s psf bank %s" % m.groups()
        return ""

    def descend(self, tig):
        # THE INTEGRITY MONITOR (integrity.py) reads the log as it grows; the physics never breaks the vehicle, so the first
        # failure criterion it meets ends the run unless FLY_DEORB2_CONTINUE is set
        site = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "yaGPC2", "tools", "sites", "ksc.json")
        live = integrity.Live(integrity.load_k(), site)
        logpath = os.path.join(self.a.logs, "logs", "yaGPC2.log")
        pos = [0]

        def feed():
            try:
                with open(logpath, "rb") as fh:
                    fh.seek(pos[0])
                    data = fh.read()
                    pos[0] = fh.tell()
                live.feed(data.decode("utf-8", "replace"))
            except OSError:
                pass
        feed()
        limit = float(os.environ.get("FLY_DEORB2_MAX_S", "6000"))
        t_end = tig + 240.0 + limit
        nxt = 0.0
        while True:
            self.check_sim()
            tru = self.ears.snap()[0]
            r, v = list(tru["r"]), list(tru["v"])
            rn = math.sqrt(sum(x * x for x in r))
            vn = math.sqrt(sum(x * x for x in v))
            lat = math.asin(r[2] / rn)
            re = 6378137.0 * (1.0 - (1.0 / 298.257223563) * math.sin(lat) ** 2)
            alt = rn - re
            gmt = self.truth()["gmt"]
            feed()
            if live.failure and not os.environ.get("FLY_DEORB2_CONTINUE"):
                name, r = live.failure
                self.say("VEHICLE LOST (%s): %s" % (name, integrity.fmt(r)))
                self.say("INTEGRITY: the physics would go on flying an intact vehicle; the run ends here")
                return
            if gmt >= nxt:
                vr = sum(a * b for a, b in zip(r, v)) / rn
                self.say("DESCENT: GMT %.0f (TIG%+.0f s) alt %7.1f km  V %6.0f m/s  gamma %+6.2f deg%s"
                         % (gmt, gmt - tig, alt / 1000.0, vn, math.degrees(math.asin(max(-1.0, min(1.0, vr / vn)))),
                            self.aero_text() + ("  | n %.2f g  nose %.0f C" % (live.rows[-1]["n"], live.rows[-1]["Tn"]) if live.rows else "")))
                nxt = gmt + NAV_DT
            if alt < 300.0:
                self.say("DESCENT: the vehicle is at the surface (alt %.0f m) at GMT %.0f, %.0f s after TIG" % (alt, gmt, gmt - tig))
                return
            if gmt > t_end:
                self.say("DESCENT: stopped at the time limit (FLY_DEORB2_MAX_S=%.0f), alt %.1f km" % (limit, alt / 1000.0))
                return
            time.sleep(0.5)


def main():
    FR.Return = DeorbOps2
    FR.main()


if __name__ == "__main__":
    main()
