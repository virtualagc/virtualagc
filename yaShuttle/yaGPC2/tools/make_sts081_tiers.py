#!/usr/bin/env python3
"""THE STS-81 TAPE TIERS, built from the STS-134 whole volume (T1) -- the same four access tiers as STS-134's.

    tools/make_sts081_tiers.py T1.mmv --mem OPS1_CAPTURE_gpc1.mem.bin --con80 deck/CON80 --out DIR

T1 is the whole volume (OI340700-OPS1, sha256 9bdc5531...); OPS1_CAPTURE is the gpc1.mem.bin of a capture taken in OPS 1 on that volume
(sts134-count), which mission_reconfig needs to place the OPS 1 overlay's cells; CON80 is the deck the volume was built from.
Writes into DIR (never into the repository: they are flight software):

    S81-whole.mmv   the "everything" tier:  T1 + sts081-reconfig.json (MECO targets, SRB-sep delays, LC-39B nav base, CGNV_NUM_GPS_INSTALLED 0:
                    OV-104 flew STS-81 with no GPS) + BEN-118X TACAN at Ben Guerir's own field + the Ben Guerir runway 36 MLS
                    (make_sts081_ben_tacan.py, make_sts081_ben_mls.py: both labelled assumptions)
                    + the 1997 TACAN stations of the two ECAL fields a Mir launch can reach, in the OPS 1/6 copy of the table only
                    (make_sts081_ecal_tacan.py: NKT 75 and ILM 117 for Cherry Point, FMH 105 and LFV 94 for Otis; STS-86 Ascent Checklist)
    S81-no16.mmv    minus OPS 1/6 (abridge_volume.py --drop-mc 1):          deorbit, entry, landing, orbit
    S81-no136.mmv   minus OPS 1/3/6 (--drop-mc 1,3):                         orbit: rendezvous, docking, undocking, return
    S81-ops09.mmv   bootstrap, OPS 0 and OPS 9 only (--drop-mc 1,2,3,4,5,8): the IPL and pre-launch
    sts081-tiers.json  the sha256 of each (and the navaids files the BEN tables go with)

The prime TAL site stays the flown Zaragoza (area 4): the site a TAL lands at is the crew's SPEC 50 ITEM 40 choice (abort_sites.py).
Repeatable: the same inputs give the same bytes.  `abridge_volume.py ... --drop-mc 1,3` and `--drop-mc 1,2,3,4,5,8` on T1 itself reproduce
STS-134's T1-no136 (916a53b7...) and T1-ops09 (0769e54e...).
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FLIGHTS = os.path.join(os.path.dirname(os.path.dirname(HERE)), "discretePanel", "examples", "flights")
T1_SHA = "9bdc5531838c45957aa42ec50a6683d094c88159decf16376c2776713b6530c4"
TIERS = [("S81-no16", "1"), ("S81-no136", "1,3"), ("S81-ops09", "1,2,3,4,5,8")]


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def run(*cmd):
    r = subprocess.run([sys.executable] + [str(c) for c in cmd], capture_output=True, text=True)
    if r.returncode:
        sys.exit("make_sts081_tiers: %s failed:\n%s%s" % (os.path.basename(str(cmd[0])), r.stdout[-1500:], r.stderr[-1500:]))
    if " refused" in r.stdout and not any(l.rstrip().endswith(" 0 refused") for l in r.stdout.splitlines()):
        sys.exit("make_sts081_tiers: cells were refused (a different volume?):\n" + r.stdout[-1500:])
    return r.stdout


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("t1")
    ap.add_argument("--mem", required=True)
    ap.add_argument("--con80", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    if sha(a.t1) != T1_SHA:
        sys.exit("make_sts081_tiers: %s is not the whole volume T1 (sha256 %s)" % (a.t1, T1_SHA))
    os.makedirs(a.out, exist_ok=True)
    o = lambda n: os.path.join(a.out, n)
    run(os.path.join(HERE, "mission_reconfig.py"), os.path.join(FLIGHTS, "sts081-reconfig.json"), a.t1, "--mem", a.mem, "--out", o("step-a.mmv"))
    run(os.path.join(HERE, "make_sts081_ben_tacan.py"), o("step-a.mmv"), "--spec", o("ben-tacan.json"), "--navaids", o("ben118-navaids.txt"))
    run(os.path.join(HERE, "mission_reconfig.py"), o("ben-tacan.json"), o("step-a.mmv"), "--out", o("step-b.mmv"))
    run(os.path.join(HERE, "make_sts081_ben_mls.py"), o("step-b.mmv"), "--spec", o("ben-mls.json"), "--navaids", o("ben118-mls-navaids.txt"),
        "--navaids-in", o("ben118-navaids.txt"))
    run(os.path.join(HERE, "mission_reconfig.py"), o("ben-mls.json"), o("step-b.mmv"), "--out", o("step-c.mmv"))
    run(os.path.join(HERE, "make_sts081_ecal_tacan.py"), o("step-c.mmv"), "--spec", o("ecal-tacan.json"), "--navaids", o("ecal-navaids.txt"))
    run(os.path.join(HERE, "mission_reconfig.py"), o("ecal-tacan.json"), o("step-c.mmv"), "--out", o("S81-whole.mmv"))
    for n in ("step-a.mmv", "step-b.mmv", "step-c.mmv"):
        os.unlink(o(n))
    for name, drop in TIERS:
        run(os.path.join(HERE, "abridge_volume.py"), o("S81-whole.mmv"), "--con80", a.con80, "--drop-mc", drop, "-o", o(name + ".mmv"))
    man = {"base": T1_SHA, "tiers": {"S81-whole": sha(o("S81-whole.mmv"))}, "drop_mc": dict(TIERS),
           "navaids": {"tacan_only": "tools/sites/sts081-ben118-navaids.txt", "tacan_mls": "tools/sites/sts081-ben118-mls-navaids.txt",
                         "ecal": "tools/sites/sts081-ecal-navaids.txt"}}
    for name, _ in TIERS:
        man["tiers"][name] = sha(o(name + ".mmv"))
    for k, v in (("ben118-navaids.txt", "sts081-ben118-navaids.txt"), ("ben118-mls-navaids.txt", "sts081-ben118-mls-navaids.txt"),
                 ("ecal-navaids.txt", "sts081-ecal-navaids.txt")):
        if open(o(k)).read() != open(os.path.join(HERE, "sites", v)).read():
            print("note: %s differs from the repository's tools/sites/%s" % (k, v))
    json.dump(man, open(o("sts081-tiers.json"), "w"), indent=1)
    for k, v in man["tiers"].items():
        print("%-10s %s" % (k, v))


if __name__ == "__main__":
    main()
