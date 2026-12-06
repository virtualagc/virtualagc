#!/usr/bin/env python3
"""Fetch NASA's 500 m Blue Marble Next Generation pictures into cache/bm500/raw/ (a MAINTAINER step, like fetch_assets.py).

    prepare_bm500.py [--month N] [--tiles A1,B1,...]

pack_archives.py makes the monthly archives users download (portview-bm500-MM.7z) from these, and convert_bm500.py turns them into the
textures portview draws.  Users never fetch from NASA: availability there is not to be relied on.
"""
import argparse
import os
import subprocess
import sys

import convert_bm500 as C

MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
URL = ("https://assets.science.nasa.gov/content/dam/science/esd/eo/images/bmng/bmng-base/%s/world.2004%02d.3x21600x21600.%s.jpg")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--month", type=int, help="1-12 (default: all)")
    ap.add_argument("--tiles", default=",".join(C.TILES))
    a = ap.parse_args()
    os.makedirs(C.RAW, exist_ok=True)
    for m in ([a.month] if a.month else range(1, 13)):
        for t in a.tiles.split(","):
            out = C.source_path(m, t)
            if os.path.exists(out):
                continue
            print("fetching", os.path.basename(out), flush=True)
            if subprocess.call(["curl", "-s", "-f", "-L", "-o", out + ".part", URL % (MONTHS[m - 1], m, t)]) != 0:
                sys.exit("prepare_bm500: could not fetch %s" % os.path.basename(out))
            os.replace(out + ".part", out)


if __name__ == "__main__":
    main()
