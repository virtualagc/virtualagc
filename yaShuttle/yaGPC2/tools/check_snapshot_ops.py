#!/usr/bin/env python3
"""WHICH OPS' CODE A SNAPSHOT'S MEMORY STILL HOLDS: a check that a snapshot carries nothing but the code its scenarios may have.

    tools/check_snapshot_ops.py --ops2 FRESH_OPS2_CAPTURE --ops1 OPS1_CAPTURE [--ops3 OPS3_CAPTURE] [--ops6 ...] ROOT_OR_SNAPSHOT...

The resident memory of a GPC holds the code of the OPS it is in.  A fresh load of a volume leaves every word it does not own at
0 / 0xC6C6 / 0xC9FB.  A reference capture taken IN another OPS (--ops1: an ascent; --ops3: an entry) owns words the OPS 2 load leaves
unowned.  A snapshot is said to still hold that OPS' code if, of those words (non-fill in the reference, fill in the OPS 2 load), it
still has the reference's VALUE in more than THRESHOLD of them (run-time data can match by chance, never in bulk).  Exit status 1 if
a snapshot holds code of an OPS it is not allowed: by default only OPS 0/2/9 (--allow ops3 for the ones taken after the OPS 2 -> 3 transition,
which the owner's rule permits only for the descent snapshots: a set whose name matches --allow-glob).
"""
import argparse
import fnmatch
import glob
import os
import sys

import numpy as np

FILL = [0x0000, 0xC6C6, 0xC9FB]


def mem(d):
    return np.frombuffer(open(os.path.join(d, "gpc1.mem.bin"), "rb").read(), dtype=">u2")


def snapshots(paths):
    for p in paths:
        if os.path.isfile(os.path.join(p, "gpc1.mem.bin")):
            yield p
        else:
            for d in sorted(glob.glob(os.path.join(p, "*", "*"))):
                if os.path.isfile(os.path.join(d, "gpc1.mem.bin")):
                    yield d


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ops2", required=True, help="a capture of a FRESH load into OPS 2 of the volume (the unowned-word reference)")
    ap.add_argument("--ops1", help="a capture taken in OPS 1 (an ascent)")
    ap.add_argument("--ops3", help="a capture taken in OPS 3 (an entry)")
    ap.add_argument("--ops6", help="a capture taken in OPS 6")
    ap.add_argument("--threshold", type=float, default=0.01, help="share of the reference's words (default 0.01)")
    ap.add_argument("--allow-glob", action="append", default=[], metavar="OPS:GLOB",
                    help="OPS3:ST5-*/*  lets snapshots matching GLOB hold OPS 3 code (repeatable)")
    ap.add_argument("paths", nargs="+")
    a = ap.parse_args()
    unowned = np.isin(mem(a.ops2), FILL)
    refs = {}
    for name in ("ops1", "ops3", "ops6"):
        d = getattr(a, name)
        if d:
            r = mem(d)
            own = unowned & ~np.isin(r, FILL)
            refs[name.upper()] = (r, own)
    allow = [x.split(":", 1) for x in a.allow_glob]
    bad = 0
    root = a.paths[0]
    for d in snapshots(a.paths):
        m = mem(d)
        shown, flag = [], []
        for name, (r, own) in refs.items():
            held = int(((m == r) & own).sum())
            share = held / max(1, int(own.sum()))
            shown.append("%s %5.1f%%" % (name, 100 * share))
            rel = os.path.relpath(d, root) if os.path.isdir(root) and not os.path.isfile(os.path.join(root, "gpc1.mem.bin")) else d
            ok = any(o.upper() == name and fnmatch.fnmatch(rel, g) for o, g in allow)
            if share > a.threshold and not ok:
                flag.append(name)
        bad += bool(flag)
        print("%-64s %s%s" % (os.path.relpath(d, root) if os.path.isdir(root) else d, "  ".join(shown), "   <-- HOLDS " + ",".join(flag) if flag else ""))
    print("\n%s" % ("every snapshot holds only the code it may" if not bad else "%d snapshot(s) hold code of an OPS they may not" % bad))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
