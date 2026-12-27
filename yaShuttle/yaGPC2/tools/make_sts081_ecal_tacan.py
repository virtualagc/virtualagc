#!/usr/bin/env python3
"""THE 1997 TACAN STATIONS OF THE TWO ECAL FIELDS A MIR LAUNCH CAN REACH, in PASS's table and in the simulated world -- the STS-81-era navaid set.

    tools/make_sts081_ecal_tacan.py VOLUME.mmv --spec SPEC.json --navaids NAVAIDS.txt

WHY.  The ascent checklist of STS-86, the Mir flight of September 1997 (JSC-48005-86, FB 2-18, "2 E/O ECAL (51.6 deg)", in the local ibiblio
mirror, Shuttle/), lists the TACANs of its ECAL fields: Cherry Point (site 5, NKT 32L / 23R) NKT 75 and ILM 117; Otis (site 7, FMH 32 / 14) FMH 105 and
LFV 94.  (Flight Maps and Charts Rev F, Sept 2003, still has NKT-75x primary and FMH-105x secondary.)  The OI-34 volume's table holds the 2007 set
(ecal-tacan.json: New Bern EWN-83, distance only, and New River NCA-101, 25 nmi from Cherry Point; Boston BOS-74 and Providence PVD-103 for Otis), and
a TACAN-only autoland from a station that far puts the vehicle 1.2-1.4 kft off the runway line at Cherry Point (ledger #433).

THE STATIONS (the public OurAirports navaid list, https://davidmegginson.github.io/ourairports-data/navaids.csv, fetched 2026-12-27; each is the
surveyed position, not an assumption): slot 13 NKT TACAN 075X at the field; slot 14 ILM VORTAC 117X (Wilmington); slot 31 FMH TACAN 105X at Otis;
slot 32 LFV (Marconi) 094X, a VOR-DME: distance only, as the world's file marks it ("DME").  The magnetic variation is each station's own slaved
variation (what the stations were set to, not the date's).  A landing area N uses TACAN slots 2N-1 and 2N (landing_sites.py).

ONLY THE OPS 1/6 COPY of the table (the one an ECAL entry flies, ledger #391) is changed, so only the whole tier's digest changes: the OPS 3 copy, and
with it the no16, no136 and ops09 tiers, keep theirs, and the snapshots taken on them stay valid.  Output: a mission_reconfig spec and a YAGPC_NAVAIDS
file (sts134-abort-navaids-tacan.txt with Ben Guerir's STS-81 'tacan 3' line and the four ECAL 'tacan' lines replaced).  Carries no flight software.
"""
import argparse
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mission_reconfig as M       # noqa: E402
from mission_reconfig import ibm_short   # noqa: E402

TAC_BASE, TAC_STRIDE = 0x30B1A, 12          # CGNS_TACAN_AREA_TABLE(90) in G3's #PCGN13R (abort_navaids.py, landing_sites.py)
# slot, ident, channel, mode, lat deg, lon deg, MSL elevation ft, slaved magnetic variation deg, the field's MSL above the ellipsoid (the table's DELH), DME only
STATIONS = [
    (13, "NKT", 75, "X", 34.902198791503906, -76.87480163574219, 30.0, -9.012, -226.0, False),
    (14, "ILM", 117, "X", 34.35169982910156, -77.87439727783203, 20.0, -7.001, -226.0, False),
    (31, "FMH", 105, "X", 41.65959930419922, -70.51390075683594, 120.0, -15.001, -196.0, False),
    (32, "LFV", 94, "X", 42.0172004699707, -70.03730010986328, 152.0, -16.004, -196.0, True),
]


def load_cells(config):
    """The #PCGN13R halfwords of the flown abort I-loads for CONFIG, address -> value, and the flat range of that configuration's block."""
    j = json.load(open(os.path.join(HERE, "sites", "sts134-abort-iloads.json")))
    mem, lo, hi = {}, None, None
    for c in j["cells"]:
        if c["config"] != config or not c["name"].startswith("#PCGN13R"):
            continue
        a, h = int(c["addr"], 16), c["H"]
        for i in range(0, len(h), 4):
            mem[a + i // 4] = int(h[i:i + 4], 16)
        if c.get("flat") is not None:
            lo = c["flat"] if lo is None else min(lo, c["flat"])
            hi = c["flat"] + len(h) // 4 if hi is None else max(hi, c["flat"] + len(h) // 4)
    return mem, lo, hi


def floats(*vals):
    out = []
    for v in vals:
        out += ibm_short(v)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("volume")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--navaids", required=True)
    a = ap.parse_args()
    mem3, _, _ = load_cells("G3")            # the table as the flown abort I-loads hold it (the OPS 3 block is the complete one)
    _, lo16, hi16 = load_cells("G16")
    raw, hwn, off, F = M.load(a.volume)
    cells, notes = [], []
    base = os.path.join(HERE, "sites", "sts134-abort-navaids-tacan.txt")
    lines = open(base).read().splitlines(True)
    ben = next(l for l in open(os.path.join(HERE, "sites", "sts081-ben118-navaids.txt")) if l.startswith("tacan 3 "))
    lines = [ben if l.startswith("tacan 3 ") else l for l in lines]          # the world agrees with the volume at Ben Guerir too
    for slot, ident, ch, mode, lat, lon, elev, mv, delh, dme in STATIONS:
        addr = TAC_BASE + (slot - 1) * TAC_STRIDE
        was = [mem3.get(addr + i, 0) for i in range(TAC_STRIDE)]
        hw = floats(math.radians(mv), delh, elev + delh, math.radians(lon), math.radians(lat)) + [ch & 0xFFFF, 0]
        assert len(hw) == TAC_STRIDE
        hits = [int(i) for i in np.where(F == was[0])[0] if [int(x) for x in F[i:i + TAC_STRIDE]] == was]
        g16 = [h for h in hits if lo16 <= h < hi16]
        if len(g16) != 1:
            sys.exit("make_sts081_ecal_tacan: slot %d's present cell: %d copies in the OPS 1/6 block (flat %s), expected 1" % (slot, len(g16), hits))
        cells.append(dict(name="TACAN(%d) %s %d%s (STS-81 era), OPS 1/6 copy, flat %d" % (slot, ident, ch, mode, g16[0]), flat=g16[0],
                          H="".join("%04X" % x for x in hw), was="".join("%04X" % x for x in was)))
        for k, line in enumerate(lines):
            if line.startswith("tacan %d " % slot):
                lines[k] = "tacan %d %s %d %s %.17g %.17g %.17g %.17g%s\n" % (slot, ident, ch, mode, math.radians(lat), math.radians(lon), elev,
                                                                           math.radians(mv), " DME" if dme else "")
                break
        else:
            sys.exit("make_sts081_ecal_tacan: no 'tacan %d' line in %s" % (slot, base))
        notes.append("slot %d -> %s-%d%s lat %.5f lon %.5f MSL %.0f ft, variation %.3f deg%s" % (slot, ident, ch, mode, lat, lon, elev, mv, ", DME only" if dme else ""))
    json.dump({"flight": "STS-81 era ECAL TACAN stations (STS-86 Ascent Checklist FB 2-18)", "notes": notes, "cells": cells}, open(a.spec, "w"), indent=1)
    open(a.navaids, "w").writelines(lines)
    print("\n".join(notes))


if __name__ == "__main__":
    main()
