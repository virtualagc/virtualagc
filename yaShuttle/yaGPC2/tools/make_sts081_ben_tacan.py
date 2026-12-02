#!/usr/bin/env python3
"""BEN-118X, THE TACAN AT BEN GUERIR'S OWN FIELD, in PASS's table and in the simulated world -- the STS-81-era navaid set.

    tools/make_sts081_ben_tacan.py VOLUME.mmv --spec SPEC.json --navaids NAVAIDS.txt [--channel 118]

WHY.  Flight Maps and Charts Rev B (JSC-48029, 28 Aug 1991, "STS-48 and subsequent"; BEN-1): Ben Guerir's primary TACAN is
BEN-118X, AT THE FIELD, with CBA-116X (Casablanca) the secondary, distance-only.  The STS-134 flight load that tools/
abort_navaids.py decodes (a 2011 / OI-34 table; Rev G of that document says the same BEN-108X is "available only when the NASA
convoy is present") has no Ben Guerir TACAN at all: area 2 (Ben Guerir) uses TACAN slots 3 and 4, and there they are
MAK-80X (Marrakech, 31.6 N) and CBA-116X (Casablanca, 33.5 N), two stations tens of miles from the field.  A TACAN-only
approach to Ben Guerir on that pair is a poor fix in cross-range (the 430-700 ft misses of the STS-81 TAL runs).  This
puts BEN-118X in slot 3, leaving CBA-116X in slot 4, and writes the world's matching beacon.

ASSUMPTION, LABELLED: the station's position is not in the charts.  It is taken at the MIDPOINT of the runway (the usual
place for a deployable TACAN at an airfield), at the runway's height, with the table's own magnetic variation for the area.
Replace it with a surveyed position if one is found.

The volume is searched for the slot's present cell, so the spec carries the flat position it really has on THIS volume
(both memory configurations that hold the compool; the G3 one is the one entry flies).  Output: a mission_reconfig spec and a
YAGPC_NAVAIDS file (sts134-abort-navaids-tacan.txt with its 'tacan 3' line replaced).  Carries no flight software.
"""
import argparse
import math
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mission_reconfig as M       # noqa: E402
from mission_reconfig import ibm_short   # noqa: E402

TAC_BASE, TAC_STRIDE = 0x30B1A, 12          # CGNS_TACAN_AREA_TABLE(90) in G3's #PCGN13R (abort_navaids.py, landing_sites.py)


def load_cells():
    """The #PCGN13R G3 halfwords of the flown abort I-loads, address -> value (abort_navaids.py's loader, which runs
    its own main() when imported)."""
    j = json.load(open(os.path.join(HERE, "sites", "sts134-abort-iloads.json")))
    mem = {}
    for c in j["cells"]:
        if c["config"] != "G3" or not c["name"].startswith("#PCGN13R"):
            continue
        a, h = int(c["addr"], 16), c["H"]
        for i in range(0, len(h), 4):
            mem[a + i // 4] = int(h[i:i + 4], 16)
    return mem


def floats(*vals):
    out = []
    for v in vals:
        out += ibm_short(v)
    return out


def i16(v):
    return v & 0xFFFF


class A:
    TAC_BASE, TAC_STRIDE = TAC_BASE, TAC_STRIDE

# the field's runway ends as PASS has them (sts134-abort-navaids-tacan.txt: BEN36 slot 3, BEN18 slot 4)
BEN36 = (0.56036454439163208, -0.13747072219848633, 1449.0)
BEN18 = (0.56099367141723633, -0.13752233982086182, 1494.0)
DELH_FT = 64.0            # MSL above the ellipsoid there (the runway table's DELH)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("volume")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--navaids", required=True)
    ap.add_argument("--channel", type=int, default=118)
    ap.add_argument("--slot", type=int, default=3)
    a = ap.parse_args()
    mem = load_cells()
    addr = A.TAC_BASE + (a.slot - 1) * A.TAC_STRIDE
    was = [mem.get(addr + i, 0) for i in range(A.TAC_STRIDE)]
    wv = (was[0] << 16) | was[1]
    magvar = (-1.0 if wv >> 31 else 1.0) * (wv & 0xFFFFFF) / float(16 ** 6) * 16.0 ** (((wv >> 24) & 0x7F) - 64)
    lat = (BEN36[0] + BEN18[0]) / 2.0
    lon = (BEN36[1] + BEN18[1]) / 2.0
    alt = (BEN36[2] + BEN18[2]) / 2.0
    hw = floats(magvar, DELH_FT, alt, lon, lat) + [i16(a.channel), 0]
    assert len(hw) == A.TAC_STRIDE
    raw, hwn, off, F = M.load(a.volume)
    n = A.TAC_STRIDE
    pat = was
    hits = [int(i) for i in np.where(F == pat[0])[0] if [int(x) for x in F[i:i + n]] == pat]
    if not hits:
        sys.exit("make_sts081_ben_tacan: slot %d's present cell is not on this volume" % a.slot)
    cells = []
    for h in hits:
        # a volume carries the compool in more than one memory configuration; every copy gets it
        cells.append(dict(name="TACAN(%d) BEN %dX at the field, flat %d" % (a.slot, a.channel, h), flat=h,
                          H="".join("%04X" % x for x in hw), was="".join("%04X" % x for x in was)))
    json.dump({"flight": "STS-81 era Ben Guerir TACAN (Flight Maps and Charts Rev B)",
               "notes": ["BEN-%dX placed at the runway midpoint: an assumption (position not in the charts)" % a.channel],
               "cells": cells}, open(a.spec, "w"), indent=1)
    src = os.path.join(HERE, "sites", "sts134-abort-navaids-tacan.txt")
    out = []
    for line in open(src):
        if line.startswith("tacan %d " % a.slot):
            line = "tacan %d BEN %d X %.17g %.17g %.17g %.17g\n" % (a.slot, a.channel, lat, lon, alt, magvar)
        out.append(line)
    open(a.navaids, "w").writelines(out)
    print("slot %d -> BEN-%dX at lat %.5f lon %.5f alt %.0f ft; %d copy(ies) on the volume at flat %s"
          % (a.slot, a.channel, math.degrees(lat), math.degrees(lon), alt, len(hits), hits))


if __name__ == "__main__":
    main()
