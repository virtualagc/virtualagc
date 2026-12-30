#!/usr/bin/env python3
"""STS-117 (Atlantis, June 2007) FLOWN WITH THE OI-30 FLIGHT SOFTWARE: the combination wizard_missions.py offers for it.

Data only.  STS-117 flew OI-30.17; the volume is the reverse-engineered OI-30.17 build (yaGPC2/tapebuild/build-oi30.sh) with STS-134's flown
abort and rendezvous I-loads carried over by variable name (tools/oi30_iloads.py), TACAN from the Flight Maps (tools/sites/ecal-tacan.json) and the
mission's own launch targets and rendezvous (sts117-*.json).  The four volumes (tools/package_mission.py cuts them from the build) and the snapshot
set are shipped encrypted, never in the repository; this file names them and takes their digests from tools/missions/sts117-tiers.json, written by
`package_mission.py ... tiers`.  The manifest tools/missions/sts117.json is the one list of what the mission is made of.

The tiers, as STS-134's and STS-81's: OPS 0 (the boot volume with OPS 9: IPL and pre-launch), OPS 2 (+ orbit: coast, rendezvous, undocking, the return
coast), OPS 3 (+ the landing), OPS 1 (everything: launch, RTLS, TAL and ECAL).  The volume's archive also carries oi30-addrmap.json, the OI-34 -> OI-30
address translation the rendezvous drivers read (oi30_addr.py, FLY_OI30_ADDRMAP): no build tree is needed to fly.

Scenarios: ipl, prelaunch, launch, rtls (KSC), tal (Zaragoza, Moron, Ben Guerir), ecal (Gabreski, Oceana, Pease, Otis, Cherry Point), coast, rendezvous,
undock, landing (Edwards 22).  No return coast: the landing day's state is made by make_return_start.py (as the final mission did).  The ECAL and TAL sites carry their own engine-failure times and sea-level offsets (tools/sites/sts117-*-sites.json).
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
FLIGHTS = os.path.join(HERE, "examples", "flights")
TOOLS = os.path.join(os.path.dirname(HERE), "yaGPC2", "tools")
MANIFEST = json.load(open(os.path.join(TOOLS, "missions", "sts117.json")))
FLIGHT = MANIFEST["files"]["flight"]
MISSION = MANIFEST["files"]["rndz"]
TARGETS_RNDZ = os.path.join(FLIGHTS, MANIFEST["files"]["targets"])
TARGETS_UNDOCK = os.path.join(FLIGHTS, MANIFEST["files"]["targets_undock"])


def _tiers():
    """The tier dicts: names, archives and capabilities from the manifest, digests from sts117-tiers.json (empty until `tiers` has been run)."""
    try:
        sha = json.load(open(os.path.join(TOOLS, "missions", "sts117-tiers.json")))["tiers"]
    except (OSError, ValueError, KeyError):
        sha = {}
    return [{"name": t["name"], "sha": sha.get(t["name"], "0" * 64), "archive": t["archive"], "has": set(t["has"]), "text": t["text"]}
            for t in MANIFEST["tiers"]]


TIERS = _tiers()
OPS0 = next(t for t in TIERS if t["name"] == "OPS0")

SNAP = "ST4-rndz-dock-S117/sts134r-"
LAND = "ST5-deorbit-prep-S117/sts134r-"

# Flight seconds are as the STS-134 run measured them until the STS-117 snapshot chain has been flown (package_mission.py, MISSION-PACKAGING.md step 6).
STARTS = {
    "rendezvous": [
        ("uplink", "the ground uplink on flight day 3, the ISS still hours away (the whole rendezvous)", SNAP + "uplink", "RNDZNAV", 16600, None),
        ("arrival", "ARRIVAL, after the last mid-course correction, closing on the ISS", SNAP + "arrival", "RBAR", 5500, None),
        ("rpm", "the R-bar pitch maneuver (RPM), the ISS close enough to see", SNAP + "rbar", "RPM", 4400, None),
        ("vbar", "on the V-bar, the final approach", SNAP + "vbar", "HOLD", 2300, None),
        ("dock30", "30 feet out, the last stretch to the hard mate", SNAP + "dock30", "DOCK", 1200, None),
    ],
    "landing": [
        ("ops301", "OPS 301 at TIG minus 75 minutes, the deorbit preparations (the whole descent to Edwards)", LAND + "pre-ops301", "DEORBIT", 8300, None),
    ],
}

# Every OI-30 run: the ADTA release (the drivers set it too).  The aborts add TACAN (the East Coast fields have no MLS; the Spanish fields do, and TACAN backs it up); the Edwards landing
# must NOT: with FLY_TACAN=1 the return's autoland touched down at 208 kt and 66 ft/s, without it 192 kt and 1.7 ft/s (2026-12-14, same snapshot).
OI30_ENV = {"YAGPC_ADTA_RELEASE": "oi30"}
ABORT_ENV = dict(OI30_ENV, FLY_TACAN="1")
ABORT_ARGS = ["--gps-to-nav-at-land", "--land-time", "2400"]

COMBOS = [
    {
        "pass": "OI301700", "pass_label": "OI-30 (OI301700)", "pass_short": "OI-30", "controls": "glass",
        "tiers": TIERS, "ops0": OPS0,
        "snapshot_archive": MANIFEST["snapshots"]["archive"], "snapshot_folder": MANIFEST["snapshots"]["folder"],
        "snapshot_index": MANIFEST["snapshots"]["index"],
        "extras": {"oi30-addrmap.json": "FLY_OI30_ADDRMAP"},     # carried in each volume archive, unpacked beside the tape
        "settings_prefix": "sts117:", "run_prefix": "sts117-",
        "order": ["ipl", "prelaunch", "launch", "rtls", "tal", "ato", "ecal", "coast", "rendezvous", "undock", "landing", "manual"],
        "starts": STARTS,
        "scenarios": {
            "manual": {"env": OI30_ENV},
            "ipl": {"args": ["--flight", FLIGHT], "env": OI30_ENV, "need": "ipl",
                    "title": "IPL: load the flight software from the tape, one GPC to OPS 9 (needs no snapshot)", "flight_s": 360},
            "prelaunch": {"args": ["--flight", FLIGHT, "--from", "UPLINK"], "snap": "IPL-eq-S117-ops09/sts117-ipl", "capture": "sts117-ipl",
                          "env": OI30_ENV, "need": "prelaunch", "title": "Pre-launch: the day-of-launch uplink and IMU alignment, on the pad"},
            "launch": {"args": ["--flight", FLIGHT, "--from", "COUNT", "--reuplink"], "snap": "ST6-prelaunch-S117/sts117-imu", "capture": "sts117-imu",
                       "env": OI30_ENV, "title": "Launch and ascent, from OPS 101 (the countdown from T-19 minutes) to orbit"},
            "rtls": {"args": ["--flight", FLIGHT, "--from", "COUNT", "--reuplink", "--abort", "RTLS"] + ABORT_ARGS,
                     "snap": "ST6-prelaunch-S117/sts117-imu", "capture": "sts117-imu", "env_sites": "ksc-navaids-tacan.txt",
                     "env": dict(ABORT_ENV, YAGPC_GEOID_DELH_FT="0"),
                     "title": "Return to launch site: a main engine fails during ascent, the crew aborts, and lands at KSC"},
            "tal": {"args": ["--flight", FLIGHT, "--from", "COUNT", "--reuplink", "--abort", "TAL", "--abort-site", "ZZA"] + ABORT_ARGS,
                    "snap": "ST6-prelaunch-S117/sts117-imu", "capture": "sts117-imu", "env": ABORT_ENV, "site_table": "sts117-tal-sites.json",
                    "env_sites": "sts134-abort-navaids-tacan.txt", "site_default": "ZZA", "navaids_fixed": True,
                    "opts": ["rate", "size", "crts", "portview", "views", "starcore", "stargain", "station", "input", "keys", "hold", "layout", "site", "pilot"],
                    "title": "Transoceanic abort landing at Zaragoza, Moron or Ben Guerir: a main engine fails, the crew aborts, and lands in Spain or Morocco, with TACAN and GPS"},
            # ATO (2026-12-27): STS-134's recipe on the OI-30 volume; the window is the STS-117 Ascent Checklist's (FB 2-46: Press to ATO 11.1, Press to
            # MECO 17.2 kft/s).  STS-117's press kit gives a minimum 105 x 85 n.mi. orbit (not verified here).
            "ato": {"args": ["--flight", FLIGHT, "--from", "COUNT", "--reuplink", "--abort", "ATO"],
                    "snap": "ST6-prelaunch-S117/sts117-imu", "capture": "sts117-imu", "env": OI30_ENV, "failat_default": 330.0,
                    "title": "Abort to orbit: a main engine fails late in ascent, the crew selects ATO, and two OMS burns make a safe orbit",
                    "note": "Fly the abort from the count to OPS 201 after OMS 2.  The window is the STS-117 Ascent Checklist's, 11.1 to 17.2 kft/s."},
            "ecal": {"args": ["--flight", FLIGHT, "--from", "COUNT", "--reuplink", "--abort", "ECAL", "--abort-site", "NKT"] + ABORT_ARGS,
                     "snap": "ST6-prelaunch-S117/sts117-imu", "capture": "sts117-imu", "env": ABORT_ENV, "site_table": "sts117-ecal-sites.json",
                     "env_sites": "sts134-abort-navaids-tacan.txt", "site_default": "NKT", "navaids_fixed": True,
                     "need": "launch", "driver": "fly_sts134.py", "flight_s": 3400, "stop": ("--to", ["LAND"], "LAND"), "logsfx": "",
                     "opts": ["rate", "size", "crts", "portview", "views", "starcore", "stargain", "station", "input", "keys", "hold", "layout", "site", "pilot"],
                     "modes": ("pass", "wizard", "pilot"),
                     "title": "East Coast abort landing: two main engines fail, the crew aborts to a field on the US East Coast and lands there "
                              "(Gabreski FOK, Oceana NTU, Pease PSM, Otis FMH, Cherry Point NKT)",
                     "note": "Fly the whole abort, from the count to the wheels stopped.  The failure times are those that reach each field; the crew "
                             "navigates with TACAN and GPS (SPEC 50 ITEM 44 then 42) and, at Oceana, flies the straight-in downmode (ITEM 6)."},
            "rendezvous": {"args": ["--mission", MISSION, "--from", "RNDZNAV", "--targets", TARGETS_RNDZ], "snap": SNAP + "uplink",
                           "capture": "sts134r-uplink", "env": dict(OI30_ENV, RNDZ_KU_CNTL="PNL"),
                           "title": "Rendezvous with the ISS (STS-117, flight day 3) and docking, from the ground uplink to the hard mate"},
            "undock": {"args": ["--mission", MISSION, "--from", "SEPCFG", "--targets", TARGETS_UNDOCK], "snap": "ST3-undock-S117/sts134r-start",
                       "capture": "sts134r-start", "env": dict(OI30_ENV, RNDZ_KU_CNTL="PNL"),
                       "stop": ("--to", ["SEP2X"], "SEP2X"), "flight_s": 9300,
                       "title": "Undocking and fly-around, from the hatch closed to the second separation burn"},
            "return": None,       # the days on orbit after the undocking are not flown: the landing day starts from make_return_start.py's state
            "landing": {"args": ["--mission", MISSION, "--from", "DEORBIT", "--targets", TARGETS_UNDOCK], "snap": LAND + "pre-ops301",
                        "capture": "sts134r-pre-ops301", "also": [(LAND + "orbit", "sts134r-orbit")], "opts": None,
                        "env": dict(OI30_ENV, RNDZ_KU_CNTL="PNL", RETURN_LAND_TIME="7200", FLY_LANDING_SITE="edw"),
                        "title": "Deorbit, entry and landing at Edwards runway 22, from OPS 301 (TIG minus 75 minutes) to the wheels stopped"},
        },
    },
]
