#!/usr/bin/env python3
"""SET WHICH TIME CRT 1's FIRST LINE SHOWS, in snapshots already taken: MET (SPEC 2 ITEM 2) or GMT (ITEM 1).

    set_time_display.py ROOT [--gmt] [--skip GLOB ...] [--dry-run]

The choice is one halfword of PASS's memory, byte 0x4654 of gpc1.mem.bin: 1 = GMT (what PASS starts with), 2 = MET.  It is the word
SPEC 2 ITEM 1/2 set in the OPS 2 and OPS 3 code alike, and it carries across OPS transitions.  Found by restoring one end-of-ascent
snapshot with and without ITEM 2 and diffing the captures; checked by patching it and watching the header (MEDS2's NSTS_CLOCK_LOG):
patched, an OPS 2 snapshot showed 000/00:54:39 and an OPS 3 (entry) snapshot 010/04:48:19 on line 1, the unpatched GMT.

Snapshots taken BEFORE the count (IPL, uplink, the launch start) are to be left GMT: fly_sts134 count() selects MET there, as the
countdown procedures (KSC OMI S0007VL4 49-360..362) do.  Use --skip for them.  Only a word that is 1 or 2 is touched.
"""
import argparse
import fnmatch
import glob
import os
import sys

OFFSET = 0x4654


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("root")
    ap.add_argument("--gmt", action="store_true", help="select GMT instead")
    ap.add_argument("--skip", action="append", default=[], metavar="GLOB", help="SET/NAME patterns to leave alone")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    want = 1 if a.gmt else 2
    n = same = skipped = 0
    for p in sorted(glob.glob(os.path.join(a.root, "*", "*", "gpc1.mem.bin"))):
        name = "/".join(p.split(os.sep)[-3:-1])
        if any(fnmatch.fnmatch(name, g) for g in a.skip):
            skipped += 1
            continue
        b = bytearray(open(p, "rb").read())
        cur = int.from_bytes(b[OFFSET:OFFSET + 2], "big")
        if cur not in (1, 2):
            sys.exit("set_time_display: %s holds %d at 0x%x, not 1 or 2: not the PASS this was found in; nothing more changed" % (name, cur, OFFSET))
        if cur == want:
            same += 1
            continue
        if not a.dry_run:
            b[OFFSET:OFFSET + 2] = want.to_bytes(2, "big")
            open(p, "wb").write(b)
        n += 1
    print("set_time_display: %d snapshot(s) %s %s, %d already, %d skipped" % (n, "would be set to" if a.dry_run else "set to", "GMT" if a.gmt else "MET", same, skipped))


if __name__ == "__main__":
    main()
