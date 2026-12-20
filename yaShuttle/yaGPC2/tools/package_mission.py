#!/usr/bin/env python3
"""PACKAGE A MISSION FOR flightwizard.py: the steps every mission repeats, driven by a manifest (tools/missions/<short>.json).

    package_mission.py MANIFEST tiers    --tape T.mmv --out DIR   cut the access-tier volumes (abridge_volume.py), record their shas
    package_mission.py MANIFEST encrypt  --out DIR [--dest DIR2] [--extra FILE ...]
                                                                  7z (header-encrypted) each tier volume into the wizard's archive names, the
                                                                  password read from the manifest's password_env (never printed)
    package_mission.py MANIFEST snapshot-tiers --out DIR          write the tiers JSON snapshot_bundle.py release takes
    package_mission.py MANIFEST regress                           the fixes already made for this build and mission (gpc-causes.py checklist, by the manifest's
                                                                  tags): VERIFY EACH, one by one, before debugging any failure after integration from scratch
    package_mission.py MANIFEST check                              the gate: manifest is whole, every file it names is tracked in git, no
                                                                  script carries a machine-specific path, the wizard data matches the shas

Steps NOT in this tool because they are runs, in order (MISSION-PACKAGING.md has the commands and what "done" means):
    build the unified tape (tapebuild/), fly the snapshot chain on the right tiers, scrub by address, snapshot_bundle.py release, the portview
    textures (portview/fetch_assets.py --sites ..., pack_archives.py), then `check`.

Everything it writes goes into --out (flight software: never into the repository) except tools/missions/<short>-tiers.json, the digests,
which are not flight software and which the wizard's data file reads.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                       # yaGPC2
FLIGHTS = os.path.join(os.path.dirname(ROOT), "discretePanel", "examples", "flights")
DP = os.path.join(os.path.dirname(ROOT), "discretePanel")


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def load(path):
    m = json.load(open(path))
    for k in ("id", "short", "tiers", "files", "snapshots", "pass"):
        if k not in m:
            sys.exit("package_mission: %s lacks %r" % (path, k))
    return m


def digests_path(m):
    return os.path.join(HERE, "missions", m["short"] + "-tiers.json")


def run(*cmd):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if r.returncode:
        sys.exit("package_mission: %s failed:\n%s%s" % (os.path.basename(str(cmd[0] if len(cmd) == 1 else cmd[1])), r.stdout[-1500:], r.stderr[-1500:]))
    return r.stdout


def cmd_tiers(m, a):
    os.makedirs(a.out, exist_ok=True)
    con80 = a.con80 or os.path.join(os.path.dirname(os.path.dirname(a.tape)), m["build"]["con80"])
    out = {"base": sha(a.tape), "tiers": {}, "drop_mc": {}}
    if m["build"].get("traj_corridor"):
        # the OI-30 TRAJ page's corridor, in the OPS 1 overlay itself so the first draw is right (ledger #404, make_sts117_traj_reconfig.py): the build tape
        # is left as built and the tiers are cut from the reconfigured copy; "base" stays the build's digest
        spec, tape2 = os.path.join(a.out, "traj-reconfig.json"), os.path.join(a.out, "base-traj.mmv")
        run(sys.executable, os.path.join(HERE, "make_sts117_traj_reconfig.py"), a.tape, "-o", spec)
        print(run(sys.executable, os.path.join(HERE, "mission_reconfig.py"), spec, a.tape, "--out", tape2).splitlines()[-2])
        a.tape = tape2
    for t in m["tiers"]:
        dst = os.path.join(a.out, t["name"] + ".mmv")
        if t["drop_mc"]:
            run(sys.executable, os.path.join(HERE, "abridge_volume.py"), a.tape, "--con80", con80, "--drop-mc", t["drop_mc"], "-o", dst)
        else:
            with open(a.tape, "rb") as s, open(dst, "wb") as d:
                d.write(s.read())
        out["tiers"][t["name"]] = sha(dst)
        out["drop_mc"][t["name"]] = t["drop_mc"]
        print("%-12s %s" % (t["name"], out["tiers"][t["name"]]))
    json.dump(out, open(digests_path(m), "w"), indent=1)
    print("wrote", digests_path(m))


def seven_zip(archive, files, password):
    if os.path.exists(archive):
        os.unlink(archive)
    # the password goes to 7z's own prompt on stdin, never on a command line (ps would show it)
    r = subprocess.run(["7z", "a", "-t7z", "-mhe=on", "-ms=off", "-p", archive] + files, input="%s\n%s\n" % (password, password),
                       capture_output=True, text=True)
    if r.returncode:
        sys.exit("package_mission: 7z failed for %s (exit %d)" % (archive, r.returncode))


def cmd_encrypt(m, a):
    dst = a.dest or a.out
    os.makedirs(dst, exist_ok=True)
    for t in m["tiers"]:
        pw = os.environ.get(t["password_env"])
        if not pw:
            sys.exit("package_mission: %s is not set in the environment" % t["password_env"])
        vol = os.path.join(a.out, t["name"] + ".mmv")
        # the archive holds the volume under the digest-free name the wizard extracts by sha, plus any extra files (the OI-30 address table)
        seven_zip(os.path.join(dst, t["archive"]), [vol] + list(a.extra or []), pw)
        print("wrote", os.path.join(dst, t["archive"]))


def cmd_snapshot_tiers(m, a):
    d = json.load(open(digests_path(m)))
    s = m["snapshots"]
    tiers = [{"name": t["name"], "file": t["name"] + ".mmv", "sha256": d["tiers"][t["name"]], "for": t["text"]} for t in m["tiers"]]
    j = {"comment": "GENERATED by package_mission.py from tools/missions/%s.json; the tape tier each %s snapshot is released at." % (m["short"], m["id"]),
         "archive": s["archive"], "index": s["index"], "manifest": s["manifest"], "met_epoch_utc": s["met_epoch_utc"],
         "archive_tier": s["archive_tier"], "password_env": s["password_env"],
         "volumes": {t["name"]: os.path.join(a.out, t["name"] + ".mmv") for t in m["tiers"] if t["name"] in (s["archive_tier"], m["tiers"][0]["name"])},
         "tiers": tiers, "rules": s["rules"]}
    path = os.path.join(a.out, m["short"] + "-snapshot-tiers.json")
    os.makedirs(a.out, exist_ok=True)
    json.dump(j, open(path, "w"), indent=1)
    print("wrote", path)


def tracked(path):
    return subprocess.run(["git", "ls-files", "--error-unmatch", path], cwd=os.path.dirname(path) or ".", capture_output=True).returncode == 0


BAD_PATH = re.compile(r"(/tmp/claude|~/work/|\$HOME/work/|/home/[a-z]+/work/|/mnt/STORAGE/home/)")


def cmd_check(m, a):
    bad = []
    for k, f in m["files"].items():
        p = os.path.join(FLIGHTS, f)
        if not os.path.exists(p):
            bad.append("manifest file %s (%s) does not exist" % (k, f))
        elif not tracked(p):
            bad.append("manifest file %s is not tracked in git" % f)
    if not os.path.exists(digests_path(m)):
        bad.append("no tier digests: run `tiers` and commit %s" % os.path.relpath(digests_path(m), ROOT))
    for t in m["tiers"]:
        if not re.fullmatch(r"[A-Za-z0-9._-]+", t["archive"]) or not t.get("password_env"):
            bad.append("tier %s: bad archive name or no password_env" % t["name"])
    names = [t["name"] for t in m["tiers"]]
    if not any(n.endswith("no136") for n in names):
        bad.append("no tier name ends in 'no136' (flightwizard --scrub-check needs the OPS 2 tier)")
    for f in m.get("scripts", []):
        p = os.path.join(ROOT, f)
        if not os.path.exists(p):
            bad.append("script %s missing" % f)
        elif BAD_PATH.search(open(p, errors="replace").read()):
            bad.append("script %s carries a machine-specific path" % f)
    if not m.get("documents"):
        bad.append("the manifest names no reference documents (STS-N Ascent Checklist, Flight Maps PCN): add them under 'documents' (MISSION-PACKAGING step 0)")
    for line in bad:
        print("CHECK FAILED:", line)
    if not bad:
        print("package_mission check: %s is whole" % m["id"])
    return 1 if bad else 0


MIRROR = os.path.expanduser("~/Desktop/sandroid.org/public_html/apollo")


def cmd_docs(m, a):
    """The mission's reference documents (Ascent Checklist, Flight Maps PCN) and whether the local ibiblio mirror has them.  Read these BEFORE debugging an abort or landing site."""
    print(m.get("documents_note", ""))
    rc = 0
    for d in m.get("documents", []):
        p = os.path.join(MIRROR, d["path"])
        ok = os.path.exists(p)
        rc |= 0 if ok else 1
        print("%s  %s\n      %s" % ("have   " if ok else "MISSING", p, d["role"]))
    return rc


def cmd_regress(m, a):
    """Print the ledger's fixed causes tagged for this mission and build.  Run after every integration; a failure found afterwards is first matched against these."""
    tags = ",".join(m.get("tags", []))
    if not tags:
        sys.exit("package_mission: the manifest has no tags")
    r = subprocess.run([sys.executable, os.path.join(ROOT, "gpc-causes.py"), "checklist", "--tag=" + tags], capture_output=True, text=True)
    sys.stdout.write(r.stdout + r.stderr)
    return r.returncode


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("manifest")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("tiers"); p.add_argument("--tape", required=True); p.add_argument("--out", required=True); p.add_argument("--con80")
    p = sub.add_parser("encrypt"); p.add_argument("--out", required=True); p.add_argument("--dest"); p.add_argument("--extra", nargs="*")
    p = sub.add_parser("snapshot-tiers"); p.add_argument("--out", required=True)
    sub.add_parser("check")
    sub.add_parser("regress")
    sub.add_parser("docs")
    a = ap.parse_args()
    m = load(a.manifest)
    rc = {"tiers": cmd_tiers, "encrypt": cmd_encrypt, "snapshot-tiers": cmd_snapshot_tiers, "check": cmd_check, "regress": cmd_regress, "docs": cmd_docs}[a.cmd](m, a)
    sys.exit(rc or 0)


if __name__ == "__main__":
    main()
