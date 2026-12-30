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
    {"name": "S81-whole", "sha": "5f9880e23c6c7b1b8e96c15dbc3909bf5272c843e531643389e1c4944bfd4d11", "archive": "OI340700-STS81-OPS1.7z",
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
    ],
}

COMBOS = [
    {
        "pass": "OI340700", "pass_label": "OI-34 (OI340700)", "pass_short": "OI-34", "controls": "glass",
        "tiers": TIERS, "ops0": TIERS[3],
        "snapshot_archive": "STS81-OI34-snapshots.7z", "snapshot_folder": "STS81-OI34-snapshots", "snapshot_index": "STS81-OI34-snapshot-index.json",
        "settings_prefix": "sts081:", "run_prefix": "sts081-",
        "order": ["ipl", "prelaunch", "launch", "rtls", "tal", "ato", "ecal", "coast", "rendezvous", "undock", "landing", "manual"],
        "starts": STARTS,
        "scenarios": {
            "ipl": {"args": ["--flight", FLIGHT], "title": "IPL: load the flight software from the tape, one GPC to OPS 9 (needs no snapshot)",
                    "flight_s": 360, "need": "ipl"},
            "prelaunch": {"args": ["--flight", FLIGHT, "--from", "UPLINK"], "snap": "IPL-eq-S81-ops09/sts081-ipl", "capture": "sts081-ipl",
                          "need": "prelaunch", "title": "Pre-launch: the day-of-launch uplink and IMU alignment, on the pad"},
            "launch": {"args": ["--flight", FLIGHT, "--from", "COUNT", "--reuplink"], "snap": "ST6-prelaunch-S81/sts081-imu", "capture": "sts081-imu",
                       "title": "Launch and ascent, from OPS 101 (the countdown from T-19 minutes) to orbit"},
            # ATO (2026-12-27): STS-134's recipe on STS-81's flight and volume; the window is STS-86's Ascent Checklist (FB 2-18: Press to ATO 9.5 kft/s,
            # Press to MECO 14.6, Negative Return 8.4).  STS-81's own checklist is not among the documents here.
            "ato": {"args": ["--flight", FLIGHT, "--from", "COUNT", "--reuplink", "--abort", "ATO"],
                    "snap": "ST6-prelaunch-S81/sts081-imu", "capture": "sts081-imu", "failat_default": 330.0,
                    "title": "Abort to orbit: a main engine fails late in ascent, the crew selects ATO, and two OMS burns make a safe orbit",
                    "note": "Fly the abort from the count to OPS 201 after OMS 2.  The window is STS-86's Ascent Checklist's (Mir flights), 9.5 to 14.6 kft/s."},
            # NOT YET FLOWN (2026-12-26): STS-134's RTLS recipe with STS-81's navigation -- TACAN and the KSC MLS, no GPS (OV-104 had none), as the TAL's
            "rtls": {"args": ["--flight", FLIGHT, "--from", "COUNT", "--reuplink", "--abort", "RTLS", "--land-time", "1800"],
                     "snap": "ST6-prelaunch-S81/sts081-imu", "capture": "sts081-imu", "env_sites": "ksc-navaids-tacan.txt",
                     "env": {"FLY_NO_GPS": "1", "FLY_TACAN": "1", "FLY_NWS": "1"},
                     "title": "Return to launch site: a main engine fails during ascent, the crew aborts, and lands at KSC, with TACAN and MLS and no GPS",
                     "note": "Fly the whole abort, from the count to the wheels stopped.  STS-81 had no GPS: the navigation is TACAN and the KSC MLS."},
            "tal": {"args": ["--flight", FLIGHT, "--from", "COUNT", "--reuplink", "--abort", "TAL", "--abort-site", "BEN", "--land-time", "1800"],
                    "snap": "ST6-prelaunch-S81/sts081-imu", "capture": "sts081-imu", "env_sites": "sts081-ben118-mls-navaids.txt",
                    "navaids_fixed": True, "site_default": "BEN",
                    "env": {"FLY_NO_GPS": "1", "FLY_TACAN": "1", "FLY_NWS": "1"},
                    "title": "Transoceanic abort landing: a main engine fails, the crew aborts, and lands at the site the crew picks (Ben Guerir by default; "
                             "Zaragoza and Moron too), with TACAN and MLS and no GPS",
                    "note": "Fly the whole abort, from the count to the wheels stopped.  STS-81 had no GPS: the navigation is TACAN (and the MLS at Ben Guerir)."},
            # NOT OFFERED YET (not in "order"): the two fields STS-86's 1997 checklist makes landable for a Mir launch, Cherry Point and Otis.  Otis lands
            # (12.05 kft/s: 51 ft off the line) but the TACAN-only autoland is 370-620 ft off the line at other velocities, and Cherry Point lands 1,240-1,360 ft
            # right of it at every velocity tried: the sim's TACAN stations are the 2007 ones, 25 nmi from the field, not 1997's NKT 75 and FMH 105 (ledger #433).
            # A WHAT-IF, NOT YET FLOWN (2026-12-27): STS-81 had no ECAL abort mode in its procedures as far as the documents here show.  The sites and windows
            # are the STS-134 Ascent Checklist's (tools/sites/sts081-ecal-sites.json), TACAN only and no GPS; the landing is at night (liftoff 04:27 EST).
            "ecal": {"args": ["--flight", FLIGHT, "--from", "COUNT", "--reuplink", "--abort", "ECAL", "--abort-site", "NKT", "--land-time", "2400"],
                     "snap": "ST6-prelaunch-S81/sts081-imu", "capture": "sts081-imu", "env_sites": "sts081-ecal-navaids.txt",
                     "navaids_fixed": True, "site_table": "sts081-ecal-sites.json", "site_default": "NKT",
                     "env": {"FLY_NO_GPS": "1", "FLY_TACAN": "1", "FLY_NWS": "1"}, "flight_s": 3400,
                     "title": "East Coast abort landing at night (a what-if: not in STS-81's procedures): two main engines fail, the crew aborts to a field on the US "
                              "East Coast and lands there, with TACAN and no GPS",
                     "note": "Fly the whole abort, from the count to the wheels stopped.  The sites and the engine-out windows are the STS-134 Ascent Checklist's; "
                             "STS-81 lifted off at 04:27 EST, so the landing is in the dark."},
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
