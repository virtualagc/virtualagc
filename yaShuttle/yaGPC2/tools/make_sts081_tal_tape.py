#!/usr/bin/env python3
"""THE VOLUME FOR AN STS-81 ABORT (TAL): a base volume with STS-81's own I-loads, no GPS installed, and the TAL site.

    tools/make_sts081_tal_tape.py BASE.mmv --mem OPS1_CAPTURE_gpc1.mem.bin --site BEN|MRN|ZZA --out OUT.mmv

BASE is a volume whose TAL abort works: the flown abort/entry I-loads present, as in
~/sts134-runs/singletape/tapes-x/full3-G3flown.mmv (tools/flown_iloads.py --config G3 on the 'full3' volume).  The
mission_reconfig tool needs a memory image to place the OPS 1 overlay's cells (--mem: a capture's gpc1.mem.bin taken
in OPS 1 on the same lineage, e.g. an sts134-count or sts081-count).  It applies, in this order (tools/mission_reconfig.py):

 1. examples/flights/sts081-reconfig.json -- the MECO targets, the SRB-sep delays, LC-39B's nav base.  That file's
    "was" values are those of the ksc6 volumes; on the full3 lineage the second copy of the nav base (G3's) holds the
    flown LC-39A value instead, so its "was" is replaced here.
 2. CGNV_NUM_GPS_INSTALLED = 0 (CGBGPS.hal:158, INITIAL 3, halfword 064F4 in the GNC common block).  OV-104 flew STS-81
    with no GPS.  With 3, SPEC 50 items 19-21 (TACAN AUTO / INHIBIT / FORCE) are an ILLEGAL ENTRY (GKFHOR.hal:625), PASS
    never takes TACAN fixes, and an abort's entry flies on inertial navigation alone: STS-81 TALs crashed 14,000 to
    41,000 ft short of Zaragoza and Ben Guerir until this was 0 (2026-11-30).
 3. CGNS_TAL_PRIME_AREA: the flown 4 (Zaragoza) on this lineage, 2 for Ben Guerir, 3 for Moron.  --abort-site on the
    driver only sets the simulated ground's height; PASS flies to the prime area, so the volume must say which.  Both
    copies (G16 flat 965433, G3 flat 1192923).

The result carries flight software: it is never committed (feedback: no flight software in the repo).
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FLIGHTS = os.path.join(os.path.dirname(os.path.dirname(HERE)), "discretePanel", "examples", "flights")
RECONFIG = os.path.join(HERE, "mission_reconfig.py")
AREA = {"BEN": 2, "MRN": 3, "ZZA": 4}
# the full3 lineage holds the flown (LC-39A) nav base in the second copy: its "was" differs from the ksc6 volumes'
NAVBASE_WAS = {"CGGS_NAVBASE_LAT": "407FD2DBDA86C9B3", "CGGS_NAVBASE_LONG": "C11682480E8C8ABD"}
NAVBASE_FLAT = {"CGGS_NAVBASE_LAT": "841020", "CGGS_NAVBASE_LONG": "841024"}


def run(spec, src, out, mem=None):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(spec, f, indent=1)
    cmd = [sys.executable, RECONFIG, f.name, src, "--out", out] + (["--mem", mem] if mem else [])
    r = subprocess.run(cmd, capture_output=True, text=True)
    os.unlink(f.name)
    sys.stdout.write(r.stdout[-600:])
    if r.returncode != 0 or "wrote" not in r.stdout:
        sys.exit("make_sts081_tal_tape: mission_reconfig failed:\n%s%s" % (r.stdout[-1500:], r.stderr[-1500:]))
    if " refused" in r.stdout.splitlines()[-2] and not r.stdout.splitlines()[-2].endswith(" 0 refused"):
        sys.exit("make_sts081_tal_tape: cells were refused (a different lineage?):\n%s" % r.stdout[-1500:])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("base")
    ap.add_argument("--mem", required=True, help="an OPS 1 capture's gpc1.mem.bin on this lineage")
    ap.add_argument("--site", required=True, choices=sorted(AREA), type=str.upper)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    spec = json.load(open(os.path.join(FLIGHTS, "sts081-reconfig.json")))
    for c in spec["cells"]:
        if c["name"] in NAVBASE_WAS and str(c.get("flat")) == NAVBASE_FLAT[c["name"]]:
            c["was"] = NAVBASE_WAS[c["name"]]
    tmp = [a.out + ".step1", a.out + ".step2"]
    run(spec, a.base, tmp[0], a.mem)
    gps = {"flight": "STS-81: no GPS installed (OV-104, 1997)", "notes": ["CGNV_NUM_GPS_INSTALLED 3 -> 0"],
           "cells": [{"name": "CGNV_NUM_GPS_INSTALLED", "config": "G16", "addr": "064f4", "H": "0000", "was": "0003"}]}
    run(gps, tmp[0], tmp[1], a.mem)
    if AREA[a.site] == 4:
        os.replace(tmp[1], a.out)
    else:
        v = "%04X" % AREA[a.site]
        prime = {"flight": "STS-81 TAL prime site " + a.site, "notes": ["CGNS_TAL_PRIME_AREA 4 -> %d" % AREA[a.site]],
                 "cells": [{"name": "#PCGNFL1 CGNS_TAL_PRIME_AREA (G16)", "config": "G16", "addr": "0d94d", "flat": 965433,
                            "H": v, "was": "0004"},
                           {"name": "#PCGNFL1 CGNS_TAL_PRIME_AREA (G3)", "config": "G3", "addr": "0d19d", "flat": 1192923,
                            "H": v, "was": "0004"}]}
        run(prime, tmp[1], a.out)
    for t in tmp:
        if os.path.exists(t):
            os.unlink(t)
    print("wrote", a.out)


main()
