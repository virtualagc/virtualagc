#!/usr/bin/env python3
"""Audit a linked OI-30 build: every #C program that addresses its #D DSR-relative must have that #D in sector 0 or 1.

    oi30_dsr_audit.py C80_DIR [PHASE ...]      exit 1 if any program is wrong

OI-30.17's compiler addresses a program's #D data one of two ways.  *Remote*: `LHI R1,#D` followed by `NHI R1,X'7FFF'` --
the offset only, and the sector comes from the frame, so the #D can be anywhere (sector 7 holds most of them).  *Plain*:
`LHI R1,#D` with bit 15 set for any sector but 0, and nothing loads a DSR -- the data is read through the DSR the program was
entered with, which is 1.  A plain program whose #D the linker put in sector 7 reads the wrong words (GP8HYD took a table
pointer of 1, stored through 0x1B4 and took a store-protect check).  Sector placement therefore comes from OI-34's CON80
only for programs OI-34 also compiled the same way; this audit is what catches the rest.
"""
import collections
import re
import json
import os
import sys
from pathlib import Path

SRC = os.path.expanduser(os.environ.get("TOOLCHAIN_SRC", "~/work/oi30/tc/nsts-sdl-dps/src"))
sys.path.insert(0, SRC)
from ap101Utils import mmbstamp as mb  # noqa: E402


def audit(c80, phase):
    lib = mb.LibModule.read(Path(c80) / ("PHASE%s.lib" % phase))
    h = {}
    for x in lib.extents:
        for i in range(x.hwLength):
            h[x.address // 2 + i] = (x.data[2 * i] << 8) | x.data[2 * i + 1]
    j = json.load(open(Path(c80) / ("PHASE%s" % phase) / ("PHASE%s.sym.json" % phase)))
    S = {s["name"]: s for s in j["sections"]}
    cnt = collections.Counter()
    bad = []
    for n, s in S.items():
        if not n.startswith("#CG"):
            continue
        d = S.get("#DG" + n[3:])
        if not d:
            continue
        a = s["address"]
        dsec = d["address"] >> 15
        low = (d["address"] & 0x7FFF) | (0x8000 if dsec else 0)
        hit = next((k for k in range(14) if h.get(a + k) == 0xE9F3 and h.get(a + k + 1) in (low, d["address"] & 0x7FFF)), None)
        if hit is None:
            cnt["unknown"] += 1
            continue
        masked = h.get(a + hit + 2) == 0xB6E1 and h.get(a + hit + 3) == 0x7FFF
        cnt["remote" if masked else "plain"] += 1
        if not masked and dsec > 1:
            bad.append((n, hex(d["address"]), dsec))
    return cnt, bad


AUX = re.compile(r"^[A-Z]\d([A-Z0-9]{5,7})$")


def audit_aux(c80, phase):
    """An auxiliary procedure A<n>/B<n><NAME> is called by a 16-bit address in its parent #C<NAME>'s sector (SCAL R0,X'FEBC' = the
    caller's BSR sector + the low 15 bits).  One placed in the neighbouring sector is called at the wrong address: #CGYAADT (sector 5)
    called A1GYAADT (sector 4, 0x27EBC) as 0x2FEBC, in the middle of #CGKUIMU, and the IMU-align item processor ran with the air-data
    procedure's registers -- zeroing the MPS gimbal commands the next pass converted (a program check on every cycle)."""
    j = json.load(open(Path(c80) / ("PHASE%s" % phase) / ("PHASE%s.sym.json" % phase)))
    S = {s["name"]: s for s in j["sections"]}
    bad = []
    for n, s in S.items():
        m = AUX.match(n)
        par = S.get("#C" + m.group(1)) if m else None
        if par and s["size"] and (s["address"] >> 15) != (par["address"] >> 15):
            bad.append((n, hex(s["address"]), "parent", par["name"], hex(par["address"])))
    return bad


def audit_event(c80, phase):
    """A process-descriptor csect #E<NAME> is named by a 16-bit data field that SCHEDULE reads with the DSR in effect: it must be in sector 0 or 1.
    #EGEHRTL at 0x17FCA (sector 2) meant GEH_RTLS_LFE never ran in OPS 6: no gravity refresh, no nav aids, a state 100 kft wrong."""
    j = json.load(open(Path(c80) / ("PHASE%s" % phase) / ("PHASE%s.sym.json" % phase)))
    return [(s["name"], hex(s["address"])) for s in j["sections"] if s["name"].startswith("#E") and s["size"] and (s["address"] >> 15) > 1
            and phase not in ("15",)]


def main():
    c80 = sys.argv[1]
    phases = sys.argv[2:] or sorted(p[5:7] for p in os.listdir(c80) if p.startswith("PHASE") and p.endswith(".lib"))
    rc = 0
    for ph in phases:
        try:
            cnt, bad = audit(c80, ph)
        except FileNotFoundError:
            continue
        print("PHASE%s: %s%s" % (ph, dict(cnt), "" if not bad else "  WRONG SECTOR: %s" % bad))
        rc |= bool(bad)
        eb = audit_event(c80, ph)
        if eb:
            print("PHASE%s: PROCESS DESCRIPTOR OUTSIDE SECTORS 0/1: %s" % (ph, eb))
            rc = 1
        ab = audit_aux(c80, ph)
        if ab:
            print("PHASE%s: AUXILIARY IN THE WRONG SECTOR: %s" % (ph, ab))
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
