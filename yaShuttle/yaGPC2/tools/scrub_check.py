#!/usr/bin/env python3
"""THE PUBLISHED SNAPSHOT ARCHIVES, OPENED AND SEARCHED for code their password's holders must not get (flightwizard.py --scrub-check).

For each mission whose snapshot archive is in the folder: the archive and the two volumes it is judged by (the whole volume and the
OPS 2 tier volume, whose password the snapshot archive uses) are unpacked into a temporary directory that is deleted afterwards, and
every snapshot's memory is searched for the blocks the tier volume leaves out (check_snapshot_tape.py).  Before that the search is
shown a memory with a piece of a left-out block planted in it, which it must flag, so that a PASS cannot come from a search that
finds nothing.  PASS or FAIL per archive; exit status 1 on any FAIL or if nothing could be checked.
"""
import glob
import hashlib
import os
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import check_snapshot_tape as T                     # noqa: E402
import snapshot_bundle as SB                        # noqa: E402


def _sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def _unpack(archive, where, ask):
    """Unpack ARCHIVE into WHERE with the developer's environment password if it opens it, the one typed otherwise."""
    import py7zr
    for pw in (SB.dev_password(archive), None):
        if pw is None:
            try:
                pw = ask("password for %s: " % os.path.basename(archive))
            except (EOFError, OSError):
                pw = None
        if not pw:
            continue
        try:
            with py7zr.SevenZipFile(archive, password=pw) as z:
                z.extractall(where)
            return True
        except Exception:                            # py7zr has no clean wrong-password error
            pass
    print("  %s: the password does not open it" % os.path.basename(archive))
    return False


def _volume(tier, folders, plain, tmp, ask):
    """The bytes of TIER's volume as a file: an unencrypted copy, else unpacked from its archive in one of FOLDERS."""
    if tier["sha"] in plain:
        return plain[tier["sha"]]
    for folder in folders:
        a = os.path.join(folder, tier["archive"])
        if os.path.isfile(a):
            out = tempfile.mkdtemp(dir=tmp)
            if _unpack(a, out, ask):
                for p in glob.glob(os.path.join(out, "**", "*.mmv"), recursive=True):
                    if _sha(p) == tier["sha"]:
                        return p
                print("  %s does not hold the expected volume" % tier["archive"])
    return None


def scan(snaps, full, tier):
    """-> (windows found in a memory with a piece of left-out code planted in it, [(SET/NAME, windows)] for the snapshots under snaps)."""
    bad = T.forbidden(full, tier)
    _, _, fb = T.av.read_volume(T.Path(full))
    _, _, tb = T.av.read_volume(T.Path(tier))
    gone = np.frombuffer(b"".join(fb[i] for i in sorted(set(fb) - set(tb))), dtype=">u2")
    planted = np.zeros(1 << 19, dtype=">u2")
    at = len(gone) // 3 // T.W * T.W
    planted[1001:1001 + 4096] = gone[at:at + 4096]
    control = int(np.isin(T.hashes(planted), bad).sum())
    return control, [("/".join(d.split(os.sep)[-2:]), T.count(d, bad)) for d in T.snapshots([snaps])]


def check(missions, folders, plain, ask, volume_folders=()):
    """missions: wizard_missions.MISSIONS.  folders: where archives are looked for, the first first.  -> exit status."""
    checked = failed = 0
    for m in missions:
        for c in m["combos"]:
            name = c["snapshot_archive"]
            archive = next((os.path.join(f, name) for f in folders if os.path.isfile(os.path.join(f, name))), None)
            if archive is None:
                if not os.environ.get("PUSH_GUARD"):      # a push checks only the archives it carries; the others are not its business
                    print("%s: not checked -- %s is not in the folder you named (%s)" % (m["id"], name, " or ".join(folders)))
                continue
            print("%s: %s" % (m["id"], archive))
            with tempfile.TemporaryDirectory() as tmp:
                full = c["tiers"][0]
                tier = next(t for t in c["tiers"] if t["name"].endswith("no136"))
                near = [os.path.dirname(archive)] + folders + list(volume_folders)   # a folder holding only the snapshot archive
                fv, tv = _volume(full, near, plain, tmp, ask), _volume(tier, near, plain, tmp, ask)
                snaps = os.path.join(tmp, "snapshots")
                if not fv or not tv or not _unpack(archive, snaps, ask):
                    print("  FAIL: could not be checked (the volumes %s and %s and the archive are all needed)" % (full["archive"], tier["archive"]))
                    checked, failed = checked + 1, failed + 1
                    continue
                control, rows = scan(snaps, fv, tv)
                if control <= T.ALLOWED:
                    print("  FAIL: the search did not find a planted piece of the left-out code (%d windows): it cannot be trusted" % control)
                    checked, failed = checked + 1, failed + 1
                    continue
                print("  control: a planted piece of left-out code is found (%d windows)" % control)
                dirty = [r for r in rows if r[1] > T.ALLOWED]
                for r in dirty[:10]:
                    print("    %-52s %6d windows" % r)
                if len(dirty) > 10:
                    print("    ... and %d more" % (len(dirty) - 10))
                checked += 1
                if dirty or not rows:
                    failed += 1
                    print("  FAIL: %d of %d snapshots hold code the %s volume leaves out" % (len(dirty), len(rows), tier["name"]))
                else:
                    print("  PASS: %d snapshots, none holds code the %s volume leaves out (most matches in one: %d, allowed %d)"
                          % (len(rows), tier["name"], max(r[1] for r in rows), T.ALLOWED))
    if not checked:
        print("\nNOTHING WAS CHECKED.")
        return 1
    print("\n%s" % ("ALL ARCHIVES CHECKED PASS" if not failed else "%d ARCHIVE(S) FAIL" % failed))
    return 1 if failed else 0
