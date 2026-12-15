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

PHASE_CFG = {"04": "G16", "05": "G2", "06": "G3", "07": "G8"}   # the memory configuration each phase library is
# CGGS_R_GO_RAMP is the SQUARE of the range inside which autoland takes its height from the RADAR ALTIMETER (GHEUPG.hal:433-437, the same
# use in OI-34's source).  OI-30's source default is 16,000,000 (a 4,000 ft radius); STS-134's own build holds 0.0, which would keep
# the radar altimeter off for the whole flight -- a DASS dump artifact (a day-of-launch I-load not applied), not a design.  Carried, it
# zeroed the constant on every OI-30 tape through b34: no OI-30 autoland ever used the radar altimeter (CGGB_RAW_RA_PROC_MFE stayed
# 0 in every snapshot), so the no-MLS ECAL runways flared on a barometric/nav height ~20 ft too high (ledger #385).
NEVER = set(FI.NEVER_SET) | {"CGGS_R_GO_RAMP"}
# The program-data csects whose flown cells are the abort I-loads (tools/sites/sts134-abort-iloads.json's list).  NOT the rest of
# the #DG csects: #DGSRRSL (the RSLS countdown timing), #DGG31ST (first stage), ... carry the launch day's own values, and
# with them the vehicle never started its engines.
DG_ABORT = {"#DGG42ND", "#DGG9GLI", "#DGHHPHA", "#DGDORTL", "#DGEHRTL", "#DGSTETS", "#DGSSSSM", "#DGSMMPS", "#DGSFABT",
            "#DGSQASC",
            # THE RENDEZVOUS AND ORBIT-NAV PROGRAM DATA (the flown I-loads from DASS_G2.ASC's PATCH SUMMARY; every one holds the same size in both releases).
            # The OI-30 source's placeholders (GLQREN's four sensor-bias INITs are 1.0 rad, flown 0) put a 57 deg residual on the first sensor mark, the
            # radar was then rejected, the nav filter ran 238 kft off, and COMPUTE T1 died with ALARM KILL (ledger #375).
            "#DGLQREN", "#DGLJRCV", "#DGLUACC", "#DGL6COV", "#DGLGCOA", "#DGLRREN", "#DGLCSTA", "#DGLWRNP", "#DGLTREF", "#DGL5NAV", "#DGLBRRA",
            "#DGWSORB", "#DGWWORB", "#DGWYORB", "#DGWXORB", "#DGWGORB", "#DGWRORB"}
SRC = {}                      # OI-30 address -> the OI-34 address its value came from (for audits)


def image30(work, tc_src, phases=("02", "04", "05", "06", "07")):
    sys.path.insert(0, tc_src)
    from pathlib import Path
    from ap101Utils import mmbstamp as mb
    img = np.zeros(1 << 19, dtype=np.int64)
    cs = {}
    resident = set()
    from pathlib import Path as _P
    # RESIDENT = in the memory every configuration shares (phases 01-03).  The other OPS overlays (08 OPS 2, 09, 12-15, 18 ...) are
    # different memory configurations: a compool that also sits in one of them is still an ordinary G16/G3 compool here.  Counting
    # them as resident dropped #PCGEIPB's flown cells (CGGV_MASS_HFE stayed at the 57,979 placeholder, so a TAL entry -- which has
    # no OPS 2 to set the mass -- ran with q-bar 9x too high and lost control at 170 kft; ledger #373).
    for ph0 in ("01", "03"):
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
    ap.add_argument("--sites", default="ksc,edw,ecal-tacan",
                    help="landing-site files (tools/sites/<name>.json) written into CGN13R's runway, MLS and TACAN area "
                         "tables of the G16 and G3 phase libraries (tools/landing_sites.py's cells, moved to OI-30's #PCGN13R; "
                         "its layout is OI-34's)")
    ap.add_argument("--tc-src", default=os.path.expanduser("~/work/oi30/tc/nsts-sdl-dps/src"))
    ap.add_argument("--splice-libs", action="store_true", required=True,
                    help="write the carried cells into the phase libraries (04-07) instead of a finished volume")
    a = ap.parse_args()

    dumps34 = {}
    L34, L30 = pasvar.SDFLib(a.sdf34), pasvar.SDFLib(a.sdf30)
    c34c, c30c = {}, {}

    def comp(L, cache, name):
        if name not in cache:
            try:
                cache[name] = L.compool(name)
            except Exception:
                cache[name] = None
        return cache[name]

    def carry(cs30, resident, cfg, gen30=None):
        """{OI-30 address: value}: STS-134's flown cells of memory configuration cfg, moved by variable name."""
        if cfg not in dumps34:
            dumps34[cfg] = FI.dumps(cfg)
        a34, b34, cs34 = dumps34[cfg]
        out = {}
        moved = skipped = 0
        why = {}
        for cname, r in sorted(cs34.items()):
            # ENTRY (G3) PROGRAM DATA: every #DG csect, not an allowlist.  GYDNAV's drag-coefficient constants (KCD1-6, #DGYDNAV) were the
            # source placeholders on OI-30, so PASS's nav q-bar ran 3-4x high (812 vs OI-34's 258 at V 3,270), the entry flight control scheduled on
            # it, and an alpha excursion at Mach 2.6 cost 50-80 kft of energy: the intermittent final-approach stall (ledger #376).  ~50 G3 #DG
            # csects carry flown cells.  The size and same-default guards below still apply; the G16 ascent keeps its allowlist (#DGSRRSL etc.
            # hold launch-day values and stopped the engines starting).
            all_dg = cfg == "G3" and cname.startswith("#DG")
            # OPS 6 (G16, where the ECAL and RTLS entries fly) runs the SAME entry software as OPS 3 (GYDNAV, air data, the aerojet DAP ...) from its own
            # copy of these csects, which ledger #376's fix (G3 only) left at the source placeholders: PASS's nav q-bar read ~2x truth, three ECALs
            # departed and the others peaked at 21-39 deg alpha (ledger #391).  Carry a G16 #DG csect (its OWN flown G16 cells) when the csect is in
            # G3 too and the flown dump changes it in both.
            if cfg == "G16" and cname.startswith("#DG") and cname not in DG_ABORT:
                if "G3" not in dumps34:
                    dumps34["G3"] = FI.dumps("G3")
                a3, b3, cs3 = dumps34["G3"]
                r3 = cs3.get(cname)
                if r3 is not None and (r3["end"] - r3["start"]) == (r["end"] - r["start"]):
                    g16a, g16b = a34[r["start"]:r["end"] + 1], b34[r["start"]:r["end"] + 1]
                    g3a, g3b = a3[r3["start"]:r3["end"] + 1], b3[r3["start"]:r3["end"] + 1]
                    if (g16a != g16b).any() and (g3a != g3b).any():
                        all_dg = True
                        why.setdefault("_g16_shared_with_g3", set()).add(cname)
            # and the GRTLS (OPS 6) flight control and air data program data, G16-only csects (#DGFKGRT and #DGFNGRT are refused for size)
            if cfg == "G16" and cname in ("#DGCHGRT", "#DGCIGRT", "#DGFHGRT", "#DGFIGRT", "#DGFJGRT", "#DGFKGRT", "#DGFNGRT", "#DGYXADT"):
                all_dg = True
                why.setdefault("_g16_grtls", set()).add(cname)
            if (cname in DG_ABORT or all_dg) and cname in cs30 and cname not in resident:
                # a program's own data csect (no compool, so no variable names): the flown cells move by offset, only
                # where the csect has the same size in both releases and the generic cell agrees
                if (cs30[cname]["end"] - cs30[cname]["start"]) != (r["end"] - r["start"]):
                    why["#DG size differs"] = why.get("#DG size differs", 0) + 1
                    why.setdefault("_names", set()).add("%s: size %d -> %d" % (cname, r["end"] - r["start"] + 1, cs30[cname]["end"] - cs30[cname]["start"] + 1))
                    continue
                for off in np.nonzero(a34[r["start"]:r["end"] + 1] != b34[r["start"]:r["end"] + 1])[0]:
                    off = int(off)
                    t = cs30[cname]["start"] + off
                    if gen30 is not None and t in gen30 and gen30[t] != int(a34[r["start"] + off]):
                        skipped += 1; why["#DG default differs"] = why.get("#DG default differs", 0) + 1
                        continue
                    out[t] = int(b34[r["start"] + off])
                    SRC[t] = r["start"] + off
                    moved += 1
                continue
            if not cname.startswith("#PC") or cname in ("#PCGN13R",) or cname not in cs30 or cname in resident:
                continue
            diff = np.nonzero(a34[r["start"]:r["end"] + 1] != b34[r["start"]:r["end"] + 1])[0]
            if os.environ.get("OI30_TRACE") == cname:
                print("TRACE %s cfg %s: %d differing cells; first offsets %s" % (cname, cfg, len(diff), list(map(int, diff[:6]))))
            if not len(diff):
                continue
            c34, c30 = comp(L34, c34c, cname[2:]), comp(L30, c30c, cname[2:])
            if c34 is None or c30 is None:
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
                if nm in NEVER:
                    skipped += 1; why["never"] = why.get("never", 0) + 1
                    continue
                if nm not in s30:
                    skipped += 1; why["not in OI-30"] = why.get("not in OI-30", 0) + 1
                    why.setdefault("_names", set()).add("%s:%s absent" % (cname[2:], nm))
                    continue
                end34, end30 = s34[nm][1], s30[nm][1]
                sz34 = None if end34 is None else end34 - vo
                sz30 = None if end30 is None else end30 - s30[nm][0]
                if sz34 != sz30:
                    skipped += 1; why["size differs"] = why.get("size differs", 0) + 1
                    why.setdefault("_names", set()).add("%s:%s %s->%s" % (cname[2:], nm, sz34, sz30))
                    continue
                t = cs30[cname]["start"] + s30[nm][0] + rel
                if t > cs30[cname]["end"]:
                    skipped += 1; why["out of csect"] = why.get("out of csect", 0) + 1
                    continue
                # only where the two releases' GENERIC cells agree: a variable whose default changed between OI-30
                # and OI-34 has a different design, and the flight's value for the OI-34 meaning is not OI-30's
                if gen30 is not None and t in gen30 and gen30[t] != int(a34[r["start"] + off]):
                    skipped += 1; why["default differs"] = why.get("default differs", 0) + 1
                    why.setdefault("_names", set()).add("%s:%s default %04x->%04x" % (cname[2:], nm, int(a34[r["start"] + off]), gen30[t]))
                    continue
                out[t] = int(b34[r["start"] + off])
                SRC[t] = r["start"] + off
                moved += 1
        return out, moved, skipped, why

    if a.splice_libs:
        sys.path.insert(0, a.tc_src)
        from pathlib import Path
        from ap101Utils import mmbstamp as mb
        res = set()
        for ph0 in ("01", "02", "03"):      # the memory every configuration shares (see image30); OPS 2/9/12.. overlays are other configurations
            q = Path(a.work) / "c80" / ("PHASE%s.lib" % ph0)
            if q.exists():
                res.update(x["name"] for x in mb._lib_sym(q)["sections"] if x.get("size"))
        for ph in [x for x in os.environ.get("OI30_ILOADS_PHASES", "03,04,05,06,07").split(",") if x]:
            p = Path(a.work) / "c80" / ("PHASE%s.lib" % ph)
            cs = {x["name"]: {"start": x["address"], "end": x["address"] + x["size"] - 1}
                  for x in mb._lib_sym(p)["sections"] if x.get("size")}
            gen30 = {}
            for x in mb.LibModule.read(p).extents:
                for i in range(x.hwLength):
                    gen30[x.address // 2 + i] = (x.data[2 * i] << 8) | x.data[2 * i + 1]
            same = os.environ.get("OI30_ILOADS_SAME_DEFAULT", "1") == "1"
            if ph in PHASE_CFG:
                cells, moved, skipped, why = carry(cs, res, PHASE_CFG[ph], gen30 if same else None)
            else:       # PHASE03 (resident memory): only the vehicle configuration below is written, never the flown abort cells
                cells, moved, skipped, why = {}, 0, 0, {}
            # CGNS_GPS_LOCKOUT 3 (tools/sites/sts134-gps-lockout.json: GPS TO NAV / INCORPORATE legal); not in the flown diff
            # THE VEHICLE'S GPS CONFIGURATION (OI-30 is single-string: FIOGPSPG overlays receivers 1 and 3 with a BCE bypass, OI-34.07 -- not
            # .06 -- enabled all three; the GPS STATUS page of a running OI-30 shows GPS1 and GPS3 "M", GPS2 PVA): PASS's own
            # CGNV_NUM_GPS_INSTALLED is the OPS-3 default 3, so with one receiver a midvalue select never has a quorum and GPS never reaches the
            # navigation.  1 here (OI30_NUM_GPS), and CGNS_GPS_TAC_CONFIG OFF (OI30_TAC_CONFIG=0) so that entry navigation takes TACAN too,
            # which a vehicle with fewer than three receivers runs (GYTTAC.hal:236).  (Assumptions for STS-117; the flown I-loads are not at hand.)
            veh = {"CGNS_GPS_LOCKOUT": 3, "CGNV_NUM_GPS_INSTALLED": int(os.environ.get("OI30_NUM_GPS", "1")),
                   "CGNS_GPS_TAC_CONFIG": int(os.environ.get("OI30_TAC_CONFIG", "0"))}
            for cn, x in cs.items():
                # NOT limited to non-resident csects: #PCGBGPS sits in PHASE03 and so counted as resident, its CGNV_NUM_GPS_INSTALLED stayed
                # at 3 on every OI-30 tape through b33, GKFHOR.hal:587 then rejects TACAN AUTO (SPEC 50 ITEM 19) with ILLEGAL ENTRY and
                # GPS never reaches navigation as the single-string vehicle intends (ledger #379, Fable second opinion 2026-12-12).
                if cn.startswith("#PC"):
                    c30 = comp(L30, c30c, cn[2:])
                    for vn, val in veh.items():
                        if c30 and vn in c30.vars:
                            cells[x["start"] + c30.vars[vn].offset] = val
            # THIS FLIGHT'S ENTRY WEIGHT (OI30_ENTRY_MASS_LB, pounds): CGGV_MASS_HFE, the 32-bit float of slugs in #PCGEIPB, carried as STS-134's
            # 7,343.73 (236,276 lb).  STS-117's Orbiter is about 213,600 lb at entry; PASS believed it 10% heavier than it was and (GGAAUT.hal:141
            # MASS > WT_GS1) chose the steep glideslope and a drag model for the wrong weight.
            if os.environ.get("OI30_ENTRY_MASS_LB"):
                slugs = float(os.environ["OI30_ENTRY_MASS_LB"]) / 32.174
                import math as _m
                e, f = (0, slugs)
                while f >= 1.0:
                    f /= 16.0; e += 1
                while 0 < f < 1.0 / 16.0:
                    f *= 16.0; e -= 1
                w32 = ((e + 64) << 24) | int(round(f * (1 << 24)))
                for cn, x in cs.items():
                    if cn == "#PCGEIPB":
                        c30 = comp(L30, c30c, "CGEIPB")
                        if c30 and "CGGV_MASS_HFE" in c30.vars:
                            o = x["start"] + c30.vars["CGGV_MASS_HFE"].offset
                            cells[o] = (w32 >> 16) & 0xFFFF
                            cells[o + 1] = w32 & 0xFFFF
                            print("  PHASE%s: CGGV_MASS_HFE = %.1f lb (%.2f slug)" % (ph, float(os.environ["OI30_ENTRY_MASS_LB"]), slugs))
            lib = mb.LibModule.read(p)
            have = set()
            for x in lib.extents:
                have.update(range(x.address // 2, x.address // 2 + x.hwLength))
            addrs = sorted(c for c in cells if c in have)
            n = i = 0
            while i < len(addrs):
                j = i
                while j + 1 < len(addrs) and addrs[j + 1] == addrs[j] + 1:
                    j += 1
                mb._splice(lib, addrs[i], [cells[c] for c in range(addrs[i], addrs[j] + 1)], "iload")
                n += j - i + 1
                i = j + 1
            nsite = 0
            if ph in ("04", "06") and a.sites and "#PCGN13R" in cs:
                import landing_sites as LS
                base = cs["#PCGN13R"]["start"]
                # THE TAL / ABORT AREAS (BEN, MRN, ZZA ... and the target-index tables behind them): #PCGN13R's I-load cells from STS-134's
                # flown abort loads, at OI-34 addresses, moved to OI-30's #PCGN13R (the layout is OI-34's).  Without them the area table
                # holds only KSC and Edwards: a TAL area is a blank runway, TAL guidance flies at nothing, and the post-MECO logic then
                # declares RTLS (ledger: TAL abort went to MM 602 on b25).  Written before the site files, so those still win.
                ab = os.path.join(HERE, "sites", "sts134-abort-iloads.json")
                cfg = {"04": "G16", "06": "G3"}[ph]
                RWB, RWN = LS.RW_BASE, 3165
                for c in json.load(open(ab))["cells"]:
                    ad = int(c["addr"], 16)
                    if c["config"] != cfg or not RWB <= ad < RWB + RWN:
                        continue
                    hw = [int(c["H"][i:i + 4], 16) for i in range(0, len(c["H"]), 4)]
                    mb._splice(lib, base + ad - RWB, hw, "abort-area")
                    nsite += len(hw)
                for nm in [x for x in a.sites.split(",") if x]:
                    site = json.load(open(os.path.join(HERE, "sites", nm + ".json")))
                    for c in LS.cells(site):
                        hw = [int(c["H"][i:i + 4], 16) for i in range(0, len(c["H"]), 4)]
                        mb._splice(lib, base + int(c["addr"], 16) - LS.RW_BASE, hw, "site")
                        nsite += len(hw)
            lib.write(p)
            names = sorted(why.pop("_names", ()))
            print("  PHASE%s.lib: %d site cells; %d I-load cells written (%d carried, %d skipped %s)" % (ph, nsite, n, moved, skipped, why))
            if names and os.environ.get("OI30_ILOADS_VERBOSE"):
                print("    skipped variables: " + "; ".join(names))
        return
    sys.exit("only --splice-libs is supported (patching a finished volume matched too few runs)")


if __name__ == "__main__":
    main()
