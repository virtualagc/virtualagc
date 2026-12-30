#!/usr/bin/env python3
"""FLIGHT WIZARD: pick the mission and the part of its flight you want to fly, and get the command that flies it.

    python3 flightwizard.py                 ask everything: the mission first, then the part of the flight
    python3 flightwizard.py sts134 launch   go straight to a mission and a scenario (see --list)
    python3 flightwizard.py launch          a scenario alone is the mission you used last

It begins with the MISSION being simulated (STS-134, STS-81).  Only combinations of mission, PASS build and crew-station controls
known to fly are offered, so the PASS build and glass or pre-glass cockpit are asked only when a mission has more than one (--pass and
--controls name them).    It then asks which part of the flight, a handful of options (the window size as a percentage, the number of CRTs, which
out-the-window views, the layout, ...), prepares a run directory, and then prints the command, runs it, or both.
Your answers are remembered PER SCENARIO (what you chose for the launch is not what you chose for the docking) and
offered as the defaults next time; a scenario can be put back to the distribution defaults.

WHAT IT LOOKS FOR, all relative to this directory (discretePanel/) -- nothing is downloaded:

    OI340700-OPS1.7z .. OPS3.7z, OPS2.7z, OPS0.7z    the encrypted volumes, shipped here
    local/tapes/*.mmv                  OPTIONAL unencrypted volumes (also *.mmv here, or in the folder an unpacker makes from
                                       an archive, e.g. OI340700-OPS1/): used in preference to the archives
    STS134-snapshots.7z                the encrypted snapshot set, shipped here (with snapshot-index.json beside it)
    STS134-snapshots/SET/NAME          OPTIONAL: the same snapshots unpacked (the folder an unpacker makes), here, or
                                       under local/snapshots/ (also as unpacked/SET/NAME); used in preference to the archive
    portview/cache, textures           the unpacked portview-essential.7z and, for the full picture, portview-optional.7z (you unpack them; a
                                       portview-essential/ or portview-optional/ folder is fine)
    *.layout                           window layouts, the same directory the Manager's file chooser opens

THE VOLUME ("tier").  A snapshot runs only on the volumes it was taken with (vehicle.json), and a scenario needs the
phases it will use: T1 is whole (launch and aborts, landings, orbit); T1-no16 has no OPS 1/6 (landings, orbit); T1-no136
has no OPS 1/3/6 (orbit: docking, undocking, coasts).  The wizard takes the most inclusive unencrypted volume that the
snapshot accepts and the scenario needs; with none, it asks for the password ONCE and tries OPS1, OPS3, OPS2, OPS0 in that
order -- the first that opens is your tier, and it says so.  The password is only ever passed to the child through
$YAGPC_TAPE_PASSWORD; it is never written anywhere.  --ignore-tape-digest is never used.

THE PRINTED COMMAND needs the same things the run does: the run directory (made under local/runs/), and, for an
encrypted volume, $YAGPC_TAPE_PASSWORD (or it asks).
"""
import argparse
import getpass
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FLIGHTS = os.path.join(HERE, "examples", "flights")
YAGPC2 = os.path.join(os.path.dirname(HERE), "yaGPC2")
sys.path.insert(0, os.path.join(YAGPC2, "tools"))
LOCAL = os.environ.get("FLIGHTWIZARD_LOCAL") or os.path.join(HERE, "local")     # the environment variable is for tests
SETTINGS = os.path.join(LOCAL, "wizard-settings.json")

import wizard_missions as WM  # noqa: E402

# ---- the volumes, most inclusive first.  The digests are the volumes' contents (the .7z are their encrypted forms).  What follows is
# the CHOSEN MISSION'S: use_combo() sets it (STS-134's until a mission is chosen), from wizard_missions.py.
TIERS = OPS0 = PASSWORD_ORDER = SNAPSHOT_ARCHIVE = SNAPSHOT_DIRS = SNAPSHOT_DIR = COMBO = MISSION = None


def use_combo(mission, combo):
    """Make MISSION's COMBO (a PASS build with its controls) the one the rest of the wizard works on: its volumes, its snapshot set,
    its scenarios and starts."""
    global TIERS, OPS0, PASSWORD_ORDER, SNAPSHOT_ARCHIVE, SNAPSHOT_DIRS, SNAPSHOT_DIR, COMBO, MISSION, SCENARIOS, ORDER, STARTS
    MISSION, COMBO = mission, combo
    TIERS, OPS0 = combo["tiers"], combo["ops0"]
    PASSWORD_ORDER = [t["archive"] for t in TIERS] + [OPS0["archive"]]      # the most inclusive first: OPS1, OPS3, OPS2, OPS0
    SNAPSHOT_ARCHIVE = os.path.join(HERE, combo["snapshot_archive"])
    if not os.path.isfile(SNAPSHOT_ARCHIVE):    # a copy kept under local/ (tests, or before it was shipped)
        SNAPSHOT_ARCHIVE = os.path.join(LOCAL, "snapshots", combo["snapshot_archive"])
    # Where unpacked snapshots may be: a folder named for the archive (what an unpacker normally makes) beside the archive,
    # or the folder the wizard itself unpacks to.
    SNAPSHOT_DIRS = [os.path.join(HERE, combo["snapshot_folder"]), os.path.join(LOCAL, "snapshots", combo["snapshot_folder"]),
                     os.path.join(LOCAL, "snapshots", "unpacked")]
    SNAPSHOT_DIR = SNAPSHOT_DIRS[-1]
    SCENARIOS, ORDER = scenarios_for(combo)
    STARTS = combo.get("starts", STS134_STARTS)


TARGETS = os.path.join(FLIGHTS, "sts134-targets.txt")
TARGETS_UNDOCK = os.path.join(FLIGHTS, "sts134-targets-undock-0320.txt")
SITES = os.path.join(YAGPC2, "tools", "sites")

# ---- the options a user may change.  key: (question, kind, distribution default; per-scenario overrides below)
OPTIONS = {
    "rate":     ("simulation rate vs real time", float, 1.0),
    "size":     ("% scaling of user interface", float, 50.0),
    "crts":     ("number of CRT displays (1-4)", int, 2),
    "portview": ("show out-of-window views (True) or not (False)", bool, True),
    "views":    ("which Orbiter windows (front, up, left, right, aft, cctv, rpop)?", str, "front,up,left,right"),
    "starcore": ("star/planet sharpness (e.g., 1.0 for 4K, 0.1 for 1080p)", float, 1.0),
    "stargain": ("star/planet brightness (e.g., 1.0 for 4K, 0.7 for 1080p)", float, 1.0),
    "ambience": ("environmental audio and event log (True/False)", bool, False),
    "station":  ("crew station (fwd, aft, both, auto)", str, "both"),
    "input":    ("hand controllers (joystick, virtual, both, auto, none)", str, "virtual"),
    "keys":     ("RHC/THC hotkey file (- for the built-in keys; --hand-controllers makes local/hand-keys.json)", str, ""),
    "hold":     ("wait for Enter before starting (True) or start immediately (False)", bool, True),
    "layout":   ("user-interface layout (- for none)", str, ""),
    "predictor": ("RPOP predictor (coast or hold)", str, "coast"),
    "engine":   ("failing main engine (1-3)", int, 2),
    "failat":   ("seconds after liftoff at which it fails", float, 150.0),
    "runway":   ("runway at KSC (15 or 33)", int, 15),
    "site":     ("TAL landing site (a site code in the tape's runway table: ZZA Zaragoza, MRN Moron, FMI Istres, ...)", str, "ZZA"),
    "pilot":    ("who flies it: pass, wizard, or pilot", str, "pass"),
    "stop":     ("milestone at which to end the simulation", str, ""),
    "start":    ("where to begin (a start named in the list above)", str, ""),
    "snapshot": ("the snapshot to start from, by name (the list is printed when this is left empty)", str, ""),
    "when":     ("GMT (DDD/HH:MM:SS) or MET (DDD/HH:MM:SS with a leading M, e.g. M001/12:00:00) to be at", str, ""),
}
# Settings that may be emptied again: "-" at their prompt (a blank answer keeps the old value).
CLEARABLE = ("layout", "keys")
COMMON = ["rate", "size", "crts", "portview", "views", "starcore", "stargain", "station", "input", "keys", "hold", "layout"]


FLIGHT_SECONDS = {"ipl": 360, "prelaunch": 3000, "launch": 4400, "rtls": 2500, "tal": 3400, "ato": 4400, "rendezvous": 16600,
                  "undock": 19800, "return": 151200, "landing": 8300}


# WHERE TO BEGIN.  A scenario starts at its first snapshot; a person who wants the action, not the hours of floating before
# it, can name a later one.  (id, what you get, snapshot in the set, the driver's --from stage, seconds left to fly, and the --to it needs if any.)  The
# stage is the one that restores that snapshot (a stage restores the capture before it); seconds are measured from the
# runs (rendezvous: GMT of each snapshot to the hard mate at 138/10:42:31; landing: capture times of a full run to the
# wheels stopped).  A start whose snapshot is not in your set is not offered.
# No landing start later than OPS 301: a snapshot taken after the OPS 2 -> 3 transition holds OPS 3 code, which the snapshot archive
# (opened at the OPS 2 level) must not carry.
STS134_STARTS = {
    "rendezvous": [
        ("uplink", "the ground uplink on flight day 3, the ISS still hours away (the whole rendezvous)",
         "ST4-rndz-dock-T1no136/sts134r-uplink", "RNDZNAV", 16600, None),
        ("arrival", "ARRIVAL, after the last mid-course correction, closing on the ISS",
         "ST4-rndz-dock-T1no136/sts134r-arrival", "RBAR", 5500, None),
        ("rpm", "the R-bar pitch maneuver (RPM), the ISS close enough to see",
         "ST4-rndz-dock-T1no136/sts134r-rbar", "RPM", 4400, None),
        ("vbar", "on the V-bar, the final approach",
         "ST4-rndz-dock-T1no136/sts134r-vbar", "HOLD", 2300, None),
        ("dock30", "30 feet out, the last stretch to the hard mate",
         "ST4-rndz-dock-T1no136/sts134r-dock30", "DOCK", 1200, None),
    ],
    "landing": [
        ("ops301", "OPS 301 at TIG minus 75 minutes, the deorbit preparations (the whole descent)",
         "ST5-deorbit-prep/sts134r-pre-ops301", "DEORBIT", 8300, None),
    ],
}


# WHO FLIES (pilotmode.py): the choices a scenario offers for what a crew would fly by hand.  A landing has the flight software's own
# autoland as well as the piloting app and a person; rendezvous, docking and undocking (PASS does not do those) have no "pass".
# The wizard's names -- pass (the flight software), wizard (the piloting app), pilot (you) -- and the drivers' --pilot-mode names.
LANDING_MODES = ("pass", "wizard", "pilot")
PROXOPS_MODES = ("wizard", "pilot")
PILOT_DRIVER_MODE = {"pass": "auto", "wizard": "app", "pilot": "manual"}
PILOT_OLD_NAMES = {v: k for k, v in PILOT_DRIVER_MODE.items()}


def site_choices(sc):
    """[(code, name)] the scenario's own site table offers, or None where the user names any site in the tape's runway table (TAL on
    STS-134 and STS-81).  A bare code means nothing to a person who has not memorised them: the question names every choice."""
    if not sc.get("site_table"):
        return None
    try:
        tbl = json.load(open(os.path.join(SITES, sc["site_table"])))["sites"]
    except (OSError, ValueError, KeyError):
        return None
    return [(code, ent.get("name", "")) for code, ent in tbl.items()]


def site_question(sc):
    """The setting's line, short like the others: the codes only; the names are listed apart, by site_list()."""
    ch = site_choices(sc)
    if not ch:
        return OPTIONS["site"][0]
    what = "TAL landing site" if "tal" in sc.get("site_table", "") else "East Coast landing field"
    return "%s (%s)" % (what, " ".join(c for c, _ in ch))


def site_list(sc):
    """The multiple-choice list that goes with site_question, one choice a line; [] where there is none."""
    ch = site_choices(sc)
    return [] if not ch else ["  %-5s %s" % (c, n) for c, n in ch]


def pilot_question(sc):
    """'who flies it: pass, wizard, or pilot', or 'who flies it: wizard or pilot': the choices this scenario offers."""
    m = list(sc.get("modes", ("pass",)))
    return "who flies it: " + (" or ".join(m) if len(m) <= 2 else ", ".join(m[:-1]) + ", or " + m[-1])


def duration_text(secs):
    """'45 minutes', '1 hour 15 minutes', '4.6 hours', '42 hours'."""
    if secs < 5400:
        return "%d minutes" % (round(secs / 300.0) * 5 if secs >= 600 else round(secs / 60.0))
    h = secs / 3600.0
    if h >= 72:
        return "%.1f days" % (h / 24.0)
    return "%.1f hours" % h if h < 10 else "%d hours" % round(h)


def scenario_table():
    t = {}
    t["ipl"] = dict(
        title="IPL: load the flight software from the tape, one GPC to OPS 9 (about 6 minutes; needs no snapshot)",
        need="ipl", snap=None, capture=None, driver="fly_sts134.py",
        args=[], stop=("--to", ["IPL", "UPLINK", "IMU"], "IPL"), logsfx="", opts=COMMON,
        crts_default=1, portview_default=False, input_default="none",
        note="On the pad, nothing flying.  Starts from the bare machine: IPL, the launch-day NBAT, GSE polling.  Stopping after\n"
             "UPLINK or IMU carries on through the day-of-launch uplink or the IMU alignment, as 'prelaunch' does from a snapshot.")
    t["prelaunch"] = dict(
        title="Pre-launch: the day-of-launch uplink and IMU alignment (about 50 minutes, on the pad)",
        need="orbit", snap="IPL-eq-T1-no136/sts134-ipl", capture="sts134-ipl", driver="fly_sts134.py",
        args=["--from", "UPLINK"], stop=("--to", ["IMU"], "IMU"), logsfx="", opts=COMMON,
        crts_default=1, portview_default=False, input_default="none",
        note="Ends with the vehicle gyrocompassed on the pad.  A vehicle left there can launch by 'launch' once its snapshot is taken.")
    # THE SNAPSHOT'S DAY-OF-LAUNCH LOADS ARE NOT THE CURRENT ONES: sts134-imu was captured after the OPS 9 uplink, so a launch from
    # it re-uplinks the DOLILU (--reuplink, before OPS 101).  Without it the 2026-12-07 pitch table, QPOLY and TREF (ledger #370)
    # never reach the vehicle, and on the current model the old loads set off adaptive throttling (a 67% bucket; flown 72%).
    t["launch"] = dict(
        title="Launch and ascent, from OPS 101 (the countdown from T-19 minutes) to orbit",
        need="launch", snap="ST6-prelaunch-T1no136/sts134-imu", capture="sts134-imu", driver="fly_sts134.py",
        args=["--from", "COUNT", "--reuplink"], stop=("--to", ["TERMINAL", "ASCENT", "OMS2", "OPS2"], "OPS2"), logsfx="", opts=COMMON,
        note="OPS 101 to liftoff to OMS 2 and OPS 2.")
    t["rtls"] = dict(
        title="Return to launch site: a main engine fails during ascent, the crew aborts, and lands at KSC",
        need="launch", snap="ST6-prelaunch-T1no136/sts134-imu", capture="sts134-imu", driver="fly_sts134.py",
        args=["--from", "COUNT", "--reuplink", "--abort", "RTLS", "--land-time", "1800"], stop=("--to", ["LAND"], "LAND"), logsfx="",
        opts=COMMON + ["engine", "failat", "runway", "pilot"], modes=LANDING_MODES, env_sites="ksc-navaids.txt",
        note="Fly the whole abort, from the count to the wheels stopped.")
    t["tal"] = dict(
        title="Transoceanic abort landing at Zaragoza: a main engine fails, the crew aborts, and lands in Spain",
        need="launch", snap="ST6-prelaunch-T1no136/sts134-imu", capture="sts134-imu", driver="fly_sts134.py",
        args=["--from", "COUNT", "--reuplink", "--abort", "TAL", "--abort-site", "ZZA", "--land-time", "1800", "--incorporate-at-land",
              "--gps-auto-at-land"], stop=("--to", ["LAND"], "LAND"), logsfx="", opts=COMMON + ["engine", "failat", "site", "pilot"],
        env_sites="zza-navaids.txt", failat_default=290.0, modes=LANDING_MODES,
        note="Fly the whole abort, from the count to the wheels stopped.")
    # ATO (2026-12-27): one main engine fails between Press to ATO (10.8 kft/s inertial velocity, ASC/134 FB 2-46) and Press to MECO (14.6); PASS
    # retargets MECO to its ATO target set, the crew selects ATO, and OMS 1 and OMS 2 (PASS's own ATO targets) make the orbit.  Ends in OPS 201.
    t["ato"] = dict(
        title="Abort to orbit: a main engine fails late in ascent, the crew selects ATO, and two OMS burns make a safe orbit",
        need="launch", snap="ST6-prelaunch-T1no136/sts134-imu", capture="sts134-imu", driver="fly_sts134.py",
        args=["--from", "COUNT", "--reuplink", "--abort", "ATO"], stop=("--to", ["OMS2", "OPS2"], "OPS2"), logsfx="",
        opts=COMMON + ["engine", "failat"], failat_default=330.0,
        note="Fly the abort from the count to OPS 201 after OMS 2.  The failure time sets the orbit the burns reach.")
    # NOT YET FLOWN on STS-134 (2026-12-27): the sites' failure times are those that reached each field on the STS-117 flight data, to be measured
    # here (tools/sites/sts134-ecal-sites.json).  Wilmington and Atlantic City have only "probable bailout" regions in the Ascent Checklist and are not offered.
    t["ecal"] = dict(
        title="East Coast abort landing: two main engines fail, the crew aborts to a field on the US East Coast and lands there",
        need="launch", snap="ST6-prelaunch-T1no136/sts134-imu", capture="sts134-imu", driver="fly_sts134.py",
        args=["--from", "COUNT", "--reuplink", "--abort", "ECAL", "--abort-site", "NKT", "--land-time", "2400", "--incorporate-at-land",
              "--gps-auto-at-land"], stop=("--to", ["LAND"], "LAND"), logsfx="", opts=COMMON + ["site", "pilot"], modes=LANDING_MODES,
        site_table="sts134-ecal-sites.json", site_default="NKT", navaids_fixed=True,     # no FLY_TACAN: OV-105 has three GPS and no TACAN (SPEC 50 ITEMS 19-21 are an ILLEGAL ENTRY there, GKFHOR.hal case 8)
        env_sites="sts134-abort-navaids-tacan.txt", flight_s=3400,
        note="Fly the whole abort, from the count to the wheels stopped.  The failure times are those that reach each field; the crew navigates "
             "with GPS alone (Endeavour has three receivers and no TACAN), and flies the straight-in downmode at Oceana.")
    t["rendezvous"] = dict(
        title="Rendezvous with the ISS and docking, from the ground uplink on flight day 3 to the hard mate",
        need="orbit", snap="ST4-rndz-dock-T1no136/sts134r-uplink", capture="sts134r-uplink", driver="fly_return.py",
        args=["--from", "RNDZNAV", "--targets", TARGETS], stop=("--to", ["DOCK"], "DOCK"), logsfx="", opts=COMMON + ["predictor", "pilot"],
        modes=PROXOPS_MODES, pilot_default="wizard", crts_default=4, views_default="front,up,left,right,cctv,rpop",
        note="About 4.6 hours of flight time.  'pilot' chooses who flies the close-in legs (R-bar, the pitch maneuver, the fly-around, the V-bar, "
             "the hold and the final approach to the hard mate) with the hand controllers: wizard (the piloting app) or pilot (you; the burns and trims before "
             "them, and the cue-card keystrokes, stay the program's).")
    t["undock"] = dict(
        title="Undocking and fly-around, from the hatch closed to the separation burn SEP3",
        need="orbit", snap="ST3b-undock-return/sts134r-start", capture="sts134r-start", driver="fly_undock.py",
        args=["--from", "SEPCFG", "--targets", TARGETS_UNDOCK], stop=("--to", ["SEP3"], "SEP3"), logsfx="",
        opts=COMMON + ["predictor", "pilot"], modes=PROXOPS_MODES, pilot_default="wizard", crts_default=4,
        views_default="front,up,left,right,aft,cctv,rpop",
        note="About 5.5 hours of flight time.  'pilot' chooses who flies the undocking pulses, the burns and trims of the fly-around and the "
             "separation burns with the hand controllers (and the fly-around's pitch with the aft RHC): wizard (the piloting app) or pilot (you; the DAP "
             "and switch changes and the cue-card keystrokes stay the program's).")
    t["return"] = dict(
        title="Return coast: from the separation burn SEP3, through the days on orbit, to the deorbit preparations (ORBIT)",
        need="orbit", snap="ST3b-undock-return/sts134r-sep3", capture="sts134r-sep3", driver="fly_return.py",
        args=["--from", "COAST", "--targets", TARGETS_UNDOCK], stop=("--to", ["READY", "ORBIT"], "ORBIT"), logsfx="",
        opts=COMMON,
        note="About 42 hours of flight time (flown at the rate you choose, with the crew's recorded events and the "
             "ground's state-vector uplinks); it ends with the vehicle ready for 'landing'.")
    t["landing"] = dict(
        title="Deorbit, entry and landing at KSC, from OPS 301 (TIG minus 75 minutes) to the wheels stopped",
        need="landing", snap="ST5-deorbit-prep/sts134r-pre-ops301", capture="sts134r-pre-ops301", driver="fly_return.py",
        args=["--from", "DEORBIT", "--targets", TARGETS_UNDOCK], stop=("--to", ["EXEC", "ENTRY", "LAND"], "LAND"), logsfx="",
        opts=COMMON + ["runway", "pilot"], modes=LANDING_MODES, also=[("ST5-deorbit-prep/sts134r-orbit", "sts134r-orbit")],
        resume_env="RETURN_RESUME_FROM",
        note="About 2.3 hours of flight time.")
    t["coast"] = dict(
        title="Coast on orbit: start at a time you name (flown from the nearest snapshot before it; the wait is shown once you name the time)",
        need="orbit", snap=None, capture=None, driver=None, args=[], stop=None, logsfx="", opts=COMMON + ["when"],
        note="No scripted burns or uplinks: the vehicle flies on as it was left.")
    t["manual"] = dict(
        title="Start only: restore a snapshot and run, with no scripted actions (OPS 2 on orbit, OPS 3 before entry, or the pad)",
        need="orbit", snap=None, capture=None, driver=None, args=[], stop=None, logsfx="", opts=COMMON + ["snapshot"],
        note="Nothing is keyed, burned or uplinked for you: the vehicle is as the snapshot left it and everything after that is yours "
             "(the OPS 301 snapshot is the one to key OPS 301 from; the pre-launch one to key OPS 101 from).")
    # How long each takes to fly, in simulated seconds.  The simulation runs in real time at rate 1, so this is also the
    # time you will wait; a videoed run is usually cut down, and these are not.  Measured from the runs (the snapshot
    # to the stop point): launch 12:37:28 -> OPS 2 about 73 min; RTLS 2484 s and TAL 3358 s to the wheels stopped.
    for k, secs in FLIGHT_SECONDS.items():
        t[k]["flight_s"] = secs
        if "(about" not in t[k]["title"]:
            t[k]["title"] += " (about %s at rate 1)" % duration_text(secs)
    return t


# The scenario menu's short names; the running time (at rate 1) follows where the scenario has one.
MENU_NAMES = {"ipl": "IPL", "prelaunch": "Pre-launch", "launch": "Launch and ascent", "rtls": "Return to launch site abort (RTLS)",
              "tal": "Transoceanic abort landing (TAL)", "ato": "Abort to orbit (ATO)", "ecal": "East Coast abort landing (ECAL)", "coast": "Coast on orbit", "rendezvous": "Rendezvous and docking",
              "undock": "Undocking and fly-around", "return": "Return coast to the deorbit preparations",
              "landing": "Deorbit, entry and landing", "manual": "Start only (no scripted actions)"}


def coast_span():
    """About how long the coast is: from the earliest snapshot on orbit (the end of launch and ascent) to the one the rendezvous starts
    from, in seconds (None if the set cannot be read)."""
    try:
        rows = snapshot_rows()
    except SystemExit:
        return None
    first = [row_seconds(r, False) for r in rows if not r["set"].startswith(("IPL", "ST6"))]
    first = [t for t in first if t is not None]
    rndz = next((r for r in rows if STARTS.get("rendezvous") and r["name"] == STARTS["rendezvous"][0][2]), None)
    t = row_seconds(rndz, False) if rndz else None
    return t - min(first) if first and t is not None and t > min(first) else None


def menu_text(k):
    sc = SCENARIOS[k]
    name = MENU_NAMES.get(k, sc["title"])
    secs = sc.get("flight_s") or (coast_span() if k == "coast" else None)
    if secs:
        return "%s (%s%s)" % (name, "", duration_text(secs))
    return name


STS134_ORDER = ["ipl", "prelaunch", "launch", "rtls", "tal", "ato", "ecal", "coast", "rendezvous", "undock", "return", "landing", "manual"]


def manual_ops(row):
    """(what the snapshot is, the volume capability it needs): the manual start's list."""
    n, st = row["name"], row["set"]
    if st.startswith("IPL"):
        return "OPS 9, just loaded", "ipl"
    if st.startswith("ST6"):
        return "OPS 9 on the pad (key OPS 101 yourself)", "launch"
    if st.startswith("ST1"):
        return "OPS 2, just after ascent", "launch"
    if st.startswith("ST5") and n.endswith("pre-ops301"):
        return "OPS 2, ready for OPS 301 (key OPS 3 yourself)", "landing"
    if st.startswith("ST5"):
        return "OPS 2", "landing"
    return "OPS 2", "orbit"


def manual_choices(rows):
    """[(name, text)]: the snapshots a manual start may begin at, in flight order."""
    out = []
    for r in rows:
        what, _ = manual_ops(r)
        t = row_seconds(r, True)
        out.append((r["name"], "%s   %s   (MET %s)" % (r["name"], what, r.get("met") or "-"), 0 if r["set"].startswith(("IPL", "ST6")) else 1, 0 if t is None else t))
    out.sort(key=lambda x: (x[2], x[3]))
    return [(n, text) for n, text, _, _ in out]


def scenarios_for(combo):
    """(the scenario table, the order) of a combo: STS-134's, with the combo's own entries replacing or removing (None) some."""
    table = scenario_table()
    order = list(combo.get("order", STS134_ORDER))
    for k, over in (combo.get("scenarios") or {}).items():
        if over is None:
            table.pop(k, None)
        elif k in table:
            over = dict(over)
            if "opts" in over and over["opts"] is None:         # the same options as the STS-134 scenario less the ones it does not offer
                del over["opts"]
                if over.pop("no_runway", True) and k == "landing":
                    table[k]["opts"] = [x for x in table[k]["opts"] if x != "runway"]
            table[k].update(over)
        else:
            table[k] = dict(over)
    # Include mission-specific option lists as well as COMMON.
    for scenario in table.values():
        opts = list(scenario["opts"])
        if "station" in opts:
            opts.insert(opts.index("station") + 1, "ambience")
            scenario["opts"] = opts
    return table, [k for k in order if k in table]


use_combo(WM.MISSIONS[0], WM.MISSIONS[0]["combos"][0])


# ---------------------------------------------------------------- settings (per scenario)
def load_settings():
    try:
        return json.load(open(SETTINGS))
    except (OSError, ValueError):
        return {}


def save_settings(s):
    try:
        os.makedirs(LOCAL, exist_ok=True)
        json.dump(s, open(SETTINGS, "w"), indent=1)
    except OSError as e:
        print("(settings not saved: %s)" % e)


def visible(sc, mine):
    """The settings worth showing: not the portview ones when there are no views, not the hotkeys with no hand controller,
    not a stop with only one choice."""
    keep = [k for k in sc["opts"] if (mine.get("portview") or k not in ("views", "starcore", "stargain"))
            and (mine.get("input") != "none" or k != "keys")]
    if sc["stop"] and len(sc["stop"][1]) > 1:
        keep.append("stop")
    return keep


def defaults_for(sc):
    d = {k: OPTIONS[k][2] for k in sc["opts"]}
    for k in sc["opts"]:
        if k + "_default" in sc:
            d[k] = sc[k + "_default"]
    if "stop" in sc and sc["stop"]:
        d["stop"] = sc["stop"][2]
    if "stop" not in d and sc["stop"]:
        d["stop"] = sc["stop"][2]
    return d


# ---------------------------------------------------------------- asking
class Back(Exception):
    """B (or b) at any prompt: return to the preceding menu."""


class Asker:
    def __init__(self, yes, presets):
        self.yes = yes
        self.stage = "mission"                  # where B goes back from: mission, scenario or later
        self.presets = presets                  # --set key=value, applied after the remembered values

    def ask(self, prompt, default, kind=str, choices=None, clearable=False):
        shown = ("yes" if default else "no") if kind is bool else default
        if self.yes:
            return default
        while True:
            try:
                raw = input("%s [%s]: " % (prompt, shown)).strip()
            except EOFError:
                sys.exit("\nflightwizard: no answer (standard input closed)")
            if raw.lower() == "q":
                print("flightwizard: quit")
                sys.exit(0)
            if raw.lower() == "b" and self.stage != "mission":      # the mission menu is the first: nothing to go back to
                raise Back()
            if raw == "":
                return default
            # A BLANK ANSWER KEEPS THE REMEMBERED VALUE, so a text setting once given (a layout,
            # a hotkey file) could not be taken away again; "-" clears it (owner, 2026-11-19).
            if raw == "-" and clearable:
                return ""
            try:
                if kind is bool:
                    if raw.lower() in ("y", "yes", "1", "true"):
                        return True
                    if raw.lower() in ("n", "no", "0", "false"):
                        return False
                    raise ValueError
                v = kind(raw)
                if choices and v not in choices:
                    raise ValueError
                return v
            except ValueError:
                print("  not understood%s" % (": one of %s" % ", ".join(map(str, choices)) if choices else ""))


def coerce(key, text):
    kind = OPTIONS[key][1]
    if kind is bool:
        return text.lower() in ("y", "yes", "1", "true", "on")
    return kind(text)


# ---------------------------------------------------------------- volumes
def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def plain_volumes():
    """{sha256: path} of the unencrypted volumes found."""
    found = {}
    skip = {"local", "examples", "portview", "textures", "__pycache__"} | {c["snapshot_folder"] for m in WM.MISSIONS for c in m["combos"]}
    for top in (os.path.join(LOCAL, "tapes"), HERE):
        for dp, dn, fn in os.walk(top):          # also the folders an unpacker makes (OI340700-OPS1/), two levels down
            dn[:] = [] if os.path.relpath(dp, top).count(os.sep) >= 1 else sorted(d for d in dn if d not in skip)
            for f in sorted(fn):
                if f.lower().endswith(".mmv"):
                    p = os.path.join(dp, f)
                    try:
                        found.setdefault(sha256_of(p), p)
                    except OSError:
                        pass
    return found


try:
    import py7zr
except ImportError:
    sys.exit("flightwizard: the Python module py7zr is needed (it opens the encrypted archives):  pip install py7zr")


def dev_password(path):
    import snapshot_bundle
    return snapshot_bundle.dev_password(path)


def archive_opens(path, pw):
    try:
        with py7zr.SevenZipFile(path, password=pw) as z:
            z.getnames()
        return True
    except Exception:
        # py7zr has no clean wrong-password error: on an encrypted header it raises LZMAError, TypeError, CrcError, ...
        return False


class Volumes:
    """Chooses the volume for a scenario; remembers the password for the length of this run only."""

    def __init__(self, tapes_dir=None):
        self.pw = os.environ.get("YAGPC_TAPE_PASSWORD")
        self.opened = {}                       # archive name -> True/False, for this password
        self.home = tapes_dir or HERE

    def archive_path(self, name):
        return os.path.join(self.home, name)

    def password(self):
        if self.pw is None:
            self.pw = getpass.getpass("password for the encrypted volumes: ")
        return self.pw

    def open_tier(self):
        """The first archive, in OPS1, OPS3, OPS2, OPS0 order, that the password opens; (name, path) or None.
        A developer's environment password for the archive (snapshot_bundle.dev_password) is tried first and the
        prompt only if it is absent or does not open it; self.pw is left holding the password that did."""
        for name in PASSWORD_ORDER:
            path = self.archive_path(name)
            if not os.path.isfile(path):
                continue
            dev = dev_password(path)
            if dev and archive_opens(path, dev):
                self.pw = dev
                return name, path
            if archive_opens(path, self.password()):
                return name, path
        return None

    def choose(self, need, accepted, asker):
        """-> (tier dict, tape argument, env for the child, how).  `accepted`: the digests the snapshot runs on."""
        fits = [t for t in TIERS if (need == "ipl" or need in t["has"]) and t["sha"] in accepted]
        if not fits:
            sys.exit("flightwizard: no volume both runs these snapshots and has what this scenario needs (%s)" % need)
        plain = plain_volumes()
        for t in fits:
            if t["sha"] in plain:
                return t, plain[t["sha"]], {}, "the unencrypted copy %s" % plain[t["sha"]]
        # only the encrypted ones: the password says which tier the user holds
        got = self.open_tier()
        if got is None:
            sys.exit("flightwizard: the password opens none of %s" % ", ".join(PASSWORD_ORDER))
        name, path = got
        tier = next((t for t in TIERS if t["archive"] == name), None)
        print("The password opens %s%s." % (name, " -- tier %s: %s" % (tier["name"], tier["text"]) if tier else " (the boot volume)"))
        if tier is None or tier not in fits:
            held = tier["name"] if tier else "OPS0"
            sys.exit("flightwizard: that tier (%s) cannot fly this scenario%s.  Needed: one of %s." % (
                held, "" if tier is None or tier["sha"] in accepted else " from these snapshots",
                ", ".join(t["name"] for t in fits)))
        print("(the volume is unpacked once to local/tapes/%s.mmv for the simulator to read)" % tier["name"])
        out = self.save_plain(tier, path)
        if not out:
            sys.exit("flightwizard: could not unpack %s" % path)
        return tier, out, {}, "the unencrypted copy %s (unpacked from %s)" % (out, path)

    def save_plain(self, tier, path):
        os.makedirs(os.path.join(LOCAL, "tapes"), exist_ok=True)
        out = os.path.join(LOCAL, "tapes", tier["name"] + ".mmv")
        with tempfile.TemporaryDirectory() as tmp:
            with py7zr.SevenZipFile(path, password=self.pw) as z:
                z.extractall(tmp)
            allf = [os.path.join(dp, f) for dp, _, fs in os.walk(tmp) for f in fs]
            mm = [f for f in allf if f.lower().endswith(".mmv")] or allf
            data = open(mm[0], "rb").read() if len(mm) == 1 else b""
            # what else the archive carries (an OI-30 mission's address table, COMBO["extras"]) goes beside the volume
            for f in allf:
                if f not in mm and os.path.basename(f) in COMBO.get("extras", {}):
                    shutil.copyfile(f, os.path.join(LOCAL, "tapes", os.path.basename(f)))
        if hashlib.sha256(data).hexdigest() != tier["sha"]:
            print("(not saved: the archive did not give the expected volume)")
            return False
        open(out, "wb").write(data)
        print("saved %s" % out)
        return out


# ---------------------------------------------------------------- snapshots
def snapshot_rows():
    """The index rows of the snapshots available: unpacked directories first, else the archive's index."""
    import snapshot_bundle as sb
    held = [d for d in SNAPSHOT_DIRS if os.path.isdir(d) and sb.snapshots_under(d)]
    if held:
        rows, where = sb.build_index(held[:1])
        for r in rows:
            r["_dir"] = where[r["name"]]
        return rows
    idx = os.path.join(os.path.dirname(SNAPSHOT_ARCHIVE), COMBO.get("snapshot_index", "snapshot-index.json"))
    if os.path.isfile(SNAPSHOT_ARCHIVE) and os.path.isfile(idx):
        return json.load(open(idx))["snapshots"]
    sys.exit("flightwizard: no snapshots.  Put the snapshot archive %s and its %s in\n"
             "  %s\n  (or unpack %s there with your usual unpacker: the folder it makes, %s/, is found.)"
             % (COMBO["snapshot_archive"], COMBO.get("snapshot_index", "snapshot-index.json"), os.path.dirname(SNAPSHOT_ARCHIVE), COMBO["snapshot_archive"], COMBO["snapshot_folder"]))


def accepted_digests(row):
    return {row["tapeSha256"]} | set(row.get("tapeSha256Also") or [])


def parse_when(text, rows):
    """'DDD/HH:MM[:SS]' is GMT; 'M' + that is MET.  -> GMT as (day, seconds)."""
    t = text.strip().upper()
    met = t.startswith("M")
    if met:
        t = t[1:]
    m = re.fullmatch(r"(\d+)/(\d+):(\d+)(?::(\d+(?:\.\d*)?))?", t)
    if not m:
        sys.exit("flightwizard: a time looks like 138/06:30:00 (GMT) or M001/17:15:00 (MET)")
    day, h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3)), float(m.group(4) or 0)
    return met, day * 86400 + h * 3600 + mi * 60 + s


def met_when(text):
    return text.strip().upper().startswith("M")


def row_seconds(row, met):
    key = "met" if met else "gmt"
    t = row.get(key)
    if not t:
        return None
    m = re.fullmatch(r"(-?)(\d+)/(\d+):(\d+):(\d+(?:\.\d*)?)", t)
    sec = int(m.group(2)) * 86400 + int(m.group(3)) * 3600 + int(m.group(4)) * 60 + float(m.group(5))
    return -sec if m.group(1) else sec


def pick_manual(rows, name, asker):
    """The manual start's snapshot row: the one named, else asked from the list."""
    choices = manual_choices(rows)
    names = [n for n, _ in choices]
    if not name:
        print("Where to start?")
        for n, text in choices:
            print("  " + text)
        name = asker.ask("Snapshot", names[0], str, names)
    if name and name not in names:                  # the part after the set's name will do when only one snapshot has it
        short = [n for n in names if n.rsplit("/", 1)[-1] == name]
        if len(short) == 1:
            name = short[0]
        elif len(short) > 1:
            sys.exit("flightwizard: %s is in more than one set; say which: %s" % (name, ", ".join(short)))
    if name not in names:
        sys.exit("flightwizard: no snapshot %s in your snapshot set (--set snapshot=NAME; the names: %s)" % (name, ", ".join(names)))
    return next(r for r in rows if r["name"] == name)


def coast_snapshot(rows, text):
    met, target = parse_when(text, rows)
    # a coast on orbit: the sets that are the vehicle on orbit (not the pre-launch ones, which are on the pad)
    best = None
    for r in rows:
        if r["set"].startswith(("IPL", "ST6")):
            continue
        s = row_seconds(r, met)
        if s is not None and s <= target and (best is None or s > best[0]):
            best = (s, r)
    if best is None:
        sys.exit("flightwizard: no snapshot on orbit at or before that time")
    return best[1], target - best[0]


def stage_snapshot(row, dest, pw_holder, asker):
    """Put snapshot `row` in directory `dest`; returns dest."""
    import snapshot_bundle as sb
    if row.get("_dir"):
        if os.path.exists(dest):
            shutil.rmtree(dest)
        shutil.copytree(row["_dir"], dest)
        return dest
    with tempfile.TemporaryDirectory() as tmp:
        try:
            dev = sb.dev_password(SNAPSHOT_ARCHIVE)     # the developer's environment, if any; the prompt otherwise
            if dev:
                try:
                    pw = dev
                    src = sb.extract_one(SNAPSHOT_ARCHIVE, row["name"], tmp, pw)
                except SystemExit:
                    dev = None
            if not dev:
                pw = (pw_holder.pw or os.environ.get("YAGPC_SNAPSHOT_PASSWORD")
                      or getpass.getpass("password for the snapshot archive: "))
                src = sb.extract_one(SNAPSHOT_ARCHIVE, row["name"], tmp, pw)
        except SystemExit:
            pw = getpass.getpass("password for the snapshot archive (the volumes' did not open it): ")
            src = sb.extract_one(SNAPSHOT_ARCHIVE, row["name"], tmp, pw)
        if os.path.exists(dest):
            shutil.rmtree(dest)
        shutil.move(src, dest)
    return dest


# ---------------------------------------------------------------- the command
def env_prefix(env):
    return " ".join("%s=%s" % (k, shlex.quote(v)) for k, v in env.items() if k != "YAGPC_TAPE_PASSWORD")


def build(scn_id, sc, o, tape, run, base, row, rows, env_extra):
    """-> (argv, env, cwd)."""
    env = dict(env_extra)
    if o.get("ambience"):
        env["NSTS_ENV_AUDIO"] = "1"
    size = int(round(768 * float(o.get("size", 50)) / 100.0))
    if sc["driver"] is None:                      # the coast viewer: simulatePASS itself
        # a restored vehicle model needs these on (simulatePASS says so when they are missing); the MET epoch is the
        # snapshot's own: its GMT less its MET
        env.update({"YAGPC_VEHDYN": "1", "YAGPC_MDM_DEVICES": "1"})
        if row.get("_dir") and os.path.isfile(os.path.join(row["_dir"], "vehicle.json")):
            env["YAGPC_MTU_MET_EPOCH"] = "%.3f" % json.load(open(os.path.join(row["_dir"], "vehicle.json")))["metEpoch"]
        elif row.get("gmtUnix") is not None and row_seconds(row, True) is not None:
            env["YAGPC_MTU_MET_EPOCH"] = "%.3f" % (row["gmtUnix"] - row_seconds(row, True))
        if scn_id == "manual":
            env.update(sc.get("env", {}))               # the build's own settings (OI-30's ADTA release), as the drivers set them
        argv = [sys.executable, "-u", os.path.join(HERE, "simulatePASS.py"), "--gpcs", "1", "--tape", tape,
                "--snapshot-resume", row["_arg"], "--rt-factor", "%g" % float(o["rate"]), "--port-base", str(base),
                "--logs", os.path.join(run, "logs"), "--snapshot-dir", run, "--size", str(size), "--crts", str(o["crts"])]
        if o.get("portview"):
            argv += ["--portview-views", o["views"]]
        else:
            argv += ["--no-portview"]
        for k in ("station", "input"):
            if o.get(k) and o[k] != "none":
                argv += ["--" + k, "all" if o[k] == "both" and k == "station" else o[k]]
        if o.get("keys"):
            argv += ["--hc-keys", os.path.join(HERE, o["keys"])]
        if o.get("hold"):
            argv += ["--hold-start"]
        if o.get("layout"):
            argv += ["--layout", os.path.join(HERE, o["layout"])]
        star_env(o, env)
        return argv, env, HERE
    argv = [sys.executable, "-u", os.path.join(FLIGHTS, sc["driver"]), "--logs", run, "--tape", tape,
            "--port-base", str(base), "--rate", "%g" % float(o["rate"]), "--size", str(size), "--crts", str(o["crts"])]
    argv += sc["args"]
    if sc["stop"]:
        # A REMEMBERED STOP NO LONGER OFFERED gives way to the default: the
        # rendezvous used to stop at STAY, and its saved settings kept it there.
        stop = o.get("stop") if o.get("stop") in sc["stop"][1] else sc["stop"][2]
        argv += [sc["stop"][0], stop]
    if o.get("portview"):
        argv += ["--portview", "--portview-views" if sc["driver"] == "fly_sts134.py" else "--views", o["views"]]
    if o.get("input") == "none" and sc["driver"] != "fly_sts134.py":
        # the rendezvous, undocking and return drivers move the THC themselves and stop without a hand-controller window
        print("(this scenario's autopilot moves the hand controllers: input virtual instead of none)")
        o = dict(o, input="virtual")
    for k, flag in (("station", "--station"), ("input", "--input")):
        if o.get(k):
            argv += [flag, "all" if o[k] == "both" and k == "station" else o[k]]
    if o.get("keys"):
        argv += ["--hc-keys", os.path.join(HERE, o["keys"])]
    if o.get("hold"):
        argv += ["--hold-start"]
    if o.get("layout"):
        argv += ["--layout", os.path.join(HERE, o["layout"])]
    if scn_id == "rtls":
        argv += ["--rtls-runway", str(o["runway"])]
    if o.get("pilot") and o["pilot"] != sc.get("pilot_default", "pass") and "pilot" in sc["opts"]:   # who flies it (pilotmode.py); the default is what no option means
        argv += ["--pilot-mode", PILOT_DRIVER_MODE[o["pilot"]]]
    if scn_id == "landing" and "runway" in sc["opts"] and str(o.get("runway")) == "33":
        env["FLY_LANDING_RUNWAY"] = "33"
    if "engine" in o:
        env["YAGPC_SSME_FAIL"] = "%d@%g" % (o["engine"], o["failat"])
    env.update(sc.get("env", {}))
    for fname, var in COMBO.get("extras", {}).items():                  # files the volume's archive carried (unpacked beside the tape)
        if os.path.isfile(os.path.join(LOCAL, "tapes", fname)):
            env[var] = os.path.join(LOCAL, "tapes", fname)
    if sc.get("site_table"):
        # an abort scenario whose sites each need their own setup (the engines' failure times, the sea-level offset of the field, the crew's
        # downmode): one JSON of them under tools/sites (the ECAL sites); the user's site choice picks the entry
        tbl = json.load(open(os.path.join(SITES, sc["site_table"])))["sites"]
        code = (o.get("site") or sc.get("site_default") or next(iter(tbl))).upper()
        ent = tbl.get(code) or sys.exit("flightwizard: no site %s in %s (it has %s)" % (code, sc["site_table"], ", ".join(tbl)))
        argv[argv.index("--abort-site") + 1] = code
        env["YAGPC_SSME_FAIL"] = ent["fail"]
        env["YAGPC_GEOID_DELH_FT"] = "%g" % ent["delh_ft"]
        if ent.get("straight_in"):
            env["FLY_ECAL_STRAIGHTIN"] = "1"
        if ent.get("spdbk"):
            env["FLY_SPDBK_MODE"] = str(ent["spdbk"])                  # the checklist's ECAL LANDING table: speedbrake mode by runway length
        env["YAGPC_NAVAIDS"] = os.path.join(SITES, ent.get("navaids") or sc["env_sites"])
    elif scn_id == "tal" and o.get("site"):
        argv[argv.index("--abort-site") + 1] = o["site"].upper()        # the crew keys it (SPEC 50 ITEM 40, no tape change)
    if scn_id == "tal" and o.get("site") and o["site"].upper() != "ZZA" and not sc.get("navaids_fixed"):
        # another TAL site: the world needs that site's runway, so the file with every site in the tape's table stands in for the
        # Zaragoza-only one (a mission whose navaids file already holds its sites keeps it: navaids_fixed)
        env["YAGPC_NAVAIDS"] = os.path.join(SITES, "sts134-abort-navaids.txt")
    elif sc.get("env_sites") and not sc.get("site_table"):
        env["YAGPC_NAVAIDS"] = os.path.join(SITES, sc["env_sites"])
    if sc["driver"] != "fly_sts134.py":
        env["FLY_DURATION"] = "60000"
        if o.get("predictor"):
            env["NSTS_RPOP_PREDICTOR"] = o["predictor"]
    else:
        env["FLY_DURATION"] = "60000"
    if sc.get("resume_env"):
        env[sc["resume_env"]] = os.path.join(run, sc["capture"])
    star_env(o, env)
    return argv, env, FLIGHTS


def star_env(o, env):
    """portview's --star-core and --star-gain, through the environment the drivers and simulatePASS pass on (0 = not set),
    and its window size: the same percentage as the displays', with 50% the 368 simulatePASS gives portview by default.
    (Its frame rate and reduced lighting are set in portview's Controls window, which remembers them.)"""
    if o.get("portview"):
        env["NSTS_PORTVIEW_SIZE"] = str(int(round(368 * float(o.get("size", 50)) / 50.0)))
        for key, var in (("starcore", "NSTS_STAR_CORE"), ("stargain", "NSTS_STAR_GAIN")):
            if float(o.get(key) or 0) > 0:
                env[var] = "%g" % float(o[key])


# ---------------------------------------------------------------- leftover runs
DEFAULT_PORT_BASE = 30000              # the first port base the wizard tries (free_base): the one a --port-base-less run, and --clean, mean


def _is_wrapper(cmd):
    """True for the command line of a shell, `timeout`, `nohup`, `env` or `time` that only wraps a run: its first word, without any directory
    (either separator) or quotes or `.exe`, is one of them.  Windows lines look like `"C:\\Program Files\\Git\\bin\\bash.exe" -c ...`."""
    exe = re.match(r'\s*"?(.*?\.exe)', cmd, re.I)         # a Windows path may hold spaces: take it up to the first .exe
    if exe:
        first = re.split(r"[\\/]", exe.group(1))[-1].lower()[:-4]
    else:
        m = re.match(r'\s*(?:"([^"]+)"|(\S+))', cmd)
        if not m:
            return False
        first = re.split(r"[\\/]", m.group(1) or m.group(2))[-1].lower()
    return first in ("bash", "sh", "zsh", "dash", "fish", "timeout", "nohup", "env", "time", "sudo")


def run_processes(bases):
    """[(pid, port base, command)] of the processes of simulations: any whose command line has `--port-base N`, N in BASES (a collection of
    numbers).  The wizard itself, its parents and this command's own `ps` are never listed.  Needs `ps`
    (Linux, macOS, WSL), or on Windows PowerShell's Get-CimInstance; an environment-only base (NSTS_BUS_PORT_BASE without the option)
    is not seen."""
    rows, parent = [], {}
    for pid, ppid, cmd in _process_table():
        parent[pid] = ppid
        rows.append((pid, cmd))
    mine, p = set(), os.getpid()
    while p and p not in mine:                      # this process and its ancestors
        mine.add(p)
        p = parent.get(p, 0)
    found = []
    for pid, cmd in rows:
        m = re.search(r"--port-base[= ](\d+)", cmd)
        if not m or pid in mine or cmd.startswith(("ps ", "pgrep ", "pkill ", "grep ")):
            continue
        if _is_wrapper(cmd):                    # a shell or timeout that only wraps a run (bash -c "... --port-base N") is not the run
            continue
        n = int(m.group(1))
        if n in bases:
            found.append((pid, n, cmd))
    return found


def _process_table():
    """[(pid, ppid, command line)] of every process: `ps` on Linux, macOS and WSL; Win32_Process through PowerShell on Windows, where
    the `ps` of Git Bash or MSYS2 lists only its own processes and plain PowerShell has none."""
    if os.name == "nt":
        ps = ("Get-CimInstance Win32_Process | ForEach-Object { '{0} {1} {2}' -f $_.ProcessId, $_.ParentProcessId, "
              "($_.CommandLine -replace '[\\r\\n]', ' ') }")
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], stdout=subprocess.PIPE,
                                 universal_newlines=True).stdout
        except OSError:
            sys.exit("flightwizard: --clean needs PowerShell on Windows")
    else:
        try:
            out = subprocess.run(["ps", "-axo", "pid=,ppid=,command="], stdout=subprocess.PIPE, universal_newlines=True).stdout
        except OSError:
            sys.exit("flightwizard: --clean needs the `ps` command")
    table = []
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            table.append((int(parts[0]), int(parts[1]), parts[2]))
    return table


STARTED = os.path.join(LOCAL, "started-runs.json")     # the port bases of the runs this wizard has started: what --cleanup looks at


def started_bases():
    try:
        with open(STARTED) as f:
            return [r for r in json.load(f) if isinstance(r, dict) and isinstance(r.get("base"), int)]
    except (OSError, ValueError):
        return []


def record_run(base, run):
    """Note a run about to start (its port base and folder), so that --cleanup can find what is left of it however it ended.  Entries
    whose base has nothing running any more are dropped here, so the file stays a few lines long."""
    try:
        live = {n for _, n, _ in run_processes({r["base"] for r in started_bases()})}
    except SystemExit:                                  # no `ps`: keep what is there
        live = {r["base"] for r in started_bases()}
    keep = [r for r in started_bases() if r["base"] in live and r["base"] != base]
    keep.append({"base": base, "run": run, "started": time.strftime("%Y-%m-%d %H:%M:%S")})
    try:
        os.makedirs(LOCAL, exist_ok=True)
        with open(STARTED + ".tmp", "w") as f:
            json.dump(keep, f, indent=1)
        os.replace(STARTED + ".tmp", STARTED)
    except OSError:
        pass


def tone_processes(table=None):
    """[(pid, command)] of caution-and-warning tone players (cwaudio.py: ffplay, afplay, or the paplay/aplay loop, with its watchdog) that
    no running crew panel owns any more -- the tone that sounds on after a simulation has ended.  A tone of a panel still running is left
    alone (MASTER ALARM silences that one)."""
    table = table if table is not None else _process_table()
    parent = {pid: ppid for pid, ppid, _ in table}
    cmd = {pid: c for pid, _, c in table}

    def ancestors(pid):
        seen = []
        p = parent.get(pid, 0)
        while p and p not in seen:
            seen.append(p)
            p = parent.get(p, 0)
        return seen
    marked = {pid for pid, c in cmd.items() if "nsts-cw-audio" in c or "cwaudio-watchdog" in c}
    tones = []
    for pid in cmd:
        chain = [pid] + ancestors(pid)
        if not any(p in marked for p in chain):
            continue
        if any("panelO6.py" in cmd.get(p, "") for p in chain):     # its panel is still up
            continue
        tones.append((pid, cmd[pid]))
    return tones


def clean_runs(port_base, yes):
    """--cleanup (or --clean): end what is left of the simulations this wizard started -- every port base it has recorded starting a run
    on, and its default one -- or, with --port-base, that base alone; and any alarm tone left sounding with no panel to silence it.  The
    driver first, then simulatePASS (SIGINT is how it is asked to quit and clean up), then whatever is left, then SIGKILL for what
    ignores that."""
    import signal
    if port_base is None:
        bases = {DEFAULT_PORT_BASE} | {r["base"] for r in started_bases()}
        where = "the port bases of the runs this wizard started (%s)" % ", ".join(map(str, sorted(bases)))
    else:
        bases = {port_base}
        where = "port base %d" % port_base
    found = run_processes(bases)
    tones = [t for t in tone_processes() if t[0] not in {f[0] for f in found}] if os.name != "nt" else []
    if not found and not tones:
        print("flightwizard: nothing running on %s, and no alarm tone left sounding." % where)
        return 0
    if found:
        print("Running on %s:" % where)
        for pid, n, cmd in sorted(found, key=lambda x: (x[1], x[0])):
            print("  %7d  base %d  %s" % (pid, n, cmd[:110]))
    if tones:
        print("Alarm tone players left without their panel:")
        for pid, cmd in tones:
            print("  %7d  %s" % (pid, cmd[:110]))
    if not yes:
        try:
            if input("End these %d process(es)? [y/N]: " % (len(found) + len(tones))).strip().lower() not in ("y", "yes"):
                print("nothing ended")
                return 1
        except EOFError:
            sys.exit("\nflightwizard: no answer (standard input closed)")

    if os.name == "nt":
        # Windows has no signals to send another process (os.kill with anything but a console event TERMINATES it, so even
        # os.kill(pid, 0) is not a test): ask with taskkill, then force, the whole tree each time.
        def alive(pid):
            return any(p == pid for p, _, _ in _process_table())

        def send(pids, sig):
            for pid in pids:
                subprocess.run(["taskkill", "/PID", str(pid), "/T"] + (["/F"] if sig == "kill" else []),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        SIGTERM = SIGINT = "ask"
        SIGKILL = "kill"
    else:
        def alive(pid):
            try:
                os.kill(pid, 0)
            except OSError:
                return False
            out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], stdout=subprocess.PIPE, universal_newlines=True).stdout
            return bool(out.strip()) and not out.strip().startswith("Z")

        def send(pids, sig):
            for pid in pids:
                try:
                    os.kill(pid, sig)
                except OSError:
                    pass

        SIGTERM, SIGINT, SIGKILL = signal.SIGTERM, signal.SIGINT, signal.SIGKILL

    def wait(pids, secs):
        for _ in range(int(secs * 5)):
            if not any(alive(p) for p in pids):
                return
            time.sleep(0.2)

    if tones:                                   # the players, their shell loops and watchdogs: nothing to ask nicely
        send([t[0] for t in tones], SIGTERM)
        wait([t[0] for t in tones], 2)
        send([t[0] for t in tones if alive(t[0])], SIGKILL)
        left_tones = [t[0] for t in tones if alive(t[0])]
        print("%d alarm tone process(es) ended%s." % (len(tones) - len(left_tones),
              "; %d would not die: %s" % (len(left_tones), " ".join(map(str, left_tones))) if left_tones else ""))
    if not found:
        return 1 if tones and left_tones else 0
    pids = [f[0] for f in found]
    drivers = [f[0] for f in found if re.search(r"(fly_|pilot_)\w*\.py", f[2])]
    sims = [f[0] for f in found if "simulatePASS.py" in f[2]]
    send(drivers, SIGTERM)
    wait(drivers, 2)
    send(sims, SIGINT)
    wait(pids, 5)
    send([p for p in pids if alive(p)], SIGTERM)
    wait(pids, 3)
    left = [p for p in pids if alive(p)]
    send(left, SIGKILL)
    wait(left, 2)
    still = [p for p in pids if alive(p)]
    again = run_processes(bases)
    print("%d process(es) ended%s." % (len(pids) - len(still), "; %d would not die: %s" % (len(still), " ".join(map(str, still))) if still else ""))
    if again:
        print("(%d more have appeared or are left; run --clean again)" % len(again))
    return 1 if still else 0


def free_base(start=30000):
    """A port base none of whose ports (the simulation uses the base and about 40 above it, and the same above base + 100,
    over UDP) is bound by a run already up."""
    import socket
    for base in range(start, 60000, 200):
        socks = []
        try:
            for p in list(range(base, base + 40)) + list(range(base + 100, base + 140)):
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                socks.append(s)
                s.bind(("0.0.0.0", p))
            return base
        except OSError:
            continue
        finally:
            for s in socks:
                s.close()
    return start


def textures_check():
    """(ready, portview's own one-line verdict): 'ready', 'ready, basic (...)' or 'not started -- why'."""
    r = subprocess.run([sys.executable, os.path.join(HERE, "portview.py"), "--check"], cwd=HERE,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
    lines = r.stdout.strip().splitlines()
    return r.returncode == 0, (lines[-1] if lines else "")


def ensure_textures(asker):
    ok, why = textures_check()
    if ok:
        if "basic" in why:                      # the optional archive is not unpacked: the views still work
            print(why + "\n")
        return True
    print("portview cannot start here: its essential files (star catalogue, ephemeris, land/water mask) are not unpacked.")
    if why:
        print("  (" + why + ")")
    print("  Download portview-essential.7z from https://www.ibiblio.org/apollo/Downloads/ and unpack it with your usual\n"
          "  unpacker into %s (the portview-essential/ folder it makes is fine), then run this again.\n"
          "  portview-optional.7z (large) adds the Milky Way, the Blue Marble Earth and the sites' imagery." % HERE)
    return False


MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def imagery_month(month, asker, env):
    """The 500 m Blue Marble for a flight in `month` (portview-bm500-MM.7z, optional).  When that month is not installed, say so, and offer the
    nearest month that is; -> the month to use instead, or None.  NSTS_PORTVIEW_BM500_MONTH already set, or NSTS_PORTVIEW_BM500=off: no
    question."""
    if env.get("NSTS_PORTVIEW_BM500") == "off" or env.get("NSTS_PORTVIEW_BM500_MONTH"):
        return None
    sys.path.insert(0, os.path.join(HERE, "portview"))
    try:
        import convert_bm500 as bm500
    except ImportError:                          # numpy or Pillow missing: portview says so itself
        return None
    have = bm500.months_available()
    if month in have:
        raw, conv = bm500.month_state(month)
        if conv < 32:
            # the pictures are here but not all converted: portview converts the ones it needs in the background, nearest first, and draws the
            # ordinary coarser map where a quarter does not exist yet -- say so BEFORE the run, so nobody expects good terrain and gets crummy terrain
            print("The 500 m imagery for this flight's month, %s: pictures %d/8, converted quarters %d/32.\n"
                  "Where a quarter is not converted the views show the ordinary, coarser map until it is (portview converts them in the\n"
                  "background from the start of the run, nearest first)." % (MONTH_NAMES[month - 1], raw, conv))
            if asker.ask("Convert the whole month now, before the run, so the terrain is complete from the first second (a few minutes per tile)?", False, bool):
                subprocess.call([sys.executable, os.path.join(HERE, "portview", "convert_bm500.py"), "--month", str(month)])
            print()
        return None
    wanted = "portview-bm500-%02d.7z" % month
    print("The 500 m imagery of the Earth for this flight's month, %s, is not installed (%s from\n"
          "https://www.ibiblio.org/apollo/Downloads/, about 360 MB, unpacked into %s)." % (MONTH_NAMES[month - 1], wanted, HERE))
    other = bm500.closest_month(month, have)
    if other is None:
        print("The views use the ordinary, coarser map.\n")
        return None
    print("The closest month installed is %s.  Its snow and vegetation may differ visibly from the coarser %s map around it."
          % (MONTH_NAMES[other - 1], MONTH_NAMES[month - 1]))
    use = asker.ask("Use the %s 500 m imagery instead?" % MONTH_NAMES[other - 1], False, bool)
    print()
    return other if use else None


def layouts():
    return sorted(f for f in os.listdir(HERE) if f.endswith(".layout"))


# ---------------------------------------------------------------- the mission
def choose_mission(a, asker, settings):
    """The wizard begins here: which mission is being simulated.  Then the PASS build and the controls, but only if the mission has more
    than one of either that is known to fly.  Sets the wizard's volumes, snapshot set and scenarios (use_combo) and a.scenario."""
    words = list(a.words)
    m = WM.mission(a.mission) if a.mission else None
    if a.mission and m is None:
        sys.exit("flightwizard: no mission %s (here: %s)" % (a.mission, ", ".join(x["id"] for x in WM.MISSIONS)))
    if m is None and words and WM.mission(words[0]):
        m = WM.mission(words.pop(0))
    a.scenario = words.pop(0) if words else None
    if words:
        sys.exit("flightwizard: too many words: %s" % " ".join(words))
    ready = [x for x in WM.MISSIONS if x["combos"]]
    if m is None:
        if a.scenario:                          # a bare scenario: the mission used last (STS-134 before there were two)
            m = WM.mission(settings.get("_mission", "")) or ready[0]
        elif len(ready) == 1 and len(WM.MISSIONS) == 1:
            m = ready[0]
        else:
            if a.yes:
                sys.exit("flightwizard: name a mission (%s)" % ", ".join(x["id"] for x in ready))
            ents = WM.entries()
            print("Which mission is being simulated?")
            for i, (x, xp, text) in enumerate(ents):
                print("  %d  %s%s" % (i, text, "" if x["combos"] else "   (not available yet)"))
            print("(Q to quit)")
            last = WM.mission(settings.get("_mission", "")) or ready[0]
            lasti = next((i for i, e in enumerate(ents) if e[0] is last and e[1] == settings.get("_pass", e[1])), 0)
            asker.stage = "mission"
            while True:
                m, menu_pid, _ = ents[asker.ask("Number", lasti, int, range(len(ents)))]
                if m["combos"]:
                    break
                print("  %s is not available yet: its volumes and snapshot set are not shipped." % m["id"])
            if a.pass_id is None:
                a.pass_id = menu_pid
    if not m["combos"]:
        sys.exit("flightwizard: %s is not available yet: its volumes and snapshot set are not shipped." % m["id"])
    builds = WM.passes(m)
    pid = a.pass_id
    if pid is None:
        if len(builds) > 1:
            print("%s flies with more than one PASS build:" % m["id"])
            for i, (k, label) in enumerate(builds):
                print("  %d  %s" % (i, label))
            pid = builds[asker.ask("Number", 0, int, range(len(builds)))][0]
        else:
            pid = builds[0][0]
    elif pid not in [b[0] for b in builds]:
        sys.exit("flightwizard: %s has no PASS build %s (here: %s)" % (m["id"], pid, ", ".join(b[0] for b in builds)))
    ctl = WM.controls_for(m, pid)
    cid = a.controls
    if cid is None:
        if len(ctl) > 1:
            print("%s with %s has more than one set of controls:" % (m["id"], pid))
            for i, (k, label) in enumerate(ctl):
                print("  %d  %s" % (i, label))
            cid = ctl[asker.ask("Number", 0, int, range(len(ctl)))][0]
        else:
            cid = ctl[0][0]
    elif cid not in [c[0] for c in ctl]:
        sys.exit("flightwizard: %s with %s has no %s controls (here: %s)" % (m["id"], pid, cid, ", ".join(c[0] for c in ctl)))
    use_combo(m, WM.combo(m, pid, cid))
    if a.scenario and a.scenario not in ORDER:
        sys.exit("flightwizard: %s has no scenario %s (here: %s)" % (m["id"], a.scenario, ", ".join(ORDER)))
    a.mission_changed = settings.get("_mission") != m["id"] or settings.get("_pass", pid) != pid
    settings["_mission"] = m["id"]
    settings["_pass"] = pid
    a.mission_chosen = m["id"]
    a.mission, a.pass_id, a.controls = m["id"], pid, cid        # a B at a later prompt comes back to the scenario menu, not the mission menu


# ---------------------------------------------------------------- main
def scrub_check(folder):
    """--scrub-check: tools/scrub_check.py on the snapshot archives in FOLDER, or beside the wizard."""
    sys.path.insert(0, os.path.join(YAGPC2, "tools"))
    import scrub_check as SC
    if folder:
        folder = os.path.abspath(os.path.expanduser(folder))
        if not os.path.isdir(folder):
            sys.exit("flightwizard: no folder %s" % folder)
    folders = [folder] if folder else [HERE, os.path.join(LOCAL, "snapshots")]

    def ask(prompt):
        return getpass.getpass(prompt)
    return SC.check(WM.MISSIONS, folders, plain_volumes(), ask, volume_folders=[HERE])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("words", nargs="*", metavar="[MISSION] [SCENARIO]",
                    help="skip the menus: the mission (STS-134, STS-81) and/or the scenario; a scenario alone is the last mission's")
    ap.add_argument("--mission", help="the mission (same as naming it first)")
    ap.add_argument("--pass", dest="pass_id", help="the PASS build, when the mission has more than one that flies")
    ap.add_argument("--controls", help="glass or pre-glass, when the mission has both")
    ap.add_argument("--list", action="store_true", help="list the missions and scenarios and exit")
    ap.add_argument("--yes", action="store_true", help="ask nothing: take the remembered (or default) answers")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="an answer given in advance (see --list-options)")
    ap.add_argument("--list-options", action="store_true")
    ap.add_argument("--hand-controllers", action="store_true",
                    help="set up the hand controllers (keyboard keys and/or joysticks) interactively, instead of running a simulation")
    ap.add_argument("--reset", action="store_true", help="put the scenario's answers back to the distribution defaults")
    ap.add_argument("--print", dest="mode", action="store_const", const="print", help="print the command only")
    ap.add_argument("--run", dest="mode", action="store_const", const="run", help="run it only")
    ap.add_argument("--both", dest="mode", action="store_const", const="both", help="print it and run it")
    ap.add_argument("--port-base", type=int, help="the simulator's first TCP port (default: a free one)")
    ap.add_argument("--tapes-dir", help="where the OI340700-OPS*.7z are (default: this directory); for tests")
    ap.add_argument("--no-save", action="store_true", help="do not remember the answers")
    ap.add_argument("--scrub-check", nargs="?", const="", metavar="FOLDER",
                    help="open the encrypted snapshot archives (those in FOLDER; without one, the ones beside the wizard) and "
                         "check that no snapshot's memory holds code its password's tier leaves out; PASS or FAIL, then exit")
    ap.add_argument("--cleanup", "--clean", dest="clean", action="store_true",
                    help="the last resort when something is left running or sounding after a simulation: end what is left of the runs this "
                         "wizard started (every port base it recorded, and its default, %d; or only --port-base N), and any alarm tone that no "
                         "crew panel owns any more.  Lists the processes and asks first unless --yes; starts nothing" % DEFAULT_PORT_BASE)
    a = ap.parse_args()
    if a.scrub_check is not None:
        sys.exit(scrub_check(a.scrub_check))
    if a.clean:
        return clean_runs(a.port_base, a.yes)
    if a.hand_controllers:
        import handcontroller_setup
        handcontroller_setup.main()
        return

    if a.list or a.list_options:
        for m in WM.MISSIONS:
            if not m["combos"]:
                print("%s -- not available yet (its volumes and snapshot set are not shipped)\n" % m["title"])
                continue
            for c in m["combos"]:
                use_combo(m, c)
                print("%s%s" % (m["title"], "" if len(m["combos"]) == 1 else "  [%s, %s]" % (c["pass"], c["controls"])))
                if a.list_options:
                    print("  stop, by scenario (choices; default):")
                    for k in ORDER:
                        st = SCENARIOS[k].get("stop")
                        if st:
                            print("    %-11s %s; %s" % (k, ", ".join(st[1]), st[2]))
                else:
                    for k in ORDER:
                        print("  %-11s %s" % (k, SCENARIOS[k]["title"]))
                print()
        if a.list_options:
            print("options:")
            for k, (q, kind, d) in OPTIONS.items():
                print("  %-10s %s (default %s)" % (k, q, d))
        return

    asker = Asker(a.yes, {})
    settings = load_settings()
    while True:
        try:
            return interview_and_run(a, asker, settings)
        except Back:                        # B at a prompt: the preceding menu
            if asker.stage == "scenario":
                a.mission = a.pass_id = a.controls = None       # the mission menu again
                a.words = []
            else:
                a.words = []                                    # the scenario menu again, same mission
                a.scenario = None
            print()


def interview_and_run(a, asker, settings):
    asker.stage = "mission"
    choose_mission(a, asker, settings)
    if a.scenario:
        scn_id = a.scenario
    else:
        print("Which part of the flight?")
        for i, k in enumerate(ORDER):
            print("  %d  %s" % (i, menu_text(k)))
        if a.yes:
            sys.exit("flightwizard: name a scenario")
        print("(B to go back, Q to quit)")
        asker.stage = "scenario"
        scn_id = ORDER[asker.ask("Number", 1, int, range(len(ORDER)))]
    asker.stage = "later"
    sc = SCENARIOS[scn_id]
    skey = COMBO.get("settings_prefix", "") + scn_id      # answers are remembered per mission and scenario
    print("\n%s\n%s\n" % (sc["title"], sc["note"]))

    dflt = defaults_for(sc)
    if a.reset:
        settings.pop(skey, None)
    mine = dict(dflt)
    mine.update({k: v for k, v in settings.get(skey, {}).items() if k in dflt})
    if mine.get("station") == "all":                # what an earlier version called it
        mine["station"] = "both"
    for item in a.set:
        k, _, v = item.partition("=")
        if k not in OPTIONS:
            sys.exit("flightwizard: unknown option %s (--list-options)" % k)
        mine[k] = coerce(k, v)
    if mine.get("pilot") in PILOT_OLD_NAMES:          # auto/app/manual: what an earlier version called them
        mine["pilot"] = PILOT_OLD_NAMES[mine["pilot"]]
    changed = False
    start = mine.pop("start", "")
    if scn_id in STARTS:
        have = {r["name"] for r in (snapshot_rows() if not a.list_options else [])}
        offered = [x for x in STARTS[scn_id] if x[2] in have]
        if start and start not in [x[0] for x in offered]:
            sys.exit("flightwizard: no start '%s' for %s in your snapshot set (here: %s)" %
                     (start, scn_id, ", ".join(x[0] for x in offered)))
        if len(offered) > 1:
            if not start:
                print("Where to begin?  (a later start skips the flight before it)")
                for x in offered:
                    print("  %-8s %s -- about %s at rate 1" % (x[0], x[1], duration_text(x[4])))
                start = asker.ask("Start", offered[0][0], str, [x[0] for x in offered])
        chosen = next((x for x in offered if x[0] == start), offered[0] if offered else None)
        if chosen:
            args = list(sc["args"])
            args[args.index("--from") + 1] = chosen[3]
            sc = dict(sc, snap=chosen[2], capture="sts134r-" + chosen[2].rsplit("sts134r-", 1)[1], args=args, flight_s=chosen[4])
            if chosen[5]:                           # a stage past LAND in the phase list stops at itself (--to), not at LAND
                sc["stop"] = None
                sc["args"] = args + ["--to", chosen[5]]
            if chosen is not offered[0]:
                sc["also"] = []
    if sc.get("flight_s"):
        print("Running time: about %s at rate %g (the simulation flies in real time at rate 1; any video of this scenario "
              "was cut down, this run is not)." % (duration_text(sc["flight_s"] / max(float(mine.get("rate") or 1.0), 1e-9)),
                                                    float(mine.get("rate") or 1.0)))
    if not a.yes and not a.set:
        print("Settings for this scenario (remembered from last time where you changed them):")
        for k in visible(sc, mine):
            v = mine.get(k)
            q = OPTIONS[k][0]
            if k == "stop":
                q += " (%s)" % ", ".join(sc["stop"][1])
            elif k == "pilot":
                q = pilot_question(sc)
            elif k == "site":
                q = site_question(sc)
            print("  %-10s %-14s %s" % (k, "" if v is None else v, q))
        if "site" in visible(sc, mine) and site_list(sc):
            print("The choices for site:")
            print("\n".join(site_list(sc)))
        choice = asker.ask("Keep these, change some, or reset to the distribution defaults? (k/c/r)", "k", str, ("k", "c", "r"))
        changed = choice != "k"
        if choice == "r":
            mine = dict(dflt)
            settings.pop(skey, None)
        if choice == "c":
            if layouts():
                print("Layouts here: %s" % ", ".join(layouts()))
            for k in sc["opts"]:
                q, kind, _ = OPTIONS[k]
                if k not in visible(sc, mine):
                    continue
                if k == "when":
                    mine[k] = asker.ask(q, mine.get(k) or "", str)
                elif k == "pilot":
                    mine[k] = asker.ask(pilot_question(sc), mine[k], str, sc["modes"])
                elif k == "site" and site_choices(sc):
                    codes = [c for c, _ in site_choices(sc)]
                    mine[k] = asker.ask(site_question(sc), mine[k], lambda t: t.strip().upper(), codes)
                else:
                    mine[k] = asker.ask(q, mine[k], kind, clearable=k in CLEARABLE)
            if "stop" in visible(sc, mine):
                mine["stop"] = asker.ask("%s (%s)" % (OPTIONS["stop"][0], ", ".join(sc["stop"][1])), mine["stop"], str, sc["stop"][1])
    if "pilot" in mine and mine["pilot"] not in sc.get("modes", ("pass",)):
        sys.exit("flightwizard: pilot=%s is not offered for %s (here: %s)" % (mine["pilot"], scn_id, ", ".join(sc.get("modes", ("pass",)))))
    if mine.get("pilot") == "pilot" and mine.get("input") == "none":
        print("(flying by hand needs the hand controllers: input virtual instead of none)")
        mine["input"] = "virtual"
    if mine.get("keys") and not os.path.isfile(os.path.join(HERE, mine["keys"])):
        sys.exit("flightwizard: no hotkey file %s (relative to %s; - at the prompt for the built-in keys)" % (mine["keys"], HERE))
    if mine.get("layout") and not os.path.isfile(os.path.join(HERE, mine["layout"])):
        sys.exit("flightwizard: no layout %s in %s" % (mine["layout"], HERE))
    if "when" in mine and not mine["when"]:
        if a.yes:
            sys.exit("flightwizard: coast needs --set when=...")
        mine["when"] = asker.ask(OPTIONS["when"][0], "", str)
    if (changed or a.mission_changed) and not a.no_save and not a.yes:               # --yes and --set answers are one-off: never remembered
        keep = {k: v for k, v in mine.items() if v != dflt.get(k) and k not in ("when", "snapshot")}
        if keep:
            settings[skey] = {k: v for k, v in mine.items() if k not in ("when", "snapshot")}
        else:
            settings.pop(skey, None)
        save_settings(settings)

    mode = a.mode
    if not mode:
        mode = asker.ask("Print the command, run it, or both? (print/run/both)", "both", str, ("print", "run", "both"))

    rows = snapshot_rows() if sc["snap"] or scn_id in ("coast", "manual") else []
    if scn_id == "ipl":
        row = None                                  # no snapshot: any volume that boots will do
    elif scn_id == "manual":
        row = pick_manual(rows, mine.get("snapshot"), asker)
        sc = dict(sc, need=manual_ops(row)[1])
        print("Starting at snapshot %s: %s." % (row["name"], manual_ops(row)[0]))
    elif scn_id == "coast":
        row, off = coast_snapshot(rows, mine["when"])
        print("Starting at snapshot %s (GMT %s, MET %s): %.1f minutes before the time you asked for; at rate %g that is "
              "%.1f minutes of waiting." % (row["name"], row.get("gmt"), row.get("met", "-"), off / 60.0, mine["rate"],
                                           off / 60.0 / max(float(mine["rate"]), 1e-9)))
        first = min((r for r in rows if not r["set"].startswith(("IPL", "ST6")) and row_seconds(r, met_when(mine["when"])) is not None),
                    key=lambda r: row_seconds(r, met_when(mine["when"])), default=None)
        if first is not None and first is not row:
            span = parse_when(mine["when"], rows)[1] - row_seconds(first, met_when(mine["when"]))
            print("(From the earliest snapshot, %s, GMT %s, the same time would be %s of flying at rate %g.)" %
                  (first["name"], first.get("gmt"), duration_text(span / max(float(mine["rate"]), 1e-9)), float(mine["rate"])))
    else:
        row = next((r for r in rows if r["name"] == sc["snap"]), None)
        if row is None:
            sys.exit("flightwizard: the snapshot %s is not in your snapshot set" % sc["snap"])

    vols = Volumes(a.tapes_dir)
    tier, tape, venv, how = vols.choose(sc["need"], accepted_digests(row) if row else {t["sha"] for t in TIERS}, asker)
    print("Volume: %s (%s) -- %s" % (tier["name"], tier["text"], how))

    if mine.get("portview") and not a.yes:
        if not ensure_textures(asker):
            if asker.ask("Continue without the out-the-window views?", True, bool):
                mine["portview"] = False
            else:
                sys.exit(1)

    if mine.get("portview") and MISSION.get("month"):
        textures_check()                             # portview moves a folder an unpacker made into place
        other = imagery_month(MISSION["month"], asker, os.environ)
        if other:
            venv = dict(venv, NSTS_PORTVIEW_BM500_MONTH=str(other))

    stamp = time.strftime("%Y%m%d-%H%M%S")
    run = os.path.join(LOCAL, "runs", "%s%s-%s" % (COMBO.get("run_prefix", ""), scn_id, stamp))
    os.makedirs(run, exist_ok=True)
    if sc["capture"]:
        stage_snapshot(row, os.path.join(run, sc["capture"]), vols, asker)
        for name, cap in sc.get("also", []):
            r2 = next(r for r in rows if r["name"] == name)
            stage_snapshot(r2, os.path.join(run, cap), vols, asker)
    elif row:
        if row.get("_dir"):
            row["_arg"] = row["_dir"]
        else:
            row["_arg"] = "%s::%s" % (SNAPSHOT_ARCHIVE, row["name"])
    if a.port_base:
        left = run_processes({a.port_base})
        if left:
            print("(port base %d is in use by %d process(es) of an earlier run; `flightwizard.py --clean --port-base %d` ends them)"
                  % (a.port_base, len(left), a.port_base))
    base = a.port_base or free_base()
    argv, env, cwd = build(scn_id, sc, mine, tape, run, base, row, rows, venv)
    env.update({k: v for k, v in venv.items()})
    # THE SPEEDBRAKE LEVER AND THE PEDALS (landing_controls.py) come with every landing scenario that shows the forward RHC (input
    # virtual or both, at a station that has the forward one), whoever flies: the person may take over the lever (its TAKEOVER) or brake
    # at any time.  Flying it by hand (pilot) needs them, and the RHC, so it always has them.  Without a visible RHC nobody wants them.
    # Until a pedal is pressed the panel's BRAKES ON button works as before (pedals.py), so PASS's landing brakes as it always has; the
    # piloting app (wizard), with the pedals there, brakes with the toe brakes, as pilot_sts081_ben.py has it do.
    manual_landing = mine.get("pilot") == "pilot" and sc.get("modes") == LANDING_MODES
    landing_controls_up = manual_landing or (sc.get("modes") == LANDING_MODES and mine.get("input") in ("virtual", "both")
                                             and mine.get("station") in ("fwd", "both", "auto"))
    if landing_controls_up and mine.get("pilot") == "wizard":
        env.setdefault("FLY_TOE_BRAKES", "1.0")

    shown = "cd %s && %s%s" % (shlex.quote(cwd), (env_prefix(env) + " ") if env_prefix(env) else "", " ".join(map(shlex.quote, argv)))
    if mode in ("print", "both"):
        print("\n%s\n" % shown)
        if landing_controls_up:
            print("(for the landing, also run the speedbrake lever and the pedals on this run's port base, "
                  "in their own terminals:\n  python3 sbtc.py --port-base %d --scale 0.8 --log %s\n  python3 pedals.py --port-base %d --scale 0.8\n"
                  "  -- a run started here with run/both does this for you)\n" % (base, os.path.join(run, "logs", "yaGPC2.log"), base))
        if "YAGPC_TAPE_PASSWORD" in env:
            print("(the volume is encrypted: export YAGPC_TAPE_PASSWORD, or you will be asked for it)\n")
    if mode in ("run", "both"):
        child = dict(os.environ)
        child.update(env)
        print("Run directory: %s\n" % run)
        helpers = []
        if landing_controls_up:                     # the lever and the pedals (landing_controls.py), closed with the run
            sys.path.insert(0, FLIGHTS)
            import landing_controls
            helpers = landing_controls.start(base, run, scale=0.8, env=child)
            print("Speedbrake lever (sbtc.py) and pedals (pedals.py) started on port base %d.\n" % base)
        record_run(base, run)                       # for --cleanup, however this run ends
        try:
            rc = subprocess.call(argv, cwd=cwd, env=child)
        finally:
            if helpers:
                landing_controls.stop(helpers)
            print("\n(If anything is still running or sounding now: python3 flightwizard.py --cleanup)")
        sys.exit(rc)


if __name__ == "__main__":
    main()
