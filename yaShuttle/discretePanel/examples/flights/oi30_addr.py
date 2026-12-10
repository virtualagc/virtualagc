"""PASS variable addresses for an OI-30 tape, carried over by NAME from the OI-34 memory map.

fly_rndz134.py's PassMemory (and the other drivers that read PASS's memory) hold OI-34's addresses, taken from the
DASS dump of STS-134's GNC2 load.  On an OI-30 volume the compools sit elsewhere (a different link, and 30 of the 111
compools it shares with OI-34 are laid out differently), so a read lands in the wrong cell and the drivers decide a
keyed item "was not taken".

    translate(table, cfg="G2")   with FLY_OI30_BUILD=<tapebuild c80 dir> (e.g. ~/work/oi30/b6/w/c80) set:
                                 every address that lies in an OI-34 '#PC' compool csect becomes
                                 (OI-30 csect base) + (the variable's OI-30 offset) + (the offset inside the variable).
Unset, the table is returned unchanged (OI-34 behaviour).
"""
import json
import os
import sys

HOME = os.path.expanduser("~")
CFG_PHASE = {"G16": "04", "G2": "05", "G3": "06", "G8": "07", "G9": "08", "SSW": "02"}
_lib = {}


def _sizes(vars_):
    o = sorted(set(v.offset for v in vars_.values()))
    nxt = {a: b for a, b in zip(o, o[1:])}
    return {n: (v.offset, nxt.get(v.offset)) for n, v in vars_.items()}


def _compool(which, name):
    key = (which, name)
    if key not in _lib:
        tools = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
                             "yaGPC2", "tools")
        sys.path.insert(0, tools)
        import pasvar
        sd = {"34": os.environ.get("FLY_OI34_SDFLIB", os.path.join(HOME, "pass-build", "OI340700", "SDFLIB")),
              "30": os.environ.get("FLY_OI30_SDFLIB", os.path.join(HOME, "work", "oi30", "OI301700", "SDFLIB"))}[which]
        if ("lib", which) not in _lib:
            _lib[("lib", which)] = pasvar.SDFLib(sd)
        try:
            c = _lib[("lib", which)].compool(name)
            _lib[key] = (c, _sizes(c.vars))
        except Exception:
            _lib[key] = None
    return _lib[key]


def translate(table, cfg="G2"):
    build = os.environ.get("FLY_OI30_BUILD")
    if not build:
        return table
    ph = CFG_PHASE[cfg]
    t34 = json.load(open(os.path.join(HOME, "workspace", "PFS", "mafgen", "csects-%s.json" % cfg)))
    sec30 = {s["name"]: s for s in json.load(open(os.path.join(build, "PHASE%s" % ph, "PHASE%s.sym.json" % ph)))["sections"]}
    spans = sorted((v["start"], v["end"], k) for k, v in t34.items())
    cache = {}

    def one(a):
        if a in cache:
            return cache[a]
        new = a
        for s, e, k in spans:
            if s <= a <= e:
                off = a - s
                if k in sec30 and k.startswith("#PC"):
                    c34, c30 = _compool("34", k[2:]), _compool("30", k[2:])
                    if c34 and c30:
                        by = sorted((v[0], n) for n, v in c34[1].items())
                        cand = [x for x in by if x[0] <= off]
                        if cand and cand[-1][1] in c30[1]:
                            vo, nm = cand[-1]
                            new = sec30[k]["address"] + c30[1][nm][0] + (off - vo)
                        else:
                            print("oi30_addr: %s+%d has no OI-30 variable; kept 0x%X" % (k, off, a), file=sys.stderr)
                    elif k in sec30:
                        new = sec30[k]["address"] + off
                elif k in sec30:
                    new = sec30[k]["address"] + off
                break
        cache[a] = new
        return new

    def walk(v):
        if isinstance(v, int):
            return one(v)
        if isinstance(v, (tuple, list)):
            return type(v)(walk(x) for x in v)
        return v
    return {k: walk(v) for k, v in table.items()}
