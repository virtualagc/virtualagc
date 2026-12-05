#!/usr/bin/env python3
"""STS-81 (Atlantis, January 1997) FLOWN WITH THE OI-34 FLIGHT SOFTWARE: the combination wizard_missions.py offers for it.

Data only.  STS-81 flew an earlier release than any this project has, so it is simulated with OI-34 (OI340700) plus the mission's own I-loads
(tools/mission_reconfig.py, sts081-reconfig.json), its Ben Guerir TACAN and MLS tables (tools/sites/sts081-ben118-*.txt) and its Mir rendezvous
(sts081-rndz.json).  The four volumes (tools/make_sts081_tiers.py builds them from the OPS 1 volume) and the snapshot set
(tools/sts081-snapshot-tiers.json) are shipped encrypted, never in the repository; this file names them and holds their digests.

The tiers, as STS-134's: OPS 0 (the boot volume with OPS 9: IPL and pre-launch), OPS 2 (+ orbit: coast, rendezvous, undocking), OPS 3
(+ the landing), OPS 1 (everything: launch and the Transoceanic abort).  No RTLS (it would be almost STS-134's), no return coast (the days on
orbit are STS-134's; the landing starts at TIG minus 75 minutes).
"""
import os

FLIGHTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples", "flights")
FLIGHT = "sts081-flight.json"
MISSION = "sts081-rndz.json"
TARGETS_RNDZ = os.path.join(FLIGHTS, "sts081-targets.txt")
TARGETS_UNDOCK = os.path.join(FLIGHTS, "sts081-targets-undock.txt")

TIERS = [
    {"name": "S81-whole", "sha": "49df36aea65d9dc63aeda9b580248de0db78e836bf1121ab1cbfa1a509c6cbfb", "archive": "OI340700-STS81-OPS1.7z",
     "has": {"launch", "landing", "orbit", "prelaunch"}, "text": "the whole volume: launch and the transoceanic abort, landing, orbit"},
    {"name": "S81-no16", "sha": "e72d83eff3f252dfbdba43853162f0d5d1488e1fdb4d08a32fe2f1e0f670d327", "archive": "OI340700-STS81-OPS3.7z",
     "has": {"landing", "orbit", "prelaunch"}, "text": "no OPS 1/6: landing and orbit, no launch or aborts"},
    {"name": "S81-no136", "sha": "8d6bb59cb32e1bfaecd7c5fa96edb88904b8783a93cf7e18b8baea9fe3cc4310", "archive": "OI340700-STS81-OPS2.7z",
     "has": {"orbit", "prelaunch"}, "text": "no OPS 1/3/6: orbit, rendezvous and docking, undocking"},
    {"name": "OPS0", "sha": "4b88e66ca94fdcb2b6d3ad149e15bb841d2886407fcde07966fb369c09eac966", "archive": "OI340700-STS81-OPS0.7z",
     "has": {"prelaunch"}, "text": "the boot volume with OPS 9: the IPL and the pre-launch"},
]

SNAP = "ST4-rndz-dock-S81/sts134r-"
LAND = "ST5-deorbit-prep-S81/sts134r-"

STARTS = {
    "rendezvous": [
        ("uplink", "the ground uplink on flight day 4, Mir still hours away (the whole rendezvous)", SNAP + "uplink", "RNDZNAV", 12850, None),
        ("arrival", "ARRIVAL, after the last mid-course correction, closing on Mir", SNAP + "arrival", "RBAR", 6100, None),
        ("rpm", "the R-bar pitch maneuver (RPM), Mir close enough to see", SNAP + "rbar", "RPM", 5300, None),
        ("vbar", "on the V-bar, the final approach", SNAP + "vbar", "HOLD", 2500, None),
        ("dock30", "30 feet out, the last stretch to the hard mate", SNAP + "dock30", "DOCK", 1370, None),
    ],
    "landing": [
        ("ops301", "OPS 301 at TIG minus 75 minutes, the deorbit preparations (the whole descent)", LAND + "pre-ops301", "DEORBIT", 8480, None),
        ("exec", "TIG minus 60 seconds, the deorbit burn about to be executed", LAND + "tig1", "EXEC", 4180, "EXEC"),
        ("postburn", "after the burn, coasting to entry interface", LAND + "deorbit", "ENTRY", 3610, None),
        ("ei", "entry interface about 5 minutes ahead (OPS 304 done): the entry, S-turns and all, to the wheels stopped", LAND + "ei", "EIFLY", 2200, "EIFLY"),
        ("taem", "the Terminal Area Energy Management (TAEM) interface: the approach and landing", LAND + "entry", "LAND", 480, None),
    ],
}

COMBOS = [
    {
        "pass": "OI340700", "pass_label": "OI-34 (OI340700)", "pass_short": "OI-34", "controls": "glass",
        "tiers": TIERS, "ops0": TIERS[3],
        "snapshot_archive": "STS81-OI34-snapshots.7z", "snapshot_folder": "STS81-OI34-snapshots", "snapshot_index": "STS81-OI34-snapshot-index.json",
        "settings_prefix": "sts081:", "run_prefix": "sts081-",
        "order": ["ipl", "prelaunch", "launch", "tal", "coast", "rendezvous", "undock", "landing"],
        "starts": STARTS,
        "scenarios": {
            "ipl": {"args": ["--flight", FLIGHT], "title": "IPL: load the flight software from the tape, one GPC to OPS 9 (needs no snapshot)",
                    "flight_s": 360, "need": "ipl"},
            "prelaunch": {"args": ["--flight", FLIGHT, "--from", "UPLINK"], "snap": "IPL-eq-S81-ops09/sts081-ipl", "capture": "sts081-ipl",
                          "need": "prelaunch", "title": "Pre-launch: the day-of-launch uplink and IMU alignment, on the pad"},
            "launch": {"args": ["--flight", FLIGHT, "--from", "COUNT"], "snap": "ST6-prelaunch-S81/sts081-imu", "capture": "sts081-imu",
                       "title": "Launch and ascent, from OPS 101 (the countdown from T-19 minutes) to orbit"},
            "rtls": None,
            "tal": {"args": ["--flight", FLIGHT, "--from", "COUNT", "--abort", "TAL", "--abort-site", "BEN", "--land-time", "1800"],
                    "snap": "ST6-prelaunch-S81/sts081-imu", "capture": "sts081-imu", "env_sites": "sts081-ben118-mls-navaids.txt",
                    "navaids_fixed": True, "site_default": "BEN",
                    "env": {"FLY_NO_GPS": "1", "FLY_TACAN": "1", "FLY_NWS": "1"},
                    "title": "Transoceanic abort landing: a main engine fails, the crew aborts, and lands at the site the crew picks (Ben Guerir by default; "
                             "Zaragoza and Moron too), with TACAN and MLS and no GPS",
                    "note": "Fly the whole abort, from the count to the wheels stopped.  STS-81 had no GPS: the navigation is TACAN (and the MLS at Ben Guerir)."},
            "rendezvous": {"args": ["--mission", MISSION, "--from", "RNDZNAV", "--targets", TARGETS_RNDZ], "snap": SNAP + "uplink",
                           "capture": "sts134r-uplink", "env": {"RNDZ_KU_CNTL": "PNL"}, "flight_s": 12850,
                           "title": "Rendezvous with Mir and docking, from the ground uplink on flight day 4 to the hard mate",
                           "note": "About 3.6 hours of flight time.  'pilot' chooses who flies the close-in legs (R-bar, the pitch maneuver, the fly-around, the V-bar, "
                                   "the hold and the final approach to the hard mate) with the hand controllers: the piloting app, or you."},
            "undock": {"args": ["--mission", MISSION, "--from", "SEPCFG", "--targets", TARGETS_UNDOCK], "snap": "ST3-undock-S81/sts134r-start",
                       "capture": "sts134r-start", "stop": ("--to", ["SEPX"], "SEPX"), "env": {"RNDZ_KU_CNTL": "PNL"}, "flight_s": 8300,
                       "title": "Undocking and fly-around, from the hatch closed to the final separation", "note": "About 2.3 hours of flight time."},
            "return": None,
            "landing": {"args": ["--mission", MISSION, "--from", "DEORBIT", "--targets", TARGETS_UNDOCK], "snap": LAND + "pre-ops301",
                        "capture": "sts134r-pre-ops301", "also": [(LAND + "orbit", "sts134r-orbit")], "opts": None, "flight_s": 8500,
                        "env": {"RNDZ_KU_CNTL": "PNL", "RETURN_LAND_TIME": "7200"},
                        "title": "Deorbit, entry and landing at KSC, from OPS 301 (TIG minus 75 minutes) to the wheels stopped",
                        "note": "About 2.4 hours of flight time."},
        },
    },
]
