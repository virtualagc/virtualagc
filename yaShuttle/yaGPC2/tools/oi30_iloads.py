#!/usr/bin/env python3
"""STS-134's FLOWN I-LOADS, CARRIED ONTO AN OI-30 VOLUME BY VARIABLE NAME.

    tools/oi30_iloads.py --work ~/work/oi30/w19 --sdf30 ~/work/oi30/OI301700/SDFLIB \
        --volume IN.mmv --out OUT.mmv [--dry-run]

tools/flown_iloads.py patches a volume with the cells in which STS-134's own build of a memory configuration
(PFS/mafgen/pure-G16.fcm) differs from the generic one (G16.fcm), by csect and offset.  OI-30 has neither dump, and its
compools are not all laid out as OI-34's (30 of the 111 they share differ in size), so offsets cannot carry over.
This tool carries each differing OI-34 cell over by the NAME of the variable it belongs to (SDF offsets of both
releases), keeps the cell's position inside the variable, and refuses a variable whose size differs.  It then builds a
synthetic OI-30 generic/flown pair of images (the OI-30 phase libraries laid out as a memory image, and the same with
the transplanted cells) and lets flown_iloads.patch_volume write them into the volume with its checksum re-stamping.
Configuration G16 (OPS 1); the resident phase 2 and phases 4-7.
"""
import argparse, json, os, sys, types
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import flown_iloads as FI
import pasvar

NEVER = set(FI.NEVER_SET)


def image30(work, tc_src, phases=("02", "04", "05", "06", "07")):
    sys.path.insert(0, tc_src)
    from pathlib import Path
    from ap101Utils import mmbstamp as mb
    img = np.zeros(1 << 19, dtype=np.int64)
    cs = {}
    resident = set()
    from pathlib import Path as _P
    for ph0 in ("01", "03", "08", "09", "10", "12", "13", "14", "15", "18"):
        q = _P(work) / "c80" / ("PHASE%s.lib" % ph0)
        if q.exists():
            resident.update(x["name"] for x in mb._lib_sym(q)["sections"] if x.get("size"))
    for ph in phases:
        p = Path(work) / "c80" / ("PHASE%s.lib" % ph)
        for x in mb._lib_sym(p)["sections"]:
            if x.get("size"):
                if ph == "02":
                    resident.add(x["name"])
                cs[x["name"]] = {"start": x["address"], "end": x["address"] + x["size"] - 1}
        for x in mb.LibModule.read(p).extents:
            base = x.address // 2
            for i in range(x.hwLength):
                img[base + i] = (x.data[2 * i] << 8) | x.data[2 * i + 1]
    return img, cs, resident


def sizes(vars_):
    o = sorted(set(v.offset for v in vars_.values()))
    nxt = {a: b for a, b in zip(o, o[1:])}
    return {n: (v.offset, nxt.get(v.offset)) for n, v in vars_.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--sdf30", required=True)
    ap.add_argument("--sdf34", default=os.path.expanduser("~/pass-build/OI340700/SDFLIB"))
    ap.add_argument("--tc-src", default=os.path.expanduser("~/work/oi30/tc/nsts-sdl-dps/src"))
    ap.add_argument("--volume")
    ap.add_argument("--splice-libs", action="store_true",
                    help="write the carried cells into the phase libraries (04-07) instead of a finished volume")
    ap.add_argument("--out")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()

    a34, b34, cs34 = FI.dumps("G16")
    n = min(len(a34), len(b34))
    a30, cs30, resident = image30(a.work, a.tc_src)
    b30 = a30.copy()
    L34, L30 = pasvar.SDFLib(a.sdf34), pasvar.SDFLib(a.sdf30)
    moved = skipped = 0
    why = {}
    for cname, r in sorted(cs34.items()):
        if not cname.startswith("#PC") or cname in ("#PCGN13R",) or cname not in cs30 or cname in resident:
            continue
        diff = np.nonzero(a34[r["start"]:r["end"] + 1] != b34[r["start"]:r["end"] + 1])[0]
        if not len(diff):
            continue
        comp = cname[2:]
        try:
            c34, c30 = L34.compool(comp), L30.compool(comp)
        except Exception as e:
            why["no sdf"] = why.get("no sdf", 0) + len(diff)
            skipped += len(diff)
            continue
        s34, s30 = sizes(c34.vars), sizes(c30.vars)
        by_off = sorted((v[0], nm) for nm, v in s34.items())
        for off in diff:
            off = int(off)
            cand = [x for x in by_off if x[0] <= off]
            if not cand:
                skipped += 1; why["no var"] = why.get("no var", 0) + 1
                continue
            vo, nm = cand[-1]
            rel = off - vo
            end34 = s34[nm][1]
            if nm in NEVER:
                skipped += 1; why["never"] = why.get("never", 0) + 1
                continue
            if nm not in s30:
                skipped += 1; why["not in OI-30"] = why.get("not in OI-30", 0) + 1
                continue
            end30 = s30[nm][1]
            sz34 = None if end34 is None else end34 - vo
            sz30 = None if end30 is None else end30 - s30[nm][0]
            if sz34 != sz30:
                skipped += 1; why["size differs"] = why.get("size differs", 0) + 1
                if a.verbose:
                    print("  %s %s size %s -> %s" % (cname, nm, sz34, sz30))
                continue
            t = cs30[cname]["start"] + s30[nm][0] + rel
            if t > cs30[cname]["end"]:
                skipped += 1; why["out of csect"] = why.get("out of csect", 0) + 1
                continue
            b30[t] = b34[r["start"] + off]
            moved += 1
    print("cells carried: %d; skipped %d %s" % (moved, skipped, why))
    if a.splice_libs:
        sys.path.insert(0, a.tc_src)
        from pathlib import Path
        from ap101Utils import mmbstamp as mb
        cells = np.nonzero((a30 != b30))[0]
        for ph in ("04", "05", "06", "07"):
            p = Path(a.work) / "c80" / ("PHASE%s.lib" % ph)
            lib = mb.LibModule.read(p)
            have = set()
            for x in lib.extents:
                have.update(range(x.address // 2, x.address // 2 + x.hwLength))
            n = 0
            for name, r in cs30.items():
                if name in resident or not name.startswith("#PC"):
                    continue
                cc = [int(c) for c in cells if r["start"] <= c <= r["end"] and int(c) in have]
                i = 0
                while i < len(cc):
                    j = i
                    while j + 1 < len(cc) and cc[j + 1] == cc[j] + 1:
                        j += 1
                    mb._splice(lib, cc[i], [int(b30[c]) for c in range(cc[i], cc[j] + 1)], name)
                    n += j - i + 1
                    i = j + 1
            lib.write(p)
            print("  PHASE%s.lib: %d I-load cells written" % (ph, n))
        return
    d = os.path.join(a.work, "mafgen30")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "G16.fcm"), "wb").write(a30.astype(">u2").tobytes())
    open(os.path.join(d, "pure-G16.fcm"), "wb").write(b30.astype(">u2").tobytes())
    json.dump(cs30, open(os.path.join(d, "csects-G16.json"), "w"))
    FI.MAFGEN = d + "/"
    FI.var_resolver = lambda *x, **k: (lambda addr, csect: None)
    args = types.SimpleNamespace(volume=a.volume, out=a.out, dry_run=a.dry_run, verbose=a.verbose)
    FI.patch_volume(args, ["G16"], ["#PC*"], ["#PCGN13R", "#PFCMGPT"])


if __name__ == "__main__":
    main()
