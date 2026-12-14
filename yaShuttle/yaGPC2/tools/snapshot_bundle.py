#!/usr/bin/env python3
"""THE SNAPSHOT SET AS ONE ENCRYPTED ARCHIVE: index it, pack it, verify a download, take one snapshot out.

    snapshot_bundle.py index  ROOT... [-o snapshot-index.json]
    snapshot_bundle.py release ROOT [-o OUTDIR] [--tiers snapshot-tiers.json] [--dry-run]   (the OWNER runs this)
    snapshot_bundle.py pack   ARCHIVE.7z ROOT... [--index snapshot-index.json]       (older; use `release`)
    snapshot_bundle.py verify ARCHIVE.7z [MANIFEST.json]
    snapshot_bundle.py list   [snapshot-index.json]
    snapshot_bundle.py extract ARCHIVE.7z NAME... [--to DIR] [--index snapshot-index.json]

A snapshot is a directory holding vehicle.json and gpc1.json -- it holds the flight computer's memory image, so it is
flight software and is shipped only inside the encrypted archive (7z, AES-256, headers encrypted, as the OI340700-OPS*.7z
tapes are).  The archive is published beside two PLAIN files, which hold nothing of the memory images:

  snapshot-index.json    one row per snapshot: name, set (the run directory it came from), GMT, MET, the tape digests it
                         runs with, size, and the NEXT snapshot of its set (what the run did next).  `list` prints it.
  snapshot-bundle.json   the manifest: the archive's size and sha256 and how many snapshots it holds.  `verify` checks a
                         downloaded archive against it WITHOUT the password, so a truncated download is told from a
                         wrong password.

Names are "SET/NAME" (e.g. ST4-rndz-dock-T1no136/sts134r-dock), unique across the archive.  `extract` unpacks the named
snapshots to DIR/SET/NAME, ready for simulatePASS --snapshot-resume.

The password is read from the terminal (hidden), never from the command line, and is piped to 7z's own prompt; for the
unattended `extract` it may come from $YAGPC_TAPE_PASSWORD, as for the tapes.  `pack` accepts $YAGPC_BUNDLE_PASSWORD
only so that the tool can be tested with a dummy.
"""
import argparse
import datetime
import fnmatch
import getpass
import re
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

MANIFEST = "snapshot-bundle.json"
INDEX = "snapshot-index.json"
J2011 = datetime.datetime(2011, 1, 1, tzinfo=datetime.timezone.utc)


def sevenz():
    exe = shutil.which("7z") or shutil.which("7za") or shutil.which("7zz")
    if not exe:
        sys.exit("snapshot_bundle: no 7z on the PATH")
    return exe


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def gmt_text(unix):
    t = datetime.datetime.fromtimestamp(unix, datetime.timezone.utc)
    d = (t - datetime.datetime(t.year, 1, 1, tzinfo=datetime.timezone.utc)).total_seconds()      # the day of the year of its own year
    day = int(d // 86400) + 1
    s = d - (day - 1) * 86400
    return "%03d/%02d:%02d:%06.3f" % (day, s // 3600, (s % 3600) // 60, s % 60)


def met_text(sec):
    sign = "-" if sec < 0 else ""
    sec = abs(sec)
    return "%s%03d/%02d:%02d:%04.1f" % (sign, sec // 86400, (sec % 86400) // 3600, (sec % 3600) // 60, sec % 60)


def snapshots_under(root):
    """Snapshot directories in or under ROOT, in path order."""
    root = os.path.abspath(root)
    found = []
    for dp, dn, fn in os.walk(root):
        if "vehicle.json" in fn and "gpc1.json" in fn:
            found.append(dp)
            dn[:] = []
    return sorted(found)


def tree_size(path):
    return sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(path) for f in fs)


def describe(snap, setname):
    v = json.load(open(os.path.join(snap, "vehicle.json")))
    try:
        c = json.load(open(os.path.join(snap, "capture.json")))
    except (OSError, ValueError):
        c = {}
    row = {"name": "%s/%s" % (setname, os.path.basename(snap)), "set": setname, "taken": v.get("taken"),
           "tape": os.path.basename(v.get("tape") or ""), "tapeSha256": v.get("tapeSha256"),
           "tapeSha256Also": v.get("tapeSha256Also") or [], "bytes": tree_size(snap)}
    g = c.get("gmtUnix")
    if g is not None:
        row["gmt"] = gmt_text(g)
        row["gmtUnix"] = g
        if v.get("metEpoch") is not None:
            row["met"] = met_text(g - v["metEpoch"])
    return row


def build_index(roots):
    """(rows, {name: directory}); `set` is the name of the directory the snapshot sits in."""
    rows, where = [], {}
    for root in roots:
        root = os.path.abspath(root)
        for snap in snapshots_under(root):
            setname = os.path.basename(os.path.dirname(snap))
            row = describe(snap, setname)
            if row["name"] in where:
                sys.exit("snapshot_bundle: %s appears twice (%s and %s)" % (row["name"], where[row["name"]], snap))
            rows.append(row)
            where[row["name"]] = snap
    sets = {}
    for r in rows:
        sets.setdefault(r["set"], []).append(r)
    for rs in sets.values():
        rs.sort(key=lambda r: (r.get("gmtUnix") is None, r.get("gmtUnix") or 0, r["name"]))
        for a, b in zip(rs, rs[1:]):
            a["next"] = b["name"]
    rows.sort(key=lambda r: (r["set"], r.get("gmtUnix") is None, r.get("gmtUnix") or 0, r["name"]))
    return rows, where


def dev_password(archive):
    """The password for ARCHIVE from the developer's environment, or None.  Not for users, and not documented to them:
    PASSWORDx holds the password of OI340700-OPSx.7z / OI301700-OPSx.7z (x = 0..3), and the snapshot archives' is PASSWORD2, so that
    a development session can use the encrypted volumes without the passwords ever being typed, printed, logged or
    written down.  Callers try this BEFORE prompting and fall back to the prompt if it does not open the archive.
    Never print, log or pass on a command line what this returns."""
    m = re.match(r"(?:OI340700(?:-STS81)?|OI301700)-OPS([0-3])\.7z$", os.path.basename(archive), re.I)
    if m:
        name = "PASSWORD" + m.group(1)
    elif os.path.basename(archive).lower().startswith(("sts134-snapshots", "sts81-oi34-snapshots", "sts117-oi30-snapshots")):
        name = "PASSWORD2"
    else:
        return None
    return os.environ.get(name) or None


def read_password(confirm, archive=None):
    pw = os.environ.get("YAGPC_BUNDLE_PASSWORD" if confirm else "YAGPC_TAPE_PASSWORD") \
        or (None if confirm or not archive else dev_password(archive))
    if pw:
        return pw
    pw = getpass.getpass("archive password: ")
    if confirm and not pw.strip():
        sys.exit("snapshot_bundle: an empty password; no archive is made")
    if confirm and getpass.getpass("again: ") != pw:
        sys.exit("snapshot_bundle: the two entries differ")
    return pw


def cmd_index(a):
    rows, _ = build_index(a.roots)
    json.dump({"snapshots": rows}, open(a.o, "w"), indent=1)
    print("%d snapshot(s) in %d set(s) -> %s" % (len(rows), len({r["set"] for r in rows}), a.o))


def cmd_pack(a):
    sys.exit("snapshot_bundle: pack is gone, because it did not check the memory it archived: use release")
    rows, where = build_index(a.roots)
    if not rows:
        sys.exit("snapshot_bundle: no snapshots under %s" % " ".join(a.roots))
    pw = read_password(True)
    out = os.path.abspath(a.archive)
    if os.path.exists(out):
        sys.exit("snapshot_bundle: %s exists; it is not overwritten" % out)
    with tempfile.TemporaryDirectory() as stage:
        for name, src in where.items():
            dst = os.path.join(stage, name)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copytree(src, dst)
        json.dump({"snapshots": rows}, open(os.path.join(stage, INDEX), "w"), indent=1)
        # `-p` with no value makes 7z prompt on its stdin, so the password is never on a command line.
        r = subprocess.run([sevenz(), "a", "-t7z", "-mx=9", "-mhe=on", "-p", "-bso0", "-bsp0", out, "."], cwd=stage,
                           input=(pw + "\n" + pw + "\n").encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode != 0:
            sys.exit("snapshot_bundle: 7z failed:\n" + r.stderr.decode(errors="replace")[-600:])
    index_out = a.index or os.path.join(os.path.dirname(out), INDEX)
    json.dump({"snapshots": rows}, open(index_out, "w"), indent=1)
    man = {"archive": os.path.basename(out), "bytes": os.path.getsize(out), "sha256": sha256_file(out),
           "snapshots": len(rows), "sets": sorted({r["set"] for r in rows})}
    mp = os.path.join(os.path.dirname(out), MANIFEST)
    json.dump(man, open(mp, "w"), indent=1)
    print("%s: %d snapshot(s), %d bytes, sha256 %s" % (out, len(rows), man["bytes"], man["sha256"]))
    print("also written (publish beside the archive; they hold no memory): %s, %s" % (index_out, mp))


ARCHIVE = "STS134-snapshots.7z"            # the name the wizard looks for, and the one the manifest records


def load_tiers(path):
    cfg = json.load(open(path))
    names = [t["name"] for t in cfg["tiers"]]
    if len(set(names)) != len(names):
        sys.exit("snapshot_bundle: tier names repeat in %s" % path)
    return cfg


def tier_of(cfg, name):
    """The tier a snapshot `name` ('SET/NAME') is released at: the first matching rule."""
    for pat, tier in cfg["rules"]:
        if fnmatch.fnmatchcase(name, pat):
            return tier
    sys.exit("snapshot_bundle: no tier rule matches %s" % name)


def tier_fields(cfg, tier):
    """(tape file name, digest, digests of the more inclusive tiers) for tier `tier`."""
    tiers = cfg["tiers"]
    names = [t["name"] for t in tiers]
    if tier not in names:
        sys.exit("snapshot_bundle: the tier %s is not defined" % tier)
    i = names.index(tier)
    return tiers[i]["file"], tiers[i]["sha256"], [t["sha256"] for t in tiers[:i]]


def gate(cfg, stage):
    """NO ARCHIVE OF UNSCRUBBED MEMORY.  Every staged snapshot is searched for the blocks the archive's tier volume leaves out; anything
    missing (the settings, a volume, the right volume) or found stops the release.  There is no switch to skip this."""
    import scrub_check as SC
    try:
        tier, vols = cfg["archive_tier"], cfg["volumes"]
        full = cfg["tiers"][0]
        low = next(t for t in cfg["tiers"] if t["name"] == tier)
        paths = {t["name"]: os.path.expanduser(vols[t["name"]]) for t in (full, low)}
    except (KeyError, StopIteration):
        sys.exit("snapshot_bundle: the tier settings lack archive_tier or volumes: the snapshots cannot be checked, nothing is released")
    for t in (full, low):
        p = paths[t["name"]]
        if not os.path.isfile(p) or sha256_file(p) != t["sha256"]:
            sys.exit("snapshot_bundle: %s is missing or is not the volume %s: the snapshots cannot be checked, nothing is released" % (p, t["name"]))
    control, rows = SC.scan(stage, paths[full["name"]], paths[low["name"]])
    if control <= SC.T.ALLOWED:
        sys.exit("snapshot_bundle: the search missed a planted piece of left-out code: nothing is released")
    dirty = [r for r in rows if r[1] > SC.T.ALLOWED]
    if dirty or not rows:
        sys.exit("snapshot_bundle: %d of %d snapshots hold code the %s volume leaves out; nothing is released:\n%s"
                 % (len(dirty), len(rows), tier, "\n".join("  %-52s %6d windows" % r for r in dirty[:20])))
    print("scrub check: %d snapshot(s) clean against %s" % (len(rows), tier))


def tier_password(cfg):
    """The password of the archive's tier, from the environment variable the settings name; never typed, never blank."""
    name = cfg.get("password_env")
    pw = os.environ.get(name or "") if name else None
    if not pw or not pw.strip():
        sys.exit("snapshot_bundle: the environment variable %s is not set (or empty): no archive is made" % (name or "named by password_env"))
    return pw


def cmd_release(a):
    """THE WHOLE RELEASE IN ONE COMMAND: OUTDIR gets STS134-snapshots.7z, snapshot-index.json and snapshot-bundle.json,
    with exactly those names, the manifest naming that archive, and every snapshot's tape recorded at the tier that
    snapshot's scenarios need (snapshot-tiers.json): in the index AND in each snapshot's own vehicle.json inside the
    archive (the wizard reads vehicle.json of an unpacked snapshot).  ROOT itself is not changed."""
    cfg = load_tiers(a.tiers)
    archive, index_name, manifest_name = cfg.get("archive", ARCHIVE), cfg.get("index", INDEX), cfg.get("manifest", MANIFEST)
    rows0, where = build_index([a.root])
    if not rows0:
        sys.exit("snapshot_bundle: no snapshots under %s" % a.root)
    outdir = os.path.abspath(a.o)
    targets = [os.path.join(outdir, n) for n in (archive, index_name, manifest_name)]
    folder = os.path.join(outdir, os.path.splitext(archive)[0])         # --no-archive: the unpacked form, for the owner to archive
    if not a.dry_run:
        os.makedirs(outdir, exist_ok=True)
        for t in ([folder, targets[1]] if a.no_archive else targets):
            if os.path.exists(t):
                sys.exit("snapshot_bundle: %s exists; it is not overwritten (move it or choose another -o)" % t)
    counts = {}
    for r in rows0:
        counts.setdefault(tier_of(cfg, r["name"]), []).append(r["name"])
    for tier in [t["name"] for t in cfg["tiers"]]:
        if tier in counts:
            print("  %-9s %3d snapshot(s)  e.g. %s" % (tier, len(counts[tier]), counts[tier][0]))
    if a.dry_run:
        return
    pw = None if a.no_archive else tier_password(cfg)
    with tempfile.TemporaryDirectory() as stage:
        for name, src in where.items():
            dst = os.path.join(stage, name)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copytree(src, dst)
            vp = os.path.join(dst, "vehicle.json")
            v = json.load(open(vp))
            fname, sha, also = tier_fields(cfg, tier_of(cfg, name))
            v["tape"], v["tapeSha256"], v["tapeSha256Also"] = fname, sha, also
            if v.get("metEpoch") is None and cfg.get("met_epoch_utc"):      # a flight whose captures did not record liftoff
                v["metEpoch"] = datetime.datetime.fromisoformat(cfg["met_epoch_utc"]).replace(tzinfo=datetime.timezone.utc).timestamp()
            json.dump(v, open(vp, "w"), indent=1)
        gate(cfg, stage)
        rows, _ = build_index([stage])
        json.dump({"snapshots": rows}, open(os.path.join(stage, INDEX), "w"), indent=1)
        if a.no_archive:
            shutil.copytree(stage, folder)
            json.dump({"snapshots": rows}, open(targets[1], "w"), indent=1)
            print("%d snapshot(s) in %d set(s), stamped for their tiers, NOT archived (no password asked):\n  %s\n  %s\n"
                  "Archive the folder yourself (7z, header-encrypted) as %s and publish the index beside it."
                  % (len(rows), len({r["set"] for r in rows}), folder, targets[1], archive))
            return
        out = targets[0]
        r = subprocess.run([sevenz(), "a", "-t7z", "-mx=9", "-mhe=on", "-p", "-bso0", "-bsp0", out, "."], cwd=stage,
                           input=(pw + "\n" + pw + "\n").encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode != 0:
            sys.exit("snapshot_bundle: 7z failed:\n" + r.stderr.decode(errors="replace")[-600:])
    json.dump({"snapshots": rows}, open(targets[1], "w"), indent=1)
    man = {"archive": archive, "bytes": os.path.getsize(targets[0]), "sha256": sha256_file(targets[0]),
           "snapshots": len(rows), "sets": sorted({r["set"] for r in rows})}
    json.dump(man, open(targets[2], "w"), indent=1)
    print("%d snapshot(s) in %d set(s), %d bytes, sha256 %s" % (len(rows), len(man["sets"]), man["bytes"], man["sha256"][:16]))
    print("written to %s:\n  %s\n  %s\n  %s" % (outdir, archive, index_name, manifest_name))


def cmd_verify(a):
    mp = a.manifest or os.path.join(os.path.dirname(os.path.abspath(a.archive)), MANIFEST)
    man = json.load(open(mp))
    size = os.path.getsize(a.archive)
    if size != man["bytes"]:
        sys.exit("snapshot_bundle: %s is %d bytes, the manifest says %d -- an incomplete download?" % (a.archive, size, man["bytes"]))
    sha = sha256_file(a.archive)
    if sha != man["sha256"]:
        sys.exit("snapshot_bundle: sha256 %s is not the manifest's %s" % (sha, man["sha256"]))
    print("ok: %s, %d bytes, sha256 %s..., %d snapshot(s)" % (os.path.basename(a.archive), size, sha[:12], man["snapshots"]))


def cmd_list(a):
    rows = json.load(open(a.index or INDEX))["snapshots"]
    print("%-52s %-15s %-13s %s" % ("snapshot", "GMT", "MET", "next"))
    for r in rows:
        print("%-52s %-15s %-13s %s" % (r["name"], r.get("gmt", "-"), r.get("met", "-"), r.get("next", "")))


def extract_one(archive, name, to, pw):
    """Unpack snapshot `name` ("SET/NAME") to to/SET/NAME; returns that path.  Through py7zr (pip install py7zr)."""
    import py7zr
    try:
        with py7zr.SevenZipFile(archive, password=pw) as z:
            z.extract(path=to, targets=[n for n in z.getnames() if n == name or n.startswith(name + "/")])
    except Exception:
        # py7zr has no clean wrong-password error: on an encrypted header it raises LZMAError, TypeError, CrcError, ...
        sys.exit("snapshot_bundle: could not extract %s -- wrong password" % name)
    path = os.path.join(to, name)
    if not os.path.isfile(os.path.join(path, "vehicle.json")):
        sys.exit("snapshot_bundle: no such snapshot %s (`list`)" % name)
    return path


def cmd_extract(a):
    pw = read_password(False, a.archive)
    os.makedirs(a.to, exist_ok=True)
    for name in a.names:
        print(extract_one(a.archive, name, a.to, pw))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("index")
    p.add_argument("roots", nargs="+")
    p.add_argument("-o", default=INDEX)
    p.set_defaults(f=cmd_index)
    p = sub.add_parser("release")
    p.add_argument("root")
    p.add_argument("-o", default=".", help="the directory the three files go in (default: here)")
    p.add_argument("--tiers", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "snapshot-tiers.json"))
    p.add_argument("--dry-run", action="store_true", help="print the tier assignment and stop (no password)")
    p.add_argument("--no-archive", action="store_true",
                   help="stamp the snapshots and write the index, but leave the archive to the owner: OUTDIR/<archive name without .7z>/ is the tree to pack")
    p.set_defaults(f=cmd_release)
    p = sub.add_parser("pack")
    p.add_argument("archive")
    p.add_argument("roots", nargs="+")
    p.add_argument("--index")
    p.set_defaults(f=cmd_pack)
    p = sub.add_parser("verify")
    p.add_argument("archive")
    p.add_argument("manifest", nargs="?")
    p.set_defaults(f=cmd_verify)
    p = sub.add_parser("list")
    p.add_argument("index", nargs="?")
    p.set_defaults(f=cmd_list)
    p = sub.add_parser("extract")
    p.add_argument("archive")
    p.add_argument("names", nargs="+")
    p.add_argument("--to", default="snapshots")
    p.add_argument("--index")
    p.set_defaults(f=cmd_extract)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
