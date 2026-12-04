#!/usr/bin/env python3
"""THE LANDING SITES A MISSION CAN ABORT TO, from the tape's own runway table, and how the crew picks one.

PASS's CGNS_RW_AREA_TABLE holds 90 runways, two to an AREA: area N has runway slots 2N-1 and 2N (area 1 = KSC 15/33, the default on
entering OPS 3; area 2 = Ben Guerir; 3 = Moron; 4 = Zaragoza; 7 = Cherry Point, 8 = Oceana, 9 = Wallops, 15 = Gabreski, 16 = Cape Cod, 17 =
Pease, 29 = Istres (FMI), ... through the Canadian and Atlantic sites, Hawaii, Guam, Wake, Northrup and Edwards).  The flight's I-load fills the
whole table, so every tape of a flight already carries every site it could land at (STS-134's tapes: 45 areas, 90 runways); what a run needs is
the site's NAME, its AREA and its runway's height, and the crew's keystroke to choose it.

THE KEYSTROKE.  The TAL site is chosen on SPEC 50 HORIZ SIT, ITEM 40 + area number, EXEC (GKFHOR.hal CASE 1 key 0: allowed only in OPS 1, before
an abort is declared; it sets CGNS_TAL_AREA_SEL and is refused for an area that is not a TAL target, CGGS_TARGET_INDEX <= 0).  The STS-134
Ascent Checklist's "TAL SITE (MCC)  3(4,29)  check ITEM 40" and its ZZA / MRN / FMI "TAL REDESIGNATION" cue cards are this step.  No tape
patch is needed to fly a different site.

The table is read from tools/sites/sts134-abort-navaids.txt (the file tools/abort_navaids.py writes from a flown I-load: 'runway SLOT ID lat lon
alt az'), or from the run's YAGPC_NAVAIDS when that has the runways.
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SITES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(HERE))), "yaGPC2", "tools", "sites")
ALL_SITES_FILE = os.path.join(SITES_DIR, "sts134-abort-navaids.txt")


def load(path=None):
    """-> {CODE: {"area": int, "alt": ft above the ellipsoid, "runways": [(slot, id, lat, lon, alt, az), ...]}}.  A code that appears in more than one area
    (BEN, MRN and ZZA are repeated in areas 12-14) keeps its LOWEST area, the one the checklist uses."""
    path = path or ALL_SITES_FILE
    sites = {}
    for l in open(path):
        p = l.split()
        if len(p) < 7 or p[0] != "runway":
            continue
        slot, rid = int(p[1]), p[2]
        code = rid.rstrip("0123456789")
        area = (slot + 1) // 2
        row = (slot, rid, float(p[3]), float(p[4]), float(p[5]), float(p[6]))
        s = sites.setdefault(code, {"area": area, "alt": row[4], "runways": []})
        if area == s["area"]:
            s["runways"].append(row)
    return sites


def codes(path=None):
    return sorted(load(path))


def find(code, path=None):
    """The site's entry, or SystemExit saying which codes exist."""
    s = load(path)
    c = (code or "").upper()
    if c not in s:
        raise SystemExit("abort_sites: no site %r in the tape's runway table (%s); sites: %s" % (code, path or ALL_SITES_FILE, " ".join(sorted(s))))
    return s[c]


def tal_site_keys(area):
    """The crew's SPEC 50 ITEM 40 entry for a TAL site, as the keystroke script the panel plays (OPS 1)."""
    # the panel's keyboard takes one key a digit: "2 9", not "29"
    return "+1     keys SPEC 5 0 PRO\n+8     keys ITEM 4 0 + %s EXEC\n+8     keys RESUME\n" % " ".join(str(area))


if __name__ == "__main__":
    for c, s in sorted(load().items(), key=lambda kv: kv[1]["area"]):
        print("%-4s area %2d  %5.0f ft  %s" % (c, s["area"], s["alt"], " ".join(r[1] for r in s["runways"])))
