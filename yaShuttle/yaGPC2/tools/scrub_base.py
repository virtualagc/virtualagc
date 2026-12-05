#!/usr/bin/env python3
"""SCRUB THE END-OF-ASCENT SNAPSHOT, the one every later orbit snapshot is flown from, of the code its tier's volume leaves out.

    scrub_base.py --capture BASE --reference FRESH_OPS2_CAPTURE --addresses sites/sts134-scrub-addresses.json --full FULL.mmv --tier TIER.mmv

ONLY THE BASE.  Applied to a snapshot taken later in a flight this destroys run-time data (tried on STS-134 2026-12-05: the scrubbed
rendezvous snapshots did not hold or did not capture); scrub the base and fly the later snapshots from it.

ONLY THE PROVEN ADDRESSES.  The words listed take the fresh OPS 2 load's values.  Resetting EVERY word the fresh load leaves unowned
looks equivalent and is not: on a new ascent capture it passed the memory search and PASS stopped on an invalid instruction 3 ms after
the restore (2026-12-05).  The result is searched with check_snapshot_tape.py; the capture is recorded as the TIER volume's.
Exit status 1, and nothing written, if more than that tool's allowance of windows is left.
"""
import argparse
import hashlib
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_snapshot_tape as T                     # noqa: E402

def mem(path):
    return np.frombuffer(open(path, "rb").read(), dtype=">u2").copy()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--capture", required=True)
    ap.add_argument("--reference", required=True)
    ap.add_argument("--addresses", required=True)
    ap.add_argument("--full", required=True)
    ap.add_argument("--tier", required=True)
    a = ap.parse_args()
    bad = T.forbidden(a.full, a.tier)
    ref = mem(os.path.join(a.reference, "gpc1.mem.bin"))
    path = os.path.join(a.capture, "gpc1.mem.bin")
    m = mem(path)
    print("windows of left-out code before: %d" % int(np.isin(T.hashes(m), bad).sum()))
    spec = json.load(open(a.addresses))
    mask = np.zeros(len(m), dtype=bool)
    for lo, hi in spec["ranges"]:
        mask[lo:hi + 1] = True
    changed = int((mask & (m != ref)).sum())
    m[mask] = ref[mask]
    left = int(np.isin(T.hashes(m), bad).sum())
    print("%d words reset at the listed addresses; windows of left-out code left: %d" % (changed, left))
    if left > T.ALLOWED:
        sys.exit("scrub_base: too much is left; the capture is not changed")
    open(path, "wb").write(m.astype(">u2").tobytes())
    vp = os.path.join(a.capture, "vehicle.json")
    v = json.load(open(vp))
    v["tape"], v["tapeSha256"] = os.path.abspath(a.tier), hashlib.sha256(open(a.tier, "rb").read()).hexdigest()
    v.pop("tapeSha256Also", None)
    json.dump(v, open(vp, "w"), indent=1)


if __name__ == "__main__":
    main()
