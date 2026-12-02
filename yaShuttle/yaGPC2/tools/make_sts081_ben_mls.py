#!/usr/bin/env python3
"""THE MLS AT BEN GUERIR, RUNWAY 36 (channel 6) -- in PASS's table and in the simulated world.

    tools/make_sts081_ben_mls.py VOLUME.mmv --spec SPEC.json --navaids NAVAIDS.txt [--navaids-in IN.txt]

WHY.  Flight Maps and Charts Rev B (JSC-48029, 28 Aug 1991, "STS-48 and subsequent"; BEN-1): "MLS: (36-Sr) ch 6" -- an MLS for
runway 36 at Ben Guerir.  The 2005 / 2007 replacements of those pages (Rev G PCN 5: "MLS: none") and the STS-134 flight load that
tools/abort_navaids.py decodes (runway slot 3's MSBLS_INDEX 0) have none, so a landing on that table is TACAN + baro height only.
STS-81 (1997) is the 1991 era: this adds the MLS PASS would have had.  Not adding it is the "no MLS" case, and is what
tools/make_sts081_tal_tape.py --no-mls leaves.

WHAT.  MLS area table slot 3 (slot 10: a duplicate of the flown KSC MLS that no runway on the volume points at; CGNS_MLS_AREA_TABLE, 28 halfwords, tools/landing_sites.py has the layout)
and runway slots 3 and 23's MSBLS_INDEX := 10 (BEN36; slot 23 is the same site's second area entry), in every copy of the
compool on the volume.  The world's beacon is the matching 'mls 3 3 ...' line.

ASSUMPTIONS, LABELLED (the charts give a channel, not the geometry; no survey of the stations was found):
  * range/azimuth station on the runway's centreline, 1,500 ft inside the far end's 13,720 ft (the flown sites at MRN, ZZA and KSC
    put theirs 1,400-1,900 ft short of the runway length), bearing from the station TOWARD the approach (landing azimuth + 180);
  * elevation station abeam a point 1,500 ft down the runway (the flown ones are 1,360-3,340 ft), 300 ft to the right of the
    centreline (they stand 300-950 ft to a side), same bearing;
  * heights: at the runway's, the elevation station 10 ft lower as at the flown sites; no biases.
Replace them with surveyed values if found.  Carries no flight software.
"""
import argparse
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mission_reconfig as M           # noqa: E402
from mission_reconfig import ibm_short  # noqa: E402

RW_BASE, RW_STRIDE = 0x30322, 18
MLS_BASE, MLS_STRIDE = 0x30976, 28
BEN36 = dict(lat=0.56036454439163208, lon=-0.13747072219848633, alt=1449.0, az=6.2134990692138672, length=13720.0)
SLOT_MLS = 10          # holds a copy of the flown KSC entry (slots 3, 10 and 13 are identical); the KSC runways of this volume use ours (1, 2)
RUNWAY_SLOTS = (3, 23)
FT = 0.3048


def floats(*vals):
    out = []
    for v in vals:
        out += ibm_short(v)
    return out


def station(base, along_ft, right_ft):
    """(lat, lon) of a point ALONG the runway from its threshold and RIGHT of the centreline (ft), local ellipsoid radii."""
    a, f = 6378137.0, 1 / 298.257223563
    e2 = f * (2 - f)
    phi = base["lat"]
    N = a / math.sqrt(1 - e2 * math.sin(phi) ** 2)
    Mr = a * (1 - e2) / (1 - e2 * math.sin(phi) ** 2) ** 1.5
    az = base["az"]
    # right of the direction of travel: azimuth + 90 deg
    dn = (along_ft * math.cos(az) + right_ft * math.cos(az + math.pi / 2)) * FT
    de = (along_ft * math.sin(az) + right_ft * math.sin(az + math.pi / 2)) * FT
    return phi + dn / Mr, base["lon"] + de / (N * math.cos(phi))


def geometry():
    b = BEN36
    bearing = (b["az"] + math.pi) % (2 * math.pi)
    raz = station(b, b["length"] - 1500.0, 0.0)
    el = station(b, 1500.0, 300.0)
    return raz, el, bearing, b["alt"], b["alt"] - 10.0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("volume")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--navaids", required=True)
    ap.add_argument("--navaids-in", default=os.path.join(HERE, "sites", "sts134-abort-navaids-tacan.txt"))
    a = ap.parse_args()
    raz, el, bearing, ralt, ealt = geometry()
    hw = floats(raz[0], raz[1], ralt, bearing, el[0], el[1], ealt, bearing, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    assert len(hw) == MLS_STRIDE
    raw, hwn, off, F = M.load(a.volume)
    # the compool's copies on the volume, found by runway slot 3's ID and MSBLS word; the offset of each from the table base
    blank_mls = [0] * MLS_STRIDE
    rw3 = None
    base3 = None
    j = json.load(open(os.path.join(HERE, "sites", "sts134-abort-iloads.json")))
    mem = {}
    for c in j["cells"]:
        if c["config"] == "G3" and c["name"].startswith("#PCGN13R"):
            ad, h = int(c["addr"], 16), c["H"]
            for i in range(0, len(h), 4):
                mem[ad + i // 4] = int(h[i:i + 4], 16)
    cell3 = [mem.get(RW_BASE + 2 * RW_STRIDE + i, 0) for i in range(RW_STRIDE)]
    cell3[0] = 0x0606                    # the name's length halfword is the blank image's, so the flown-cell list omits it
    hits = [int(i) for i in np.where(F == cell3[0])[0] if [int(x) for x in F[i:i + RW_STRIDE]] == cell3]
    if not hits:
        sys.exit("make_sts081_ben_mls: runway slot 3's cell is not on this volume")
    cells = []
    hits = [h for h in hits if (h - 20 * RW_STRIDE) not in hits]      # slot 23 repeats slot 3's cell; keep the slot-3 ones
    for h in hits:
        tbl = h - 2 * RW_STRIDE                      # this copy's table base (flat of CGNS_RW_AREA_TABLE slot 1)
        if int(F[tbl + 2 * RW_STRIDE + 17]) != 0:
            continue
        mls_flat = tbl + (MLS_BASE - RW_BASE) + (SLOT_MLS - 1) * MLS_STRIDE
        users = [sl + 1 for sl in range(90) if int(F[tbl + sl * RW_STRIDE + 17]) == SLOT_MLS]
        if users:
            sys.exit("make_sts081_ben_mls: runway slot(s) %s on this volume use MLS slot %d" % (users, SLOT_MLS))
        was = [int(x) for x in F[mls_flat:mls_flat + MLS_STRIDE]]
        cells.append(dict(name="MLS(%d) BEN36 ch 6, flat %d" % (SLOT_MLS, mls_flat), flat=mls_flat,
                          H="".join("%04X" % x for x in hw), was="".join("%04X" % x for x in was)))
        for s in RUNWAY_SLOTS:
            f = tbl + (s - 1) * RW_STRIDE + 17
            if int(F[f]) == 0:
                cells.append(dict(name="RW(%d) BEN36 MSBLS_INDEX := %d, flat %d" % (s, SLOT_MLS, f), flat=f,
                                  H="%04X" % SLOT_MLS, was="0000"))
    json.dump({"flight": "STS-81 era Ben Guerir runway 36 MLS (Flight Maps and Charts Rev B)",
               "notes": ["station geometry is ASSUMED, see make_sts081_ben_mls.py"], "cells": cells},
              open(a.spec, "w"), indent=1)
    out = []
    for line in open(a.navaids_in):
        out.append(line)
    out.append("mls %d 3 %.17g %.17g %.17g %.17g %.17g %.17g %.17g %.17g\n"
               % (SLOT_MLS, raz[0], raz[1], ralt, bearing, el[0], el[1], ealt, bearing))
    open(a.navaids, "w").writelines(out)
    print("MLS slot %d for BEN36: RAZ %.6f,%.6f  EL %.6f,%.6f  bearing %.4f rad; %d cells on %d copy(ies)"
          % (SLOT_MLS, math.degrees(raz[0]), math.degrees(raz[1]), math.degrees(el[0]), math.degrees(el[1]), bearing,
             len(cells), len(cells) // 3))


if __name__ == "__main__":
    main()
