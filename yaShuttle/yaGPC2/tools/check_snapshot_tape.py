#!/usr/bin/env python3
"""DOES A SNAPSHOT'S MEMORY HOLD ANY OF THE LOADS ITS TIER'S TAPE LEAVES OUT?  Checked against the tapes themselves.

    check_snapshot_tape.py --full FULL.mmv --tier TIER.mmv [--max N] ROOT_OR_SNAPSHOT...

The blocks FULL has and TIER lacks are the code the tier's holders must not get.  Those blocks are cut into windows of 16 halfwords;
windows with little variety (fill, tables of zeros) and windows that also occur anywhere in a block TIER keeps are discarded.  Each
snapshot's memory is then searched, at every halfword address, for the rest.  No reference capture is involved, so this stands
apart from check_snapshot_ops.py.  A snapshot fails with more than --max matching windows.  Exit status 1 if any fails.
Volumes are bare .mmv files (flight software: kept outside the repository).

THE ALLOWANCE.  A snapshot fails with more than ALLOWED matching windows.  Run-time data written in flight matches a removed block by
chance now and then (0-5 windows in correctly scrubbed STS-134 snapshots, 2026-12-05); memory still holding another OPS' code matches
hundreds to tens of thousands (946 at the least seen).  `flightwizard.py --scrub-check` runs this on the encrypted archives.
"""
import argparse
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abridge_volume as av                         # noqa: E402
from check_snapshot_ops import snapshots            # noqa: E402

W = 16
ALLOWED = 16                # matching windows a snapshot may have: see THE ALLOWANCE above
MULT = (np.random.RandomState(81134).randint(1, 2**31, W).astype(np.uint64) << np.uint64(32)) | np.uint64(0x9E3779B1)


def hashes(hw):
    """The hash of the window starting at every halfword of hw."""
    hw = hw.astype(np.uint64)
    h = np.zeros(len(hw) - W + 1, dtype=np.uint64)
    for k in range(W):
        h += (hw[k:len(hw) - W + 1 + k] + np.uint64(1)) * MULT[k]
    return h


def forbidden(full, tier):
    """The hashes of the windows found only in the blocks `tier` leaves out."""
    _, _, fb = av.read_volume(Path(full))
    _, _, tb = av.read_volume(Path(tier))
    removed = sorted(set(fb) - set(tb))
    if not removed:
        sys.exit("check_snapshot_tape: %s lacks no block of %s: nothing to look for (wrong pair of volumes?)" % (tier, full))
    kept = np.frombuffer(b"".join(tb[i] for i in sorted(tb)), dtype=">u2")
    gone = np.frombuffer(b"".join(fb[i] for i in removed), dtype=">u2")
    win = gone[:len(gone) // W * W].reshape(-1, W)
    s = np.sort(win, axis=1)
    varied = (np.diff(s.astype(np.int64), axis=1) != 0).sum(axis=1) >= 7      # at least 8 different halfwords
    h = hashes(gone)[::W][:len(win)][varied[:len(hashes(gone)[::W])]]
    h = np.setdiff1d(np.unique(h), hashes(kept))
    if len(h) < 1000:
        sys.exit("check_snapshot_tape: only %d distinctive windows in the removed blocks: too few to judge" % len(h))
    return h


def count(snapdir, bad):
    mems = sorted(f for f in os.listdir(snapdir) if f.startswith("gpc") and f.endswith(".mem.bin"))
    return sum(int(np.isin(hashes(np.frombuffer(open(os.path.join(snapdir, f), "rb").read(), dtype=">u2")), bad).sum()) for f in mems)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--full", required=True)
    ap.add_argument("--tier", required=True)
    ap.add_argument("--max", type=int, default=ALLOWED)
    ap.add_argument("paths", nargs="+")
    a = ap.parse_args()
    bad = forbidden(a.full, a.tier)
    print("%d distinctive windows in the blocks %s leaves out" % (len(bad), os.path.basename(a.tier)))
    n = failed = 0
    for d in snapshots(a.paths):
        c = count(d, bad)
        n += 1
        failed += c > a.max
        print("%6d  %s%s" % (c, d, "   <-- FAIL" if c > a.max else ""))
    if not n:
        sys.exit("check_snapshot_tape: no snapshot found")
    print("%d snapshot(s), %d fail" % (n, failed))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
