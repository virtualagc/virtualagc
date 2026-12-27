#!/usr/bin/env python3
"""portview.py --setup: unpack (and, if wanted, first fetch) portview's picture archives, then convert the 500 m months.

    portview.py --setup [SOURCE ...] [--months 1,5 | all | none] [--no-convert] [--bm500-anyway] [--keep] [--yes]

SOURCE is where the archives are:
  a FOLDER holding portview-*.7z (and, if it has one, portview-archives.json), or
  the ADDRESS of a folder on a web server that holds them and portview-archives.json, e.g. ibiblio.org/apollo/Downloads
  (https:// is assumed when no scheme is given).  No address is built in: the one you name is the one used.
With no SOURCE, this folder and your Downloads folder are looked in.

What gets installed:
  portview-essential.7z  if the essential assets are missing;
  portview-optional.7z   if any of what it adds is missing;
  portview-bm500-MM.7z   the 500 m Blue Marble months: those named by --months; with a web address and no --months, you are
                         asked (each is about 350 MB; the flight's month is the one that matters: May for STS-134, January
                         for STS-81); with a folder, every month the folder holds that is not installed yet.
Archives are unpacked into this folder (yaShuttle/discretePanel).  Ones fetched from a web address are checked against the
size and SHA-256 in portview-archives.json and deleted after unpacking (--keep keeps them in portview-downloads/); ones
already on your disk are never deleted.  Then each installed 500 m month is converted for the graphics card (a few minutes a
month on a desktop, up to half an hour on a small computer, about 2.4 GB of disk each; --no-convert leaves that to portview's
first use).  Before any 500 m month is fetched, unpacked or converted, the graphics card is asked whether portview can show
it at all (S3TC textures of 10800 pixels); if not, none is installed (--bm500-anyway: install them unchecked).  Needs py7zr
for the unpacking.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

MANIFEST = "portview-archives.json"
ESSENTIAL_ARCHIVE = "portview-essential.7z"
OPTIONAL_ARCHIVE = "portview-optional.7z"
BM_RE = re.compile(r"^portview-bm500-(\d\d)\.7z$")
ALLOWED_TOP = ("portview/", "textures/")
MB = 1024 * 1024
CONVERTED_PER_MONTH = 2.4e9


def normalise_source(text):
    """A folder stays as it is; an address gets its scheme and a closing slash.  -> ("dir", path) or ("url", base)."""
    expanded = os.path.expanduser(text)
    if os.path.isdir(expanded):
        return "dir", os.path.abspath(expanded)
    if "://" not in text and (text.startswith(("/", ".", "~")) or os.path.exists(expanded)):
        raise SystemExit("portview --setup: %s is not a folder" % text)
    if "://" not in text:
        text = "https://" + text
    return "url", text if text.endswith("/") else text + "/"


def default_sources(here):
    out = [here]
    for d in (os.path.join(os.path.expanduser("~"), "Downloads"),):
        if os.path.isdir(d) and os.path.abspath(d) != os.path.abspath(here):
            out.append(d)
    return [("dir", d) for d in out]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(8 * MB), b""):
            h.update(block)
    return h.hexdigest()


def read_manifest_dir(folder):
    p = os.path.join(folder, MANIFEST)
    try:
        return json.load(open(p))
    except (OSError, ValueError):
        return {}


def fetch_manifest(base):
    url = base + MANIFEST
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise SystemExit("portview --setup: could not read %s (%s)" % (url, getattr(e, "reason", e)))


def catalogue(sources):
    """-> {archive name: {"where": ("dir"|"url", path-or-base), "sha256": hex or None, "archiveBytes": n or None, "bytes": n or None}},
    the first source that has a name winning."""
    out = {}
    for kind, loc in sources:
        if kind == "dir":
            man = read_manifest_dir(loc)
            for f in sorted(os.listdir(loc)):
                if f == ESSENTIAL_ARCHIVE or f == OPTIONAL_ARCHIVE or BM_RE.match(f):
                    e = man.get(f, {})
                    out.setdefault(f, {"where": (kind, loc), "sha256": e.get("sha256"), "archiveBytes": e.get("archiveBytes"),
                                       "bytes": e.get("bytes")})
        else:
            for f, e in fetch_manifest(loc).items():
                if isinstance(e, dict) and (f == ESSENTIAL_ARCHIVE or f == OPTIONAL_ARCHIVE or BM_RE.match(f)):
                    out.setdefault(f, {"where": (kind, loc), "sha256": e.get("sha256"), "archiveBytes": e.get("archiveBytes"),
                                       "bytes": e.get("bytes")})
    return out


def parse_months(text):
    if text is None:
        return None
    t = text.strip().lower()
    if t in ("all", "none"):
        return list(range(1, 13)) if t == "all" else []
    try:
        months = sorted({int(x) for x in t.replace(" ", "").split(",") if x})
    except ValueError:
        raise SystemExit("portview --setup: --months wants numbers 1-12 separated by commas, or all, or none (not %r)" % text)
    if not months or any(m < 1 or m > 12 for m in months):
        raise SystemExit("portview --setup: --months wants numbers 1-12 (not %r)" % text)
    return months


def month_installed(here, month):
    raw = os.path.join(here, "portview", "cache", "bm500", "raw")
    return os.path.isdir(raw) and any(f.startswith("world.2004%02d." % month) for f in os.listdir(raw))


MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def status_report(here):
    """What portview has of the 500 m Blue Marble, month by month, so nobody finds out in the middle of a run: a month with all 32 quarters
    converted is complete; fewer and the rest are converted in the background, nearest first, while the ordinary map is drawn there."""
    sys.path.insert(0, os.path.join(here, "portview"))
    import convert_bm500 as bm
    print("500 m Blue Marble (portview/cache/bm500):")
    for m in range(1, 13):
        raw, conv = bm.month_state(m)
        if raw == 0 and conv == 0:
            state = "not installed (portview-bm500-%02d.7z)" % m
        elif conv == 32:
            state = "complete"
        elif raw == 8 or conv:
            state = "pictures %d/8, converted quarters %d/32: %s" % (raw, conv, "the rest are converted as needed; until a quarter exists the ordinary map shows there"
                                                                   if raw == 8 else "INCOMPLETE")
        else:
            state = "pictures %d/8 only: INCOMPLETE" % raw
        print("  %2d %-9s %s" % (m, MONTH_NAMES[m - 1], state))
    print("  to convert a whole month before a run:  python3 portview.py --setup --months N   (converts only the months named)")
    return 0


def say(text):
    print("portview --setup: " + text, flush=True)


def check_graphics(here, a):
    """Before any 500 m month is fetched, unpacked or converted (half an hour a month on a small computer), ask this computer's
    graphics card whether portview could show it at all (portview.py --gl-probe: S3TC textures of 10800 pixels).  -> True to go
    ahead; False when the card cannot, or when it could not be asked and the user says not to (or --bm500-anyway is not given and
    nobody is there to ask)."""
    if a.bm500_anyway:
        return True
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        probe = {"ok": False, "why": "no desktop display here (DISPLAY is not set)"}
    else:
        try:
            r = subprocess.run([sys.executable, os.path.join(here, "portview.py"), "--gl-probe", "--json"], capture_output=True, text=True,
                               timeout=120)
            lines = [ln for ln in r.stdout.splitlines() if ln.strip().startswith("{")]
            probe = json.loads(lines[-1]) if lines else {"ok": False, "why": "the probe gave no answer, exit status %d" % r.returncode}
        except (OSError, subprocess.TimeoutExpired, ValueError) as e:
            probe = {"ok": False, "why": str(e)}
    if probe.get("ok") and not probe.get("bm500"):
        say("the graphics card (%s) can show the 500 m Blue Marble%s" % (probe.get("renderer", "?"),
            "; but " + probe["bm500Note"] if probe.get("bm500Note") else ""))
        return True
    if probe.get("ok"):
        say("the graphics card (%s, OpenGL %s) cannot show the 500 m Blue Marble: %s.  No 500 m month will be fetched, unpacked "
            "or converted; portview uses the ordinary Blue Marble.  (--bm500-anyway installs them regardless, e.g. for another "
            "computer that shares this folder.)" % (probe.get("renderer", "?"), probe.get("version", "?"), probe["bm500"]))
        return False
    say("could not ask the graphics card whether it can show the 500 m Blue Marble (%s).  Running --setup from the desktop, "
        "where portview itself runs, lets it check." % probe.get("why", "?"))
    if a.yes or not sys.stdin.isatty():
        say("no 500 m month installed for now (--bm500-anyway installs them unchecked)")
        return False
    try:
        return input("install and convert 500 m months anyway? (yes/no) [no]: ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def download(base, name, dest, expected_bytes, sha):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    url = base + urllib.parse.quote(name)
    part = dest + ".part"
    say("fetching %s%s" % (url, " (%d MB)" % (expected_bytes // MB) if expected_bytes else ""))
    done, last = 0, -1
    try:
        with urllib.request.urlopen(url, timeout=120) as r, open(part, "wb") as f:
            while True:
                block = r.read(4 * MB)
                if not block:
                    break
                f.write(block)
                done += len(block)
                if expected_bytes and sys.stdout.isatty() and done * 100 // expected_bytes != last:
                    last = done * 100 // expected_bytes
                    print("\r  %d%%" % last, end="", flush=True)
    except (urllib.error.URLError, OSError) as e:
        try:
            os.unlink(part)
        except OSError:
            pass
        raise SystemExit("\nportview --setup: could not fetch %s (%s)" % (url, getattr(e, "reason", e)))
    if sys.stdout.isatty() and expected_bytes:
        print()
    os.replace(part, dest)
    return dest


def file_size(path):
    """The size of PATH.  A file on a network share can refuse stat (Windows reports an NFS read delegation held by the server as a locked byte
    range, WinError 33) while it opens and reads; the size is then the offset of its end."""
    try:
        return os.path.getsize(path)
    except PermissionError:
        with open(path, "rb") as f:
            return f.seek(0, os.SEEK_END)


def verify(path, size, sha):
    if size is not None and file_size(path) != size:
        return "%d bytes, expected %d" % (file_size(path), size)
    if sha and sha256_file(path) != sha:
        return "its SHA-256 is not the one in %s" % MANIFEST
    return None


def unpack(path, here):
    """Extract the archive into `here`; refuses a name outside portview/ and textures/ or one that climbs out."""
    try:
        import py7zr
    except ImportError:
        raise SystemExit("portview --setup: unpacking needs py7zr: pip install py7zr (or unpack %s here with your own unpacker)"
                         % os.path.basename(path))
    with py7zr.SevenZipFile(path) as z:
        names = z.getnames()
        for n in names:
            norm = n.replace("\\", "/")
            if norm.startswith("/") or ".." in norm.split("/") or not (norm.startswith(ALLOWED_TOP) or norm in ("portview", "textures")):
                raise SystemExit("portview --setup: %s holds %r, which is not under portview/ or textures/; not unpacked"
                                 % (os.path.basename(path), n))
    with py7zr.SevenZipFile(path) as z:
        z.extractall(path=here)
    return len(names)


def newer_here(cat, name, here):
    """True when the archive `name`, in a local folder, holds files that are not installed: a newer archive than the one unpacked
    before (portview-optional.7z gained Ben Guerir and Moron on 2026-12-02, and a copy of the older one left them out, with
    nothing to say so).  Says which.  An archive at a web address is not listed before it is fetched: False."""
    kind, loc = cat[name]["where"]
    if kind != "dir":
        return False
    try:
        import py7zr
        with py7zr.SevenZipFile(os.path.join(loc, name)) as z:
            files = [i.filename.replace("\\", "/") for i in z.list() if not i.is_directory]
    except Exception:
        return False
    absent = [f for f in files if not os.path.exists(os.path.join(here, f))]
    if not absent:
        return False
    tops = sorted({"/".join(f.split("/")[:4]) if "/sites/" in f else os.path.dirname(f) for f in absent})
    say("%s holds %d file(s) not installed here (%s%s): it is unpacked again" % (name, len(absent), ", ".join(tops[:6]),
                                                                                 ", ..." if len(tops) > 6 else ""))
    return True


def main(argv, here, hooks):
    """hooks: {"essential": names that must exist, "optional_missing": f(here) -> phrases}.  -> exit status."""
    ap = argparse.ArgumentParser(prog="portview.py --setup", description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("\n\n", 1)[1])
    ap.add_argument("source", nargs="*", metavar="SOURCE", help="a folder, or the address of a folder on a web server")
    ap.add_argument("--months", "--month", dest="months", metavar="LIST", help="500 m months to install: 1,5 or all or none")
    ap.add_argument("--no-convert", action="store_true", help="unpack only; portview converts the 500 m pictures when first used")
    ap.add_argument("--bm500-anyway", action="store_true",
                    help="install the 500 m months without asking the graphics card whether it can show them")
    ap.add_argument("--keep", action="store_true", help="keep archives fetched from a web address (in portview-downloads/)")
    ap.add_argument("--yes", action="store_true", help="ask nothing")
    ap.add_argument("--status", action="store_true",
                    help="report, per month, the 500 m pictures and converted quarters here, and do nothing else")
    a = ap.parse_args(argv)
    if a.status:
        return status_report(here)
    months_wanted = parse_months(a.months)
    sources = [normalise_source(s) for s in a.source] or default_sources(here)
    cat = catalogue(sources)
    if not cat:
        say("no portview-*.7z found in %s%s" % (", ".join(loc for _, loc in sources),
                                              "" if a.source else "; name a folder or an address: portview.py --setup ibiblio.org/apollo/Downloads"))
        return 1

    plan = []
    have_files = lambda names: all(any(os.path.exists(os.path.join(here, d, f)) for d in ("textures", os.path.join("portview", "cache")))
                                   for f in names)
    if ESSENTIAL_ARCHIVE in cat and (not have_files(hooks["essential"]) or newer_here(cat, ESSENTIAL_ARCHIVE, here)):
        plan.append(ESSENTIAL_ARCHIVE)
    elif ESSENTIAL_ARCHIVE not in cat and not have_files(hooks["essential"]):
        say("%s is not in %s" % (ESSENTIAL_ARCHIVE, ", ".join(loc for _, loc in sources)))
    if OPTIONAL_ARCHIVE in cat and (hooks["optional_missing"](here) or newer_here(cat, OPTIONAL_ARCHIVE, here)):
        plan.append(OPTIONAL_ARCHIVE)
    available = sorted(int(BM_RE.match(f).group(1)) for f in cat if BM_RE.match(f))
    bm500_ok = True
    if (available or any(month_installed(here, m) for m in range(1, 13))) and months_wanted != []:
        bm500_ok = check_graphics(here, a)
        if not bm500_ok:
            available, months_wanted = [], []
    if months_wanted is None:
        remote = [m for m in available if cat["portview-bm500-%02d.7z" % m]["where"][0] == "url"]
        local = [m for m in available if m not in remote]
        months_wanted = [m for m in local if not month_installed(here, m)]
        if remote and not a.yes and sys.stdin.isatty():
            sizes = {m: cat["portview-bm500-%02d.7z" % m]["archiveBytes"] for m in remote}
            print("500 m Blue Marble months available (about %d MB each; the flight's month matters: May for STS-134, "
                  "January for STS-81): %s" % (max([v for v in sizes.values() if v] or [350 * MB]) // MB,
                                               ", ".join("%d%s" % (m, "*" if month_installed(here, m) else "") for m in remote)))
            if any(month_installed(here, m) for m in remote):
                print("(* = already installed)")
            try:
                text = input("which to install? (e.g. 1,5; all; none) [none]: ").strip() or "none"
            except EOFError:
                text = "none"
            months_wanted += [m for m in parse_months(text) if m in remote and not month_installed(here, m)]
        elif remote:
            say("500 m months %s are available at that address; name the ones you want with --months (e.g. --months 5)"
                % ",".join(str(m) for m in remote))
    missing = [m for m in months_wanted if m not in available]
    for m in missing:
        say("month %d has no portview-bm500-%02d.7z in the sources" % (m, m))
    months_wanted = [m for m in months_wanted if m in available and not month_installed(here, m)]
    plan += ["portview-bm500-%02d.7z" % m for m in months_wanted]

    if not plan:
        say("nothing to unpack: the assets %s here already" % ("are" if not missing else "named are"))
    need = sum((cat[n]["bytes"] or 0) + (cat[n]["archiveBytes"] or 0 if cat[n]["where"][0] == "url" else 0) for n in plan)
    need += (0 if a.no_convert else CONVERTED_PER_MONTH * len(months_wanted))
    free = shutil.disk_usage(here).free
    if need and free < need + 2 ** 30:
        say("about %.1f GB of disk needed here and %.1f GB free; nothing done" % (need / 1e9, free / 1e9))
        return 1

    fetched = []
    for name in plan:
        entry = cat[name]
        kind, loc = entry["where"]
        if kind == "url":
            path = os.path.join(here, "portview-downloads", name)
            if not (os.path.exists(path) and verify(path, entry["archiveBytes"], entry["sha256"]) is None):
                download(loc, name, path, entry["archiveBytes"], entry["sha256"])
            fetched.append(path)
        else:
            path = os.path.join(loc, name)
        bad = verify(path, entry["archiveBytes"], entry["sha256"])
        if bad:
            say("%s: %s; not unpacked" % (name, bad))
            return 1
        say("unpacking %s" % name)
        n = unpack(path, here)
        say("  %d files" % n)
    if not a.keep:
        for p in fetched:
            try:
                os.unlink(p)
            except OSError:
                pass
        d = os.path.join(here, "portview-downloads")
        if os.path.isdir(d) and not os.listdir(d):
            os.rmdir(d)

    status = 0
    converter = os.path.join(here, "portview", "convert_bm500.py")
    named = months_wanted if (a.months is not None or months_wanted) else []
    todo = [m for m in sorted(set(named)) if month_installed(here, m)]    # only the months named or just unpacked (a converted one is a quick no-op)
    if todo and bm500_ok and not a.no_convert and os.path.exists(converter):
        for m in todo:
            say("converting month %d for the graphics card (a few minutes)" % m)
            rc = subprocess.call([sys.executable, converter, "--month", str(m)])
            if rc:
                say("the conversion of month %d did not finish (status %d); portview will finish it when it runs" % (m, rc))
                status = 1
    return status
