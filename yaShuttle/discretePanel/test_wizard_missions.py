#!/usr/bin/env python3
"""Tests for the flight wizard's mission-first flow (wizard_missions.py, flightwizard.choose_mission/use_combo): no simulation, no tape.

    python3 test_wizard_missions.py
"""
import copy
import json
import os
import sys
import types

import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
# THE TEST'S OWN LOCAL AREA, always: it writes a dummy address table into LOCAL/tapes, and in a shell where FLIGHTWIZARD_LOCAL named a real
# area it overwrote the real table with {} (2026-12-15: a landing then died with KeyError 'G2')
os.environ["FLIGHTWIZARD_LOCAL"] = tempfile.mkdtemp(prefix="flightwizard-test-")
import wizard_missions as WM  # noqa: E402
import flightwizard as W  # noqa: E402

FAILED = []


def check(ok, what):
    print("%s  %s" % ("ok  " if ok else "FAIL", what))
    if not ok:
        FAILED.append(what)


class Ask:
    """An asker that answers from a script and records what it was asked."""

    def __init__(self, *answers, yes=False):
        self.yes, self.answers, self.asked = yes, list(answers), []

    def ask(self, prompt, default, kind=str, choices=None, clearable=False):
        self.asked.append(prompt)
        return self.answers.pop(0) if self.answers else default


def args(**kw):
    d = dict(words=[], mission=None, pass_id=None, controls=None, yes=False, scenario=None)
    d.update(kw)
    return types.SimpleNamespace(**d)


M134 = WM.MISSIONS[0]
SAVED = copy.deepcopy(WM.MISSIONS)

# ---- names
check(WM.mission("sts134") is M134 and WM.mission("STS-134") is M134 and WM.mission("134") is M134, "a mission is found by STS-134, sts134 or 134")
check(WM.mission("launch") is None, "a scenario is not a mission")
check([p[0] for p in WM.passes(M134)] == ["OI340700"] and [c[0] for c in WM.controls_for(M134, "OI340700")] == ["glass"], "STS-134: one PASS build, glass")

# ---- one combo: nothing about PASS or controls is asked
ask = Ask()
a = args(words=["sts134", "tal"])
W.choose_mission(a, ask, {})
check(a.scenario == "tal" and W.MISSION is M134 and not ask.asked, "STS-134 tal named: no question asked")
a = args(words=["rtls"])
W.choose_mission(a, Ask(), {"_mission": "STS-134"})
check(a.scenario == "rtls" and W.MISSION is M134, "a bare scenario is the last mission's (the old command line still works)")

# ---- the menu asks the mission first, and says what is not available
ask = Ask(0)
a = args()
W.choose_mission(a, ask, {})
check(ask.asked == ["Number"] and a.scenario is None and W.MISSION is M134, "no words: it asks which mission (one question)")
_s81 = WM.mission("sts81")
_combos, _s81["combos"] = _s81["combos"], []
try:
    W.choose_mission(args(words=["sts81"]), Ask(), {})
    ok = False
except SystemExit as e:
    ok = "not available yet" in str(e)
_s81["combos"] = _combos
check(ok, "a mission whose volumes are not shipped is refused, saying so")

# ---- a mission with two PASS builds and two sets of controls asks for each, and only then
extra = dict(M134["combos"][0], **{"pass": "OI340600", "pass_label": "OI-34 (OI340600)", "controls": WM.GLASS})
pre = dict(extra, controls=WM.PRE_GLASS)
fake = {"id": "STS-99", "title": "fake", "combos": [M134["combos"][0], extra, pre]}
WM.MISSIONS.append(fake)
ask = Ask(1, 1)
a = args(words=["sts99", "launch"])
W.choose_mission(a, ask, {})
check(len(ask.asked) == 2 and W.COMBO is pre, "two PASS builds, two controls: asks both, and gets the pre-glass OI340600 combo")
ask = Ask()
W.choose_mission(args(words=["sts99", "launch"], pass_id="OI340700"), ask, {})
check(not ask.asked and W.COMBO is M134["combos"][0], "--pass names the build: the one set of controls is not asked")
ask = Ask()
W.choose_mission(args(words=["sts99", "launch"], pass_id="OI340600", controls="glass"), ask, {})
check(not ask.asked and W.COMBO is extra, "--pass and --controls ask nothing")
try:
    W.choose_mission(args(words=["sts99"], pass_id="OI340700", controls="pre-glass"), Ask(), {})
    ok = False
except SystemExit as e:
    ok = "no pre-glass controls" in str(e)
check(ok, "a combination not known to fly is refused")

# ---- a combo's scenarios and settings key
fake["combos"][1] = dict(extra, scenarios={"rtls": None, "launch": {"title": "a different launch"}}, settings_prefix="s99:", order=["launch", "tal"])
W.use_combo(fake, fake["combos"][1])
check(W.ORDER == ["launch", "tal"] and W.SCENARIOS["launch"]["title"] == "a different launch" and "rtls" not in W.SCENARIOS,
      "a combo replaces and removes scenarios and sets their order")
check(W.COMBO["settings_prefix"] == "s99:", "its answers are remembered under their own key")
check(W.SCENARIOS["launch"]["driver"] == "fly_sts134.py", "the rest of the scenario is STS-134's table")
W.use_combo(M134, M134["combos"][0])
check("rtls" in W.SCENARIOS and W.SCENARIOS["launch"]["title"].startswith("Launch and ascent"), "switching back restores STS-134's table unchanged")

# the mission menu: the software is named only when it is not the one the mission flew with
for m_ in WM.MISSIONS:
    m_.setdefault("menu", m_["id"] + " (menu)")
ents = WM.entries()
flown = [t for m_, pid, t in ents if pid and pid == m_.get("intended_pass")]
named = [t for m_, pid, t in ents if pid and pid != m_.get("intended_pass")]
check(all("flight software" not in t for t in flown), "the software a mission flew with is not named")
check(named and all(" w/ " in t and t.endswith(" flight software") for t in named), "another build is its own entry, named: %s" % named[:1])
# the scenario menu's short wording
check(W.menu_text("ipl") == "IPL (6 minutes)" and W.menu_text("prelaunch") == "Pre-launch (50 minutes)"
      and W.menu_text("launch") == "Launch and ascent (75 minutes)" and W.menu_text("coast").startswith("Coast on orbit"), "short scenario menu")
# B and Q at any prompt
import builtins
_in = builtins.input
try:
    for word, exc, stage in (("b", W.Back, "scenario"), ("Q", SystemExit, "scenario"), ("Q", SystemExit, "mission")):
        builtins.input = lambda prompt, w=word: w
        try:
            k = W.Asker(False, {})
            k.stage = stage
            k.ask("Number", 0, int, range(3))
            check(False, "%s raises" % word)
        except exc:
            check(True, "%s at a %s prompt: %s" % (word, stage, exc.__name__))
        continue
        try:
            W.Asker(False, {}).ask("Number", 0, int, range(3))
            check(False, "%s raises" % word)
        except exc:
            check(True, "%s at a prompt: %s" % (word, exc.__name__))
    # B at the mission menu is not an answer: it is asked again (here the second answer is a number)
    answers = iter(["b", "1"])
    builtins.input = lambda prompt: next(answers)
    k = W.Asker(False, {})
    k.stage = "mission"
    check(k.ask("Number", 0, int, range(3)) == 1, "B at the mission menu is not understood (nothing precedes it)")
finally:
    builtins.input = _in

# ---- STS-81 with OI-34 (wizard_sts081.py)
WM.MISSIONS[:] = SAVED
S81 = WM.mission("sts81")
check(len(S81["combos"]) == 1 and WM.passes(S81) == [("OI340700", "OI-34 (OI340700)")], "STS-81 has its OI-34 combination")
W.use_combo(S81, S81["combos"][0])
check(W.ORDER == ["ipl", "prelaunch", "launch", "rtls", "tal", "ato", "ecal", "coast", "rendezvous", "undock", "landing", "manual"], "STS-81 scenarios: an RTLS and an ECAL, no return coast")
_o = W.defaults_for(W.SCENARIOS["rtls"])
_argv, _env = W.build("rtls", dict(W.SCENARIOS["rtls"]), _o, "/t/S.mmv", "/r", 40000, {}, [], {})[:2]
check(_argv[_argv.index("--abort") + 1] == "RTLS" and "--flight" in _argv and _env.get("FLY_NO_GPS") == "1" and _env.get("FLY_TACAN") == "1",
      "STS-81 RTLS: STS-81's flight file, TACAN and no GPS")
check(W.SCENARIOS["rtls"]["snap"] == "ST6-prelaunch-S81/sts081-imu" and W.SCENARIOS["rtls"]["env_sites"] == "ksc-navaids-tacan.txt"
      and os.path.isfile(os.path.join(W.SITES, "ksc-navaids-tacan.txt")), "STS-81 RTLS starts from the STS-81 pre-launch snapshot and has its KSC navaids")
check(W.menu_text("tal").startswith("Transoceanic") and W.menu_text("landing").startswith("Deorbit"), "short menu names")
check([t["name"] for t in W.TIERS] == ["S81-whole", "S81-no16", "S81-no136", "OPS0"] and all(len(t["sha"]) == 64 for t in W.TIERS), "four tiers")
o = W.defaults_for(W.SCENARIOS["tal"])
check(o["site"] == "BEN" and o["failat"] == 290.0, "TAL: Ben Guerir by default, the engine fails at 290 s")
o.update(layout="")
argv, env = W.build("tal", dict(W.SCENARIOS["tal"]), o, "/t/S.mmv", "/r", 40000, {}, [], {})[:2]
check("--flight" in argv and argv[argv.index("--abort-site") + 1] == "BEN" and "--incorporate-at-land" not in argv, "TAL: STS-81 flight, BEN, no GPS incorporation")
check(env["FLY_NO_GPS"] == "1" and env["FLY_TACAN"] == "1" and env["YAGPC_NAVAIDS"].endswith("sts081-ben118-mls-navaids.txt"), "TAL: no GPS, TACAN, the MLS navaids")
o.update(site="zza")
argv, env = W.build("tal", dict(W.SCENARIOS["tal"]), o, "/t/S.mmv", "/r", 40000, {}, [], {})[:2]
check(argv[argv.index("--abort-site") + 1] == "ZZA" and env["YAGPC_NAVAIDS"].endswith("sts081-ben118-mls-navaids.txt"), "TAL at another site keeps STS-81's navaids")
for scn, drv in (("rendezvous", "fly_return.py"), ("undock", "fly_undock.py"), ("landing", "fly_return.py"), ("launch", "fly_sts134.py"), ("ipl", "fly_sts134.py")):
    o = W.defaults_for(W.SCENARIOS[scn])
    o.update(layout="")
    argv, env = W.build(scn, dict(W.SCENARIOS[scn]), o, "/t/S.mmv", "/r", 40000, {}, [], {})[:2]
    check(argv[2].endswith(drv) and (("--mission" in argv and argv[argv.index("--mission") + 1] == "sts081-rndz.json") or "--flight" in argv),
          "%s: %s with STS-81's mission file" % (scn, drv))
check("runway" not in W.SCENARIOS["landing"]["opts"] and "pilot" in W.SCENARIOS["landing"]["opts"], "landing: no runway question, the capture lands on 33")
check(W.STARTS["landing"][0][2].startswith("ST5-deorbit-prep-S81/") and W.SCENARIOS["undock"]["stop"][1] == ["SEPX"], "starts and the undock stop")
W.use_combo(M134, M134["combos"][0])
check("rtls" in W.SCENARIOS and W.SCENARIOS["landing"]["opts"].count("runway") == 1, "STS-134's table is back, its landing runway question intact")

# ---- STS-117 with OI-30 (wizard_sts117.py)
WM.MISSIONS[:] = SAVED
S117 = WM.mission("sts117")
check(len(S117["combos"]) == 1 and WM.passes(S117) == [("OI301700", "OI-30 (OI301700)")], "STS-117 has its OI-30 combination")
check(WM.entries()[-1][2].startswith("STS-117") and "OI-30" not in WM.entries()[-1][2], "the menu names no software: OI-30 is what STS-117 flew")
W.use_combo(S117, S117["combos"][0])
check(W.ORDER == ["ipl", "prelaunch", "launch", "rtls", "tal", "ato", "ecal", "coast", "rendezvous", "undock", "landing", "manual"], "STS-117 scenarios (no return coast)")
check([t["name"] for t in W.TIERS] == ["S117-whole", "S117-no16", "S117-no136", "OPS0"], "four tiers")
check(any(t["name"].endswith("no136") for t in W.TIERS), "an OPS 2 tier named ...no136 (--scrub-check looks for it)")
check(all(os.path.isfile(os.path.join(W.SITES, f)) for f in ("sts117-ecal-sites.json", "sts117-tal-sites.json")), "the site tables exist")
for site, fail, delh, straight in (("FOK", "1@308,2@313", "-206", False), ("NKT", "1@215,2@220", "-226", False), ("NTU", "1@254,2@259", "-228", True)):
    o = W.defaults_for(W.SCENARIOS["ecal"])
    o.update(layout="", site=site)
    argv, env = W.build("ecal", dict(W.SCENARIOS["ecal"]), o, "/t/S.mmv", "/r", 40000, {}, [], {})[:2]
    check(argv[argv.index("--abort") + 1] == "ECAL" and argv[argv.index("--abort-site") + 1] == site and "--gps-to-nav-at-land" in argv,
          "ECAL %s: the abort, the site, GPS to NAV" % site)
    check(env["YAGPC_SSME_FAIL"] == fail and env["YAGPC_GEOID_DELH_FT"] == delh and (env.get("FLY_ECAL_STRAIGHTIN") == "1") == straight
          and env["YAGPC_ADTA_RELEASE"] == "oi30" and env["FLY_TACAN"] == "1", "ECAL %s: failures, sea-level offset, straight-in at Oceana" % site)
check("WAL" not in json.load(open(os.path.join(W.SITES, "sts117-ecal-sites.json")))["sites"], "no Wallops in the STS-117 ECAL sites (out of glide range as flown, ledger #392)")
q, lst = W.site_question(W.SCENARIOS["ecal"]), "\n".join(W.site_list(W.SCENARIOS["ecal"]))
check(len(q) <= 60 and all(x in q for x in ("FOK", "NTU", "PSM", "FMH", "NKT")) and "Wallops" not in q + lst,
      "the ECAL site setting is a short line of codes: %s" % q)
check(all(x in lst for x in ("Gabreski", "Oceana", "Pease", "Otis", "Cherry Point")) and all(len(l) < 60 for l in W.site_list(W.SCENARIOS["ecal"])),
      "and a separate list, a field a line, names them")
check("ZZA" in W.site_question(W.SCENARIOS["tal"]) and "Zaragoza" in "\n".join(W.site_list(W.SCENARIOS["tal"])), "the TAL site question and list name Zaragoza")
for site, mode in (("PSM", "1"), ("NKT", "2"), ("NTU", "2"), ("FOK", "1"), ("FMH", "1")):
    o = W.defaults_for(W.SCENARIOS["ecal"])
    o.update(layout="", site=site)
    env = W.build("ecal", dict(W.SCENARIOS["ecal"]), o, "/t/S.mmv", "/r", 40000, {}, [], {})[1]
    check(env.get("FLY_SPDBK_MODE") == mode, "ECAL %s: SPEC 50 ITEM 39 speedbrake mode %s (the ECAL LANDING table where it was verified; Cherry Point and Oceana are ELS since #412)" % (site, mode))
o = W.defaults_for(W.SCENARIOS["tal"])
o.update(layout="")
argv, env = W.build("tal", dict(W.SCENARIOS["tal"]), o, "/t/S.mmv", "/r", 40000, {}, [], {})[:2]
check(argv[argv.index("--abort") + 1] == "TAL" and env["YAGPC_SSME_FAIL"] == "2@250" and env["YAGPC_GEOID_DELH_FT"] == "65", "TAL: Zaragoza from its table")
o = W.defaults_for(W.SCENARIOS["rtls"])
o.update(layout="")
argv, env = W.build("rtls", dict(W.SCENARIOS["rtls"]), o, "/t/S.mmv", "/r", 40000, {}, [], {})[:2]
check(env["YAGPC_NAVAIDS"].endswith("ksc-navaids-tacan.txt") and env["YAGPC_GEOID_DELH_FT"] == "0", "RTLS: KSC TACAN navaids")
W.COMBO["extras"] = {"oi30-addrmap.json": "FLY_OI30_ADDRMAP"}
os.makedirs(os.path.join(W.LOCAL, "tapes"), exist_ok=True)
open(os.path.join(W.LOCAL, "tapes", "oi30-addrmap.json"), "w").write("{}")
o = W.defaults_for(W.SCENARIOS["rendezvous"])
o.update(layout="")
argv, env = W.build("rendezvous", dict(W.SCENARIOS["rendezvous"]), o, "/t/S.mmv", "/r", 40000, {}, [], {})[:2]
check(env.get("FLY_OI30_ADDRMAP", "").endswith("oi30-addrmap.json") and argv[argv.index("--mission") + 1] == "sts117-rndz.json",
      "the unpacked address table reaches the rendezvous driver")
check(W.SCENARIOS["landing"]["env"]["FLY_LANDING_SITE"] == "edw" and "runway" not in W.SCENARIOS["landing"]["opts"], "landing: Edwards, no KSC runway question")
check("FLY_TACAN" not in W.SCENARIOS["landing"]["env"] and "FLY_TACAN" not in W.SCENARIOS["rendezvous"]["env"], "no TACAN on the return and the rendezvous (it breaks the Edwards autoland)")
W.use_combo(M134, M134["combos"][0])
check("ecal" in W.SCENARIOS and W.SCENARIOS["ecal"]["site_table"] == "sts134-ecal-sites.json" and "ecal" in W.ORDER, "STS-134's table has an ECAL")
for _mid, _tbl in (("sts134", "sts134-ecal-sites.json"), ("sts81", "sts081-ecal-sites.json")):
    _m = WM.mission(_mid)
    W.use_combo(_m, _m["combos"][0])
    _sc = W.SCENARIOS["ecal"]
    _sites = json.load(open(os.path.join(W.SITES, _tbl)))["sites"]
    check(_sc["site_table"] == _tbl and set(_sites) == ({"NKT", "NTU", "WAL", "FOK", "FMH", "PSM"} if _mid == "sts134" else {"NKT", "FMH"}),
          "%s ECAL: its own site table (STS-134: six fields; STS-81: the two the 1997 checklist makes landable)" % _mid)
    for _code in _sites:
        _a, _e = W.build("ecal", dict(_sc), dict(W.defaults_for(_sc), site=_code), "/t/S.mmv", "/r", 40000, {}, [], {})[:2]
        check(_a[_a.index("--abort-site") + 1] == _code and _e["YAGPC_SSME_FAIL"] == _sites[_code]["fail"] and (_e.get("FLY_TACAN") == "1") == (_mid == "sts81")      # Endeavour has three GPS and no TACAN: ITEM 19 is an ILLEGAL ENTRY there
              and _e["YAGPC_NAVAIDS"].endswith("sts134-abort-navaids-tacan.txt" if _mid == "sts134" else "sts081-ecal-navaids.txt"),
              "%s ECAL %s: its failure times, TACAN (STS-81 only) and navaids" % (_mid, _code))

WM.MISSIONS[:] = SAVED
print("\n%s" % ("ALL PASSED" if not FAILED else "%d FAILED: %s" % (len(FAILED), "; ".join(FAILED))))
sys.exit(1 if FAILED else 0)
