#!/usr/bin/env python3
"""THE OI-30 TRAJ PAGE'S CORRIDOR, AS A TAPE RECONFIGURATION (ledger #404).

    tools/make_sts117_traj_reconfig.py TAPE -o SPEC.json

The page's first draw (on entering OPS 101, or OPS 601 after an abort) must show the calibrated corridor, so its cells are written into the VOLUME as a mission_reconfig.py
spec and the overlay loads with them.  (Until 2026-12-24 fly_sts134.py wrote them into running memory ~40 s after OPS 101 and a crew step, SPEC 6 PRO / RESUME, redrew the page: removed.)
The numbers are fly_sts134's (TRAJ_A, TRAJ_B, TRAJ_SYM_DY,
TRAJ_BEG/END, TRAJ_BIAS_*), imported, not copied.  Cells are G16 halfword addresses (the OPS 1/6 memory of the OI-30.17 build).
The positions are BUILD-SPECIFIC, so the spec is made for one tape: each region (the corridor's BEG array, the symbol bias) is found on the tape by its source-default
contents, which must occur exactly once, and its load block is verified by checksum.  Then:  mission_reconfig.py SPEC.json TAPE --out NEW.mmv   (every cell carries its flat position; a different tape is refused).
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
FL = os.path.join(os.path.dirname(os.path.dirname(HERE)), "discretePanel", "examples", "flights")
sys.path.insert(0, FL)
import fly_sts134 as F   # noqa: E402

def locate(F, words, addr, hw=512, limit=40000):
    """(delta, [block start, length]) of the G16 halfword address addr on the volume F, whose contents there are `words` (the source default, which occurs once on
    the volume), and the load block around it (a 512-boundary start, content ending 0000,checksum, C6C6 padding to the next boundary: found here because
    the OPS 1 overlay's is 17,344 halfwords, longer than mission_reconfig's find_lb looks)."""
    n = len(words)
    hits = [int(d) for d in np.where(F == words[0])[0] if d + n <= len(F) and np.array_equal(F[d:d + n], words)]
    if len(hits) != 1:
        sys.exit("%05X: %d places on the volume (a different build than this tool knows)" % (addr, len(hits)))
    p = hits[0]
    P = np.concatenate(([0], np.cumsum(F)))
    for S in range((p // hw) * hw, (p // hw) * hw - limit, -hw):
        for end in np.arange(p + n, min(S + limit, len(F) - 2)):
            if F[end] == 0 and ((P[end] - P[S]) & 0xFFFF) == F[end + 1]:
                nxt = end + 2
                nb = ((nxt + hw - 1) // hw) * hw
                if np.all(F[nxt:nb] == 0xC6C6):
                    return p - addr, [S, int(end - S)]
    sys.exit("%05X: no verifiable load block" % addr)


# THE CORRIDOR OF STS-134'S OWN FLOWN I-LOAD (OI-34, DASS dump pure-G16.fcm; ledger #404, 2026-12-24).  OI-30.17's source defaults for CGZV_VECTOR_SEG_BEG/END draw nothing like
# the page of any release (a long diagonal across the screen; the owner: RTLS TRAJ looks the same in every document before and after OI-30), while OI-34's RTLS TRAJ 2
# I-load is the classic drawing (the V = 0 line, the descending lines on the left, the rising curve on the right).  tools/oi30_iloads.py never carried it because OI-34
# declares 16 segments and OI-30 15.  OI-34's flown array has two empty segments, so its 14 real segments fit; the 15th slot is parked off the screen like OI-34's own
# defaults.  Found by locating OI-34's source defaults in G16.fcm and reading the same cells of pure-G16.fcm.  The flown symbol bias CGZV_R2_Y_BIAS_PASS is -424.5
# (default -491.5); X_BIAS -50, X_SC_FACT 0.0548, Y_SC_FACT 0.001325 and V_MAX 10000 are unchanged in the flown I-load.
# Slots: 3 of the rising curve, 7 of the lower left curve, 3 of the upper line, the vertical V = 0 line, one parked.
OI34_BEG = [(154, -213), (219, -116), (289, -39), (115, -173), (147, -51), (67, -82), (-50, -146), (-160, -185), (-241, -194), (-303, -184),
            (224, 56), (149, 29), (39, -47), (-50, -199), (400, 400)]
OI34_END = [(219, -116), (289, -39), (356, 9), (147, -51), (67, -82), (-50, -146), (-160, -185), (-241, -194), (-303, -184), (-400, -149),
            (149, 29), (39, -47), (-50, -116), (-50, -13), (400, 400)]
Y_BIAS_FLOWN = -424.5

FLAT_DELTA = BIAS_DELTA = 0
BLOCK = BIAS_BLOCK = None


def nominal_y(x):
    """Y of the nominal ascent curve (OI34 segments 1-3: BEG[0..2] to END[0..2]) at X, the last segment extended past its end."""
    for k in range(3):
        (x0, y0), (x1, y1) = OI34_BEG[k], OI34_END[k]
        if x <= x1 or k == 2:
            return y0 + (x - x0) * (y1 - y0) / float(x1 - x0)


def cls():
    for n in dir(F):
        o = getattr(F, n)
        if isinstance(o, type) and hasattr(o, "TRAJ_BEG"):
            return o
    sys.exit("no class with TRAJ_BEG in fly_sts134")


def cells():
    C = cls()
    out = []

    def cell(name, addr, was, new, flat=True):
        c = {"name": name, "config": "G16", "addr": "%05x" % addr, "E": new, "was": was}
        # the position is the halfword address + the block's delta (mission_reconfig checks "was" against the volume and the block's checksum)
        c.update(flat=addr + (FLAT_DELTA if flat else BIAS_DELTA), block=BLOCK if flat else BIAS_BLOCK)
        out.append(c)
    for nm, base, arr, new in (("CGZV_VECTOR_SEG_BEG", 0xF05C, C.TRAJ_BEG, OI34_BEG), ("CGZV_VECTOR_SEG_END", 0xF098, C.TRAJ_END, OI34_END)):
        for k in range(len(new)):
            for c, axis in ((0, "X"), (1, "Y")):
                i = 2 * k + c
                if float(arr[i]) != float(new[k][c]):
                    cell("%s(%d).%s" % (nm, k + 1, axis), base + 2 * i, float(arr[i]), float(new[k][c]))
    # the -RTLS and -GO label slots (entries 3 and 4, X 359 and 275) mark points on the nominal ascent curve (OI34 segments 1-3, the rightmost);
    # the OI-34 flown I-load parks both slots off screen at (400,400), so there is nothing to copy -- put each on the new curve at its own X
    # (past the curve's last vertex the last segment is extended)
    for idx, y, x in ((5, 147, 359), (7, 61, 275)):
        cell("CGZV_TRAJ_CHAR_VEC(%d).Y" % idx, 0xF0DE + 2 * idx, float(y), float(round(nominal_y(x))))
    cell("CGZV_R2_Y_BIAS_PASS", C.TRAJ_BIAS_ADDR, C.TRAJ_BIAS_WAS, Y_BIAS_FLOWN, flat=False)   # a different block
    return out


def main():
    global FLAT_DELTA, BIAS_DELTA, BLOCK, BIAS_BLOCK
    ap = argparse.ArgumentParser()
    ap.add_argument("tape")
    ap.add_argument("-o", required=True)
    a = ap.parse_args()
    sys.path.insert(0, HERE)
    import patch_unresolved as PU
    F = PU.load(a.tape)[3]
    C = cls()
    beg = [w for v in C.TRAJ_BEG for w in (C.ibm_float(v) >> 16, C.ibm_float(v) & 0xFFFF)]
    FLAT_DELTA, BLOCK = locate(F, beg, 0xF05C)
    bias = C.ibm_float(C.TRAJ_BIAS_WAS)
    BIAS_DELTA, BIAS_BLOCK = locate(F, [bias >> 16, bias & 0xFFFF], C.TRAJ_BIAS_ADDR)
    spec = {"flight": "STS-117, Atlantis (OI-30.17)",
            "notes": ["The TRAJ page's corridor (CGZV_VECTOR_SEG_BEG/END) and symbol bias (CGZV_R2_Y_BIAS_PASS), ledger #404: STS-134's flown OI-34 I-load carried by variable name (OI34_BEG/END, Y_BIAS_FLOWN); made by tools/make_sts117_traj_reconfig.py.",
                      "The -RTLS and -GO label slots are set on the nominal curve at their X (interpolated, the OI-34 flown I-load parks them off screen).  STS-117's own I-load is not in our sources."],
            "cells": cells()}
    json.dump(spec, open(a.o, "w"), indent=1)
    print("wrote", a.o, len(spec["cells"]), "cells")


if __name__ == "__main__":
    main()
