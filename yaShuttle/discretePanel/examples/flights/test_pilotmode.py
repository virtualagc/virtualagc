#!/usr/bin/env python3
"""Tests for the one switch that says who flies a landing, the stick (pilotmode.py), the piloting app's runway lookup
(fly_sts134.py _crew_runway) and the flight wizard's "who flies" choice.  No simulation, no tape, no snapshot: it checks what the
code decides, not what a run does.

    python3 test_pilotmode.py
"""
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
PANEL = os.path.dirname(os.path.dirname(HERE))
for d in (HERE, PANEL, os.path.dirname(HERE)):
    sys.path.insert(0, d)

import pilotmode  # noqa: E402

FAILED = []


def check(ok, what):
    print("%s  %s" % ("ok  " if ok else "FAIL", what))
    if not ok:
        FAILED.append(what)


KEYS = ("FLY_PILOT_MODE", "FLY_PILOT", "FLY_CREW_LATERAL", "FLY_CREW_PITCH", "FLY_CREW_ROLLOUT", "FLY_NWS", "FLY_TOE_BRAKES",
        "YAGPC_ENTRY_LOG_S", "YAGPC_NAVAIDS", "FLY_LANDING_RUNWAY")


def clean():
    for k in KEYS:
        os.environ.pop(k, None)


def args(**kw):
    return types.SimpleNamespace(**kw)


# ---------------------------------------------------------------- pilotmode.apply
clean()
check(pilotmode.apply(args(pilot_mode=None, pilot=False)) == "default" and pilotmode.current() == "default", "nothing chosen: default")
check(pilotmode.is_app() and not pilotmode.is_manual(), "default: the scripted pilots fly (rendezvous, docking, undocking), no person")

clean()
a = args(pilot_mode="manual", pilot=False)
check(pilotmode.apply(a) == "manual" and os.environ.get("FLY_PILOT") == "1" and a.pilot is True, "manual: FLY_PILOT=1 and --pilot")
check(pilotmode.is_manual() and not pilotmode.is_app(), "manual: no scripted pilot")

clean()
check(pilotmode.apply(args(pilot_mode="app", pilot=False)) == "app", "app")
check(all(os.environ.get(k) for k in ("FLY_CREW_LATERAL", "FLY_CREW_PITCH", "FLY_CREW_ROLLOUT", "FLY_NWS")), "app: the crew model and NWS on")
check("FLY_TOE_BRAKES" not in os.environ, "app: no proportional toe brakes (they need the pedals window)")
check(os.environ.get("YAGPC_ENTRY_LOG_S") == "0.5" and "FLY_PILOT" not in os.environ, "app: fresh alpha log, no person")

clean()
os.environ["FLY_CREW_LATERAL"] = "1"
check(pilotmode.apply(args(pilot_mode=None, pilot=False)) == "app", "the old FLY_CREW_LATERAL=1 is app")
clean()
check(pilotmode.apply(args(pilot_mode=None, pilot=True)) == "manual", "the old --pilot is manual")
clean()
os.environ["FLY_PILOT"] = "1"
check(pilotmode.apply(args(pilot_mode=None, pilot=False)) == "manual", "the old FLY_PILOT=1 is manual")

clean()
os.environ.update(FLY_CREW_LATERAL="1", FLY_CREW_PITCH="1", FLY_PILOT="1")
check(pilotmode.apply(args(pilot_mode="auto", pilot=False)) == "auto" and not any(os.environ.get(k) for k in (
    "FLY_PILOT", "FLY_CREW_LATERAL", "FLY_CREW_PITCH")), "auto clears the crew model and the person")

clean()
os.environ["FLY_PILOT_MODE"] = "app"
check(pilotmode.apply(args(pilot_mode=None, pilot=False)) == "app", "FLY_PILOT_MODE is read when there is no option")
os.environ["FLY_PILOT_MODE"] = "bogus"
try:
    pilotmode.apply(args(pilot_mode=None, pilot=False))
    check(False, "a bad mode is refused")
except SystemExit:
    check(True, "a bad mode is refused")
clean()

# ---------------------------------------------------------------- the piloting app's runway
import fly_sts134 as F  # noqa: E402

cls = next(v for v in vars(F).values() if isinstance(v, type) and hasattr(v, "_crew_runway"))
SITES = os.path.join(os.path.dirname(PANEL), "yaGPC2", "tools", "sites")


def runway(env=None, **kw):
    clean()
    os.environ.update(env or {})
    me = types.SimpleNamespace(a=args(**kw), say=lambda m: None, CREW_RW=cls.CREW_RW)
    return cls._crew_runway(me)


for site, navaids in (("BEN", "sts134-abort-navaids.txt"), ("MRN", "sts134-abort-navaids.txt"), ("ZZA", "zza-navaids.txt"),
                      ("ZZA", "sts134-abort-navaids.txt")):
    r = runway({"YAGPC_NAVAIDS": os.path.join(SITES, navaids)}, abort="TAL", abort_site=site)
    old = cls.CREW_RW[site]
    check(all(abs(x - y) < 1e-9 for x, y in zip(r[:3], old)) and r[3] == F.TAL_SITES[site],
          "%s from %s: the same runway the built-in table had" % (site, navaids))
k15 = runway(abort="RTLS", rtls_runway="15")
k33 = runway(abort="RTLS", rtls_runway="33")
check(abs(k15[2] - 2.6178817749) < 1e-6 and abs(k33[2] - 5.7594738007) < 1e-6, "KSC 15 and 33 (RTLS)")
check(runway(abort=None)[2] == k15[2], "a nominal landing: KSC 15 by default")
check(runway({"FLY_LANDING_RUNWAY": "33"}, abort=None)[2] == k33[2], "a nominal landing on 33 (FLY_LANDING_RUNWAY)")
clean()

# ---------------------------------------------------------------- the wizard's choice
import flightwizard as W  # noqa: E402

for scn in ("rtls", "tal", "landing"):
    sc = W.SCENARIOS[scn]
    check(sc.get("modes") == ("auto", "app", "manual") and "pilot" in sc["opts"], "%s offers auto, app and manual" % scn)
    for m in ("auto", "app", "manual"):
        o = W.defaults_for(sc)
        o.update(pilot=m, layout="", runway=15)
        argv = W.build(scn, dict(sc), o, "/t/T1.mmv", "/r", 40000, {}, [], {})[0]
        got = argv[argv.index("--pilot-mode") + 1] if "--pilot-mode" in argv else None
        check(got == (None if m == "auto" else m), "%s %s: --pilot-mode %s" % (scn, m, got))
for scn in ("launch", "prelaunch", "ipl", "coast", "return"):
    check("pilot" not in W.SCENARIOS[scn]["opts"], "%s offers no choice of who flies" % scn)

# ---------------------------------------------------------------- the rendezvous pilot's control loop (rndz_manual.ManualPhase.fly)
sc = W.SCENARIOS["rendezvous"]
check(sc.get("modes") == ("app", "manual") and W.defaults_for(sc)["pilot"] == "app", "rendezvous offers app and manual, app by default")
for m in ("app", "manual"):
    o = W.defaults_for(sc)
    o.update(pilot=m, layout="")
    argv = W.build("rendezvous", dict(sc), o, "/t/T1.mmv", "/r", 40000, {}, [], {})[0]
    check(("--pilot-mode" in argv) == (m == "manual"), "rendezvous %s: --pilot-mode only when it is not the default" % m)

import rndz_manual as RM  # noqa: E402


class FakePhase(RM.ManualPhase):
    """ManualPhase.fly with a synthetic relative state, counting what would have been sent to the THC."""

    def __init__(self):
        self.a = types.SimpleNamespace(rate=1000.0)
        self.pulse_est = {"x": 0.1, "y": 0.1, "z": 0.1}
        self.pulses = {}
        self.sent = 0
        self.said = []
        self.n = 0

    def say(self, m):
        self.said.append(m)

    def rel(self, point="cg", noisy=True):
        self.n += 1
        return {"t": self.n * 10.0, "r": [500.0, 0.0, 0.0], "v": [0.0, 0.0, 0.0], "axes": ([1, 0, 0], [0, 1, 0], [0, 0, 1]),
                "tru": {"q": [1.0, 0.0, 0.0, 0.0]}}

    def readings(self):
        return ""

    def thc_pulses(self, dv, axes, q, label, nmax=4):
        self.sent += 1
        return [1.0, 0.0, 0.0]


def run_leg(mode):
    clean()
    os.environ["FLY_PILOT_MODE"] = mode
    ph = FakePhase()
    ph.fly("TESTLEG", lambda t: ([100.0, 0.0, 0.0], [0.0, 0.0, 0.0]), lambda t, st, err: t > 100.0, every=0.01, log_every=1e9)
    clean()
    return ph


app, man = run_leg("app"), run_leg("manual")
check(app.sent > 0, "app: the leg sends pulses (%d)" % app.sent)
check(man.sent == 0, "manual: the leg sends none")
check(any("MANUAL" in m for m in man.said) and not any("MANUAL" in m for m in app.said), "manual says whose leg it is, once")

# ---------------------------------------------------------------- the abort sites (abort_sites.py) and the wizard's TAL site
import abort_sites as AS  # noqa: E402

tab = AS.load()
check(len(tab) >= 40, "the tape's runway table has %d site codes" % len(tab))
for code, area in (("KSC", 1), ("BEN", 2), ("MRN", 3), ("ZZA", 4), ("NKT", 7), ("NTU", 8), ("WAL", 9), ("FOK", 15), ("FMH", 16), ("PSM", 17), ("FMI", 29)):
    check(tab.get(code, {}).get("area") == area, "%s is area %d (the STS-134 checklist's numbers)" % (code, area))
check(abs(tab["ZZA"]["alt"] - F.TAL_SITES["ZZA"]) < 1e-6 and abs(tab["BEN"]["alt"] - F.TAL_SITES["BEN"]) < 1e-6, "site heights agree with the old built-in table")
check("ITEM 4 0 + 2 9 EXEC" in AS.tal_site_keys(29) and "SPEC 5 0 PRO" in AS.tal_site_keys(29), "the TAL SITE keystroke: SPEC 50 ITEM 40 + area (a key a digit) EXEC")
check("ITEM 4 0 + 3 EXEC" in AS.tal_site_keys(3), "a one-digit area")
try:
    AS.find("XXX")
    check(False, "an unknown site is refused")
except SystemExit as e:
    check("no site" in str(e), "an unknown site is refused, naming the choices")
sc = W.SCENARIOS["tal"]
for site, navaids in (("ZZA", "zza-navaids.txt"), ("MRN", "sts134-abort-navaids.txt"), ("fmi", "sts134-abort-navaids.txt")):
    o = W.defaults_for(sc)
    o.update(site=site, layout="")
    argv, env = W.build("tal", dict(sc), o, "/t/T1.mmv", "/r", 40000, {}, [], {})[:2]
    check(argv[argv.index("--abort-site") + 1] == site.upper() and env["YAGPC_NAVAIDS"].endswith(navaids), "wizard tal site=%s -> %s" % (site, navaids))

# ---------------------------------------------------------------- undocking (fly_undock.py): the stick actions
sc = W.SCENARIOS["undock"]
check(sc.get("modes") == ("app", "manual") and W.defaults_for(sc)["pilot"] == "app", "undock offers app and manual, app by default")
for m in ("app", "manual"):
    o = W.defaults_for(sc)
    o.update(pilot=m, layout="")
    argv = W.build("undock", dict(sc), o, "/t/T1.mmv", "/r", 40000, {}, [], {})[0]
    check(("--pilot-mode" in argv) == (m == "manual"), "undock %s: --pilot-mode only when it is not the default" % m)

import numpy as np  # noqa: E402
import fly_undock as U  # noqa: E402


class FakeUndock(U.Undock):
    """The undock driver's stick methods over a synthetic relative state: what is played to the hand controllers, and how the wait ends."""

    def __init__(self, drift):
        self.a = types.SimpleNamespace(rate=1000.0)
        self.said, self.played, self.t, self.v, self.drift = [], [], 0.0, np.zeros(3), np.array(drift, float)
        self._rhc = {"on": True, "dir": 0, "e0": None, "t0": None, "checked": True, "sign": 1, "n": 0}

    def say(self, m):
        self.said.append(m)

    def play(self, text, name=None):
        self.played.append(text)

    def script_done(self, *a, **k):
        pass

    def wait_sim(self, s):
        self.t += s
        self.v = self.v + self.drift * s                  # what the person does with the stick, per second

    def truth(self):
        return {"t": self.t, "gmt": self.t}

    def lvlh_state(self):
        return np.concatenate([np.zeros(3), self.v])

    def mir_pitch_err(self):
        return 5.0

    def dap_both(self, *a, **k):
        pass

    def _burn_tick(self):
        pass


def undock_call(mode, drift, call):
    clean()
    os.environ["FLY_PILOT_MODE"] = mode
    os.environ["FLY_MANUAL_LEG_S"] = "300"
    u = FakeUndock(drift)
    got = call(u)
    clean()
    return u, got


u, got = undock_call("manual", [0.0, 0.0, 0.02], lambda u: u.thc_burn((0.0, 0.0, 0.3), "TESTBURN"))
check(not u.played and abs(got[2] - 0.3) <= 0.12 and any("MANUAL" in m for m in u.said), "manual thc_burn: nothing played, ends when the dv is made (%.2f)" % got[2])
u, got = undock_call("manual", [0.0, 0.0, 0.0], lambda u: u.thc_burn((0.0, 0.0, 0.3), "TESTBURN"))
check(not u.played and any("ran out" in m for m in u.said), "manual thc_burn: a person who never touches the stick times out")
u, got = undock_call("manual", [0.0, 0.0, 0.1], lambda u: u.thc_burn((0.0, 0.0, 0.3), "TESTBURN"))
check(abs(got[2] - 0.3) <= 0.3, "manual thc_burn: ends on overshoot as well (%.2f)" % got[2])
u, got = undock_call("manual", [0.0, 0.0, 0.01], lambda u: u.thc_pulse("z", +1, 1, name="und-pulse-1"))
check(not u.played, "manual thc_pulse: nothing played")
u, got = undock_call("manual", [0.0, 0.0, 0.01], lambda u: u.lvlh_pulses((0.0, 0.0, 0.2), "TESTTRIM"))
check(not u.played and got == [0, 0, 0], "manual lvlh_pulses: nothing played")
u, got = undock_call("manual", [0.0, 0.0, 0.0], lambda u: u.rhc_control())
check(not u.played and any("MANUAL" in m for m in u.said), "manual rhc_control: no RHC burst, the error is reported")
u, got = undock_call("app", [0.0, 0.0, 0.0], lambda u: u.thc_pulse("z", +1, 1, name="und-pulse-1"))
check(len(u.played) == 1 and "thc aft" in u.played[0], "app thc_pulse: the scripted pulse is played")
u, got = undock_call("app", [0.0, 0.0, 0.0], lambda u: u.rhc_control())
check(len(u.played) == 1 and "rhc aft pitch" in u.played[0], "app rhc_control: the RHC burst is played")

print("\n%s" % ("ALL PASSED" if not FAILED else "%d FAILED: %s" % (len(FAILED), "; ".join(FAILED))))
sys.exit(1 if FAILED else 0)
