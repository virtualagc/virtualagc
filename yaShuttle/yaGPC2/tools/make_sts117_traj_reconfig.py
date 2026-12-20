#!/usr/bin/env python3
"""THE OI-30 TRAJ PAGE'S CORRIDOR, AS A TAPE RECONFIGURATION (ledger #404).

    tools/make_sts117_traj_reconfig.py TAPE -o SPEC.json

fly_sts134.py's traj_corridor writes the calibrated corridor (CGZV_VECTOR_SEG_BEG/END, the -RTLS/-GO label rows, CGZV_R2_Y_BIAS_PASS) into
memory after OPS 1 has loaded, then keys SPEC 6 PRO / RESUME so the page is redrawn.  That is a patch of the loaded overlay; the page's first
draw (on entering OPS 101, or OPS 601 after an abort) still shows the source defaults.  This writes the same cells as a mission_reconfig.py spec, to be
applied to the VOLUME, so the overlay loads with them and the first draw is right.  The numbers are fly_sts134's (TRAJ_A, TRAJ_B, TRAJ_SYM_DY,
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


FLAT_DELTA = BIAS_DELTA = 0
BLOCK = BIAS_BLOCK = None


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
    for nm, base, arr in (("CGZV_VECTOR_SEG_BEG", 0xF05C, C.TRAJ_BEG), ("CGZV_VECTOR_SEG_END", 0xF098, C.TRAJ_END)):
        for i in range(1, len(arr), 2):
            cell("%s(%d).Y" % (nm, i // 2 + 1), base + 2 * i, float(arr[i]), float(round(C.TRAJ_A * arr[i] + C.TRAJ_B)))
    for idx, y in ((5, 147), (7, 61)):
        cell("CGZV_TRAJ_CHAR_VEC(%d).Y" % idx, 0xF0DE + 2 * idx, float(y), float(round(C.TRAJ_A * y + C.TRAJ_B)))
    cell("CGZV_R2_Y_BIAS_PASS", C.TRAJ_BIAS_ADDR, C.TRAJ_BIAS_WAS, C.TRAJ_BIAS_WAS + C.TRAJ_SYM_DY, flat=False)   # a different block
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
            "notes": ["The TRAJ page's corridor and symbol bias (ledger #404), as fly_sts134.traj_corridor writes them live; made by tools/make_sts117_traj_reconfig.py.",
                      "Calibrated to the simulated trajectory and the OI-27/28 figures, not STS-117's flown I-load (not in our sources)."],
            "cells": cells()}
    json.dump(spec, open(a.o, "w"), indent=1)
    print("wrote", a.o, len(spec["cells"]), "cells")


if __name__ == "__main__":
    main()
