#!/usr/bin/env python3
"""MAINTAINER'S tool: zip the historical station models (one zip per model key) for the 3d-models folder on www.ibiblio.org/apollo.

The models are made elsewhere (the model workspace's portview/vehicles/history/: mir/states.json, iss/states.json, each model
directory with model.json, model.npz, textures and, for stations, coordinates.json and event.json).  This tool only packs them:

  python3 portview/pack_history_models.py --source DIR_history [--out DIR] [--keys mir1997,iss2007a,...] [--dry-run]

--source   the history/ directory of the model workspace (holds states.json, iss/, cache/, hst/).
--keys     the model keys to pack (default: every key the three missions STS-81, STS-117 and STS-134 use).
Writes OUT/KEY.zip for each key (members KEY/model.json ...), and OUT/history-models.json: for each key its family, zip name, size and
SHA-256; the events each key serves (family -> mission -> event -> key) for every Mir and ISS visit the source's states list.
The manifest is also copied to portview/history-models.json, which is the one file the wizard and portview read.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
MANIFEST = os.path.join(HERE, "history-models.json")
DEFAULT_KEYS = ["mir1997", "iss2007a", "iss2007b", "iss134a", "iss134b"]     # STS-81, STS-117, STS-134


def family_of(key):
    for f in ("mir", "iss", "hst"):
        if key.startswith(f):
            return f
    sys.exit("pack_history_models: cannot tell the family of %r" % key)


def model_dir(source, key):
    f = family_of(key)
    d = os.path.join(source, "cache", "models", key) if f == "mir" else os.path.join(source, f, "cache", "models", key)
    if not os.path.isfile(os.path.join(d, "model.json")):
        sys.exit("pack_history_models: no model %s in %s" % (key, d))
    return d


def events(source):
    """{"mir": {"STS-81": {"docking": key, ...}}, "iss": {"117": {"docking": key, ...}}}"""
    out = {"mir": {}, "iss": {}}
    mir = json.load(open(os.path.join(source, "states.json")))
    for mission, ev in mir.items():
        out["mir"][mission] = {e: r["model"] for e, r in ev.items() if isinstance(r, dict) and "model" in r}
    for r in json.load(open(os.path.join(source, "iss", "states.json"))):
        out["iss"].setdefault(str(r["flight"]), {})[r["event"]] = r["model"]
    return out


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 23), b""):
            h.update(b)
    return h.hexdigest()


def pack(source, key, out):
    d = model_dir(source, key)
    zp = os.path.join(out, key + ".zip")
    names = sorted(n for n in os.listdir(d) if os.path.isfile(os.path.join(d, n)))
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for n in names:
            z.write(os.path.join(d, n), "%s/%s" % (key, n))
    return {"family": family_of(key), "zip": key + ".zip", "bytes": os.path.getsize(zp), "sha256": sha256(zp), "files": names}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True)
    ap.add_argument("--out", default=os.path.expanduser("~/work/history-models"))
    ap.add_argument("--keys", default=",".join(DEFAULT_KEYS))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    source = os.path.abspath(os.path.expanduser(a.source))
    keys = [k for k in a.keys.split(",") if k]
    ev = events(source)
    served = {k for fam in ev.values() for m in fam.values() for k in m.values()}
    for k in keys:
        if k not in served:
            print("pack_history_models: note: %s serves no Mir or ISS event in %s" % (k, source), file=sys.stderr)
    if a.dry_run:
        for k in keys:
            d = model_dir(source, k)
            print("%-10s %7.1f MB  %s" % (k, sum(os.path.getsize(os.path.join(d, n)) for n in os.listdir(d)) / 1e6, d))
        return
    os.makedirs(a.out, exist_ok=True)
    models = {}
    for k in keys:
        models[k] = pack(source, k, a.out)
        print("%-10s %7.1f MB  %s" % (k, models[k]["bytes"] / 1e6, models[k]["sha256"][:16]))
    man = {"schema": 1, "note": "zips made by portview/pack_history_models.py; selection by family, mission, event",
           "models": models, "events": ev}
    with open(os.path.join(a.out, "history-models.json"), "w") as f:
        json.dump(man, f, indent=1, sort_keys=True)
    shutil.copy(os.path.join(a.out, "history-models.json"), MANIFEST)
    print("wrote %d zips and history-models.json in %s" % (len(keys), a.out))


if __name__ == "__main__":
    main()
