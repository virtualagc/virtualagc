#!/usr/bin/env python3
"""patch_deucflm.py -- put a corrected CRT format table (DEUCFLM) into the IDP memory images of snapshots.

THE PROBLEM (ledger #374).  The OI-30 tape shipped as b35 has its CRT format slots one position early after PFS's derived CFSYSIN
dropped the formats OI-30.17 lacks, so SPEC 23 and SPEC 51 answer 'NO CFMT BKGD' (the page's data and no labels).  b37's CFSYSIN keeps
every dropped slot as SPARE and the labels are right.  The table is loaded into each IDP at IPL, so every snapshot taken since carries
the old one in idpN.mem.bin -- at offset 0x200, 7314 bytes (3657 halfwords: CFIT, bodies, padding, checksum) -- and a new tape alone does
not reach a run that starts from a snapshot.

WHAT THIS DOES.  For each snapshot directory it overwrites that region in idp1..idp4.mem.bin with the corrected table, but ONLY
where the region is byte-for-byte the table it replaces (--old, default the b35 table); an image holding anything else is left alone
and said so.  Nothing else is touched: the GPC's memory (its three DEUCFLM copies are the source for an IDP load, which a restored
run does not make) and the IDP state files are unchanged.

    patch_deucflm.py --old b35/w/DEUCFLM.bin --new b37/w/DEUCFLM.bin DIR [DIR ...]      (DIR: a snapshot, or a folder of them)
    patch_deucflm.py --check ... DIR                                                  report which table each image holds

Not flight software: it moves bytes between two files that the tape build already writes.
"""
import argparse
import os
import sys

OFFSET = 0x200
SIZE = 7314


def images(root):
    """idp*.mem.bin under root (a snapshot directory or a folder of them)."""
    for d, _dirs, files in os.walk(root):
        for f in sorted(files):
            if f.startswith("idp") and f.endswith(".mem.bin"):
                yield os.path.join(d, f)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--old", help="DEUCFLM.bin the images hold now (the shipped b35 table)")
    ap.add_argument("--new", help="DEUCFLM.bin to put in (b37's: the slots kept as SPARE)")
    ap.add_argument("--check", action="store_true", help="only report")
    ap.add_argument("dirs", nargs="+")
    a = ap.parse_args(argv)
    old = open(a.old, "rb").read() if a.old else None
    new = open(a.new, "rb").read() if a.new else None
    for blob, name in ((old, "--old"), (new, "--new")):
        if blob is not None and len(blob) != SIZE:
            sys.exit("%s is %d bytes, not %d" % (name, len(blob), SIZE))
    if not a.check and (old is None or new is None):
        sys.exit("--old and --new are both needed (or --check)")
    n_new = n_done = n_skip = 0
    for root in a.dirs:
        for f in images(root):
            img = bytearray(open(f, "rb").read())
            seg = bytes(img[OFFSET:OFFSET + SIZE])
            kind = "old" if seg == old else "new" if seg == new else "other"
            if a.check or kind != "old":
                print("%-5s %s" % (kind, f))
                n_new += kind == "new"
                n_skip += kind == "other"
                continue
            img[OFFSET:OFFSET + SIZE] = new
            tmp = f + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(img)
            os.replace(tmp, f)
            n_done += 1
            print("patched %s" % f)
    print("%d patched, %d already the new table, %d holding something else" % (n_done, n_new, n_skip))
    return 1 if n_skip and not a.check else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
