#!/usr/bin/env python3
"""The historical station models (Mir, ISS) a flight's docking and undocking are drawn with: which one, whether it is here, how to get it.

  python3 portview/history_models.py --need mir:STS-81 iss:117 [--source FOLDER_OR_ADDRESS] [--install] [--list]

A model is one zip (KEY.zip) in the 3d-models folder next to the other downloads, e.g. ibiblio.org/apollo/Downloads/3d-models.
portview/history-models.json (in the repository) lists each zip with its size and SHA-256 and says which model each visit's
docking and undocking use.  Installed models live in portview/cache/history/KEY/ (never in portview/cache/models/, whose
models stay the default).  Nothing is substituted for a model that is missing: --need says what to download and exits 1.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import urllib.error
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
MANIFEST = os.path.join(HERE, "history-models.json")
INSTALL = os.path.join(HERE, "cache", "history")
FAMILY_NORAD = {"mir": 16609, "iss": 25544}


def load():
    with open(MANIFEST) as f:
        return json.load(f)


def model_for(man, family, mission, event):
    """The model key of one visit's event, or None when the visit or event is unknown (never a neighbour's)."""
    m = str(mission).upper().replace("STS-", "").replace("STS", "")
    ev = man["events"].get(family, {})
    row = ev.get("STS-" + m) if family == "mir" else ev.get(m)
    return (row or {}).get(event)


def path_of(key):
    return os.path.join(INSTALL, key)


def installed(key):
    return os.path.isfile(os.path.join(path_of(key), "model.json")) and os.path.isfile(os.path.join(path_of(key), "model.npz"))


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 23), b""):
            h.update(b)
    return h.hexdigest()


def fetch(source, name, dest, size, sha):
    """Copy or download source/name to dest and check it; returns None or the reason it failed."""
    try:
        if "://" in source or not os.path.isdir(os.path.expanduser(source)):
            base = source if "://" in source else "https://" + source
            with urllib.request.urlopen(base.rstrip("/") + "/" + name, timeout=60) as r, open(dest, "wb") as f:
                shutil.copyfileobj(r, f)
        else:
            shutil.copy(os.path.join(os.path.expanduser(source), name), dest)
    except (urllib.error.URLError, OSError) as e:
        return "cannot get %s from %s: %s" % (name, source, e)
    if os.path.getsize(dest) != size or sha256(dest) != sha:
        os.remove(dest)
        return "%s from %s does not match the size and SHA-256 in history-models.json" % (name, source)
    return None


def install(man, key, source):
    z = man["models"][key]
    os.makedirs(INSTALL, exist_ok=True)
    tmp = os.path.join(INSTALL, key + ".zip.part")
    why = fetch(source, z["zip"], tmp, z["bytes"], z["sha256"])
    if why:
        return why
    stage = os.path.join(INSTALL, key + ".new")
    shutil.rmtree(stage, ignore_errors=True)
    with zipfile.ZipFile(tmp) as zf:
        for n in zf.namelist():
            if not n.startswith(key + "/") or ".." in n:
                os.remove(tmp)
                return "%s holds an unexpected member %r" % (z["zip"], n)
        zf.extractall(stage)
    os.remove(tmp)
    shutil.rmtree(path_of(key), ignore_errors=True)
    os.rename(os.path.join(stage, key), path_of(key))
    shutil.rmtree(stage, ignore_errors=True)
    return None


def need(man, wants):
    """[(family, mission, event, key)] for each docking and undocking of the wanted visits ('mir:STS-81', 'iss:117')."""
    out = []
    for w in wants:
        fam, _, mission = w.partition(":")
        for ev in ("docking", "undocking"):
            key = model_for(man, fam, mission, ev)
            if key is None:
                sys.exit("history_models: no %s %s event %s in history-models.json" % (fam, mission, ev))
            out.append((fam, mission, ev, key))
    return out


def report(man, keys):
    """Print what is missing, with its size and where it is wanted; returns the missing keys."""
    miss = [k for k in sorted(set(keys)) if not installed(k)]
    for k in miss:
        z = man["models"].get(k)
        print("  missing %-9s %s" % (k, "%.1f MB, %s" % (z["bytes"] / 1e6, z["zip"]) if z else "not in history-models.json"))
    return miss


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--need", nargs="*", default=[], metavar="FAMILY:MISSION")
    ap.add_argument("--source", help="a folder holding KEY.zip, or the address of the 3d-models folder")
    ap.add_argument("--install", action="store_true", help="install what is missing from --source")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args(argv)
    man = load()
    if a.list:
        for k, z in sorted(man["models"].items()):
            print("%-9s %-4s %7.1f MB  %s" % (k, z["family"], z["bytes"] / 1e6, "installed" if installed(k) else "-"))
    keys = [r[3] for r in need(man, a.need)]
    miss = report(man, keys)
    if miss and a.install:
        if not a.source:
            sys.exit("history_models: --install wants --source")
        for k in miss:
            if k not in man["models"]:
                sys.exit("history_models: %s is not packed in history-models.json" % k)
            why = install(man, k, a.source)
            print("  %s %s" % (k, why or "installed"))
            if why:
                sys.exit(1)
        miss = report(man, keys)
    return 1 if miss else 0


if __name__ == "__main__":
    sys.exit(main())
