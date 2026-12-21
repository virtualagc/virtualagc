#!/usr/bin/env python3
"""Find and download older NAIP quarter-quads for a site from USGS EarthExplorer's machine-to-machine (M2M) API.

    export USGS_USERNAME=...  USGS_TOKEN=...          # your ERS user name and an *application token* (never printed, never stored)
    python3 portview/fetch_naip_ee.py SITE [SITE ...] [--before 2007-06-01] [--after 1990-01-01] [--dry-run] [--dest DIR]
    python3 portview/fetch_naip_ee.py --list-sites

The need: fetch_assets.py builds a site's ground picture from the services' LATEST NAIP (USGS ImageServer) or, with naip_year, from Planetary Computer's
2010-onward archive.  For a mission flown earlier (STS-117's East Coast abort sites, June 2007) the airfield may since have been rebuilt (Cherry Point
was, in 2012 and 2022).  EarthExplorer holds the older surveys, which the interactive search finds with a date range (1990-01-01 to 2007-12-31);
this does the same search from the command line, then downloads the tiles, as the ZIPs of `n_<quad>_<corner>_<zone>_<res>_<date>.ZIP` that
naip_local.py reads.

WHAT IT DOES, per site:
  1. the site's ring 0 box (fetch_assets.py's SITES, +-4 km) is searched in the NAIP dataset for scenes acquired between --after and --before;
  2. the scenes are grouped by flight date; the NEWEST group that covers the whole box is chosen (else the newest group, with a warning), so the picture
     is of one survey where possible, and as late before the mission as the archive allows;
  3. --dry-run stops here, listing every scene it found, the chosen ones marked; otherwise each chosen scene's download product is requested and the ZIP
     saved in --dest (default /mnt/STORAGE/forClaude, where the Cherry Point tiles went), skipping files already there.
NAIP is a US government work; there are no restrictions on its use.

A login is needed even to search.  Make the application token at https://ers.cr.usgs.gov/ (Profile -> Applications / "Generate application token"), and the
account must have M2M access (request it from the EarthExplorer account page if the login says so).  Nothing here stores the token.

NOT VERIFIED AGAINST THE LIVE SERVICE when written (the API documentation is behind the login): the request shapes follow the published M2M 1.5 API
(login-token, dataset-search, scene-search, download-options, download-request, download-retrieve).  Every service error is printed in full, as JSON, and
--debug prints each request's name and the response's top-level keys, so a changed field name is quick to fix."""
import argparse, json, os, sys, time, urllib.request, urllib.error, zipfile, datetime, collections

HERE = os.path.dirname(os.path.abspath(__file__))
API = os.environ.get("USGS_M2M_URL", "https://m2m.cr.usgs.gov/api/api/json/stable/")
DEBUG = False


class M2MError(Exception):
    pass


def _text(body, n=800):
    """A service's error body as plain words: its HTML (an ERS error page, say) without the markup, scripts and styles."""
    import re, html
    if "<" in body:
        body = re.sub(r"(?is)<(script|style|head).*?</\1>", " ", body)
        body = html.unescape(re.sub(r"(?s)<[^>]+>", " ", body))
    return re.sub(r"\s+", " ", body).strip()[:n]


def call(endpoint, payload, key=None, timeout=300):
    """One M2M request -> its 'data'.  The login and the key travel as the API says: the key in the X-Auth-Token header."""
    hdr = {"Content-Type": "application/json"}
    if key:
        hdr["X-Auth-Token"] = key
    req = urllib.request.Request(API + endpoint, data=json.dumps(payload).encode(), headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = json.load(r)
    except urllib.error.HTTPError as e:
        raise M2MError("%s: HTTP %d %s" % (endpoint, e.code, _text(e.read().decode("utf-8", "replace"))))
    except urllib.error.URLError as e:
        raise M2MError("%s: %s" % (endpoint, e))
    if DEBUG:
        print("  [%s] -> %s" % (endpoint, sorted(body) if isinstance(body, dict) else type(body)), file=sys.stderr)
    if body.get("errorCode"):
        raise M2MError("%s: %s -- %s" % (endpoint, body.get("errorCode"), body.get("errorMessage")))
    return body.get("data")


def login():
    user, token = os.environ.get("USGS_USERNAME"), os.environ.get("USGS_TOKEN")
    if not user or not token:
        sys.exit("fetch_naip_ee: set USGS_USERNAME and USGS_TOKEN (an ERS application token) in the environment; see --help")
    try:
        key = call("login-token", {"username": user, "token": token})
    except M2MError as e:
        sys.exit("fetch_naip_ee: login failed: %s" % str(e).replace(token, "***"))
    if not key:
        sys.exit("fetch_naip_ee: login failed: the service returned no API key")
    return key


def naip_dataset(key):
    """The NAIP dataset's name: dataset-search 'NAIP', the entry whose alias or name says naip (USGS calls it 'naip')."""
    found = call("dataset-search", {"datasetName": "naip"}, key) or []
    for d in found:
        if str(d.get("datasetAlias", "")).lower() == "naip":
            return d["datasetAlias"]
    for d in found:
        if "naip" in str(d.get("datasetAlias", "") + d.get("collectionName", "")).lower():
            return d.get("datasetAlias") or d.get("collectionName")
    sys.exit("fetch_naip_ee: no NAIP dataset in the search: %s" % json.dumps([(d.get("datasetAlias"), d.get("collectionName")) for d in found]))


def scene_date(s):
    """YYYY-MM-DD of a scene result: the temporalCoverage start, else the date in its display id (n_..._YYYYMMDD)."""
    tc = s.get("temporalCoverage") or {}
    d = str(tc.get("startDate") or "")[:10]
    if len(d) == 10 and d[4] == "-":
        return d
    tail = str(s.get("displayId") or s.get("entityId") or "").rsplit("_", 1)[-1][:8]
    if len(tail) == 8 and tail.isdigit():
        return "%s-%s-%s" % (tail[:4], tail[4:6], tail[6:])
    return ""


def scene_bounds(s):
    """(west, south, east, north) of a scene result, from its spatialBounds or the extremes of its spatialCoverage polygon."""
    sb = s.get("spatialBounds")
    if isinstance(sb, dict) and sb.get("coordinates"):
        pts = [p for ring in sb["coordinates"] for p in ring]
    else:
        sc = s.get("spatialCoverage") or {}
        pts = [p for ring in sc.get("coordinates", []) for p in ring]
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def covers(bounds_list, box, step=0.01):
    """True when every point of a grid over box (west, south, east, north) lies within some scene's bounds (a rectangle test; quarter-quads are
    nearly rectangles in lon/lat, so this errs only at slivers along their slanted edges)."""
    w, s, e, n = box
    y = s
    while y <= n + 1e-9:
        x = w
        while x <= e + 1e-9:
            if not any(b[0] <= x <= b[2] and b[1] <= y <= b[3] for b in bounds_list):
                return False
            x += step
        y += step
    return True


def choose(scenes, box):
    """Group scenes by flight date, and the newest group (dates one flight season apart merged) that covers the box: -> (chosen, groups, covered).
    Scenes of one survey carry different dates (a few weeks), so groups are by calendar year, newest first."""
    by_year = collections.defaultdict(list)
    for s in scenes:
        d = scene_date(s)
        if d:
            by_year[d[:4]].append(s)
    groups = sorted(by_year.items(), reverse=True)
    for year, ss in groups:
        bl = [b for b in (scene_bounds(s) for s in ss) if b]
        if bl and covers(bl, box):
            return ss, groups, True
    return (groups[0][1] if groups else []), groups, False


def search(key, dataset, box, after, before):
    scenes, start = [], 1
    while True:
        r = call("scene-search", {
            "datasetName": dataset, "maxResults": 100, "startingNumber": start, "sceneFilter": {
                "spatialFilter": {"filterType": "mbr",
                                  "lowerLeft": {"latitude": box[1], "longitude": box[0]},
                                  "upperRight": {"latitude": box[3], "longitude": box[2]}},
                "acquisitionFilter": {"start": after, "end": before}}}, key)
        got = (r or {}).get("results", [])
        scenes += got
        total = (r or {}).get("totalHits", len(scenes))
        if not got or len(scenes) >= total:
            return scenes
        start += len(got)


def download(key, dataset, scenes, dest):
    ids = [s["entityId"] for s in scenes]
    opts = call("download-options", {"datasetName": dataset, "entityIds": ids}, key) or []
    pick = {}
    for o in opts:
        if not o.get("available", True):
            continue
        # the full-resolution GeoTIFF zip: the product named like 'Full Resolution' / the one whose name mentions zip; else the first available
        name = str(o.get("productName", "")).lower()
        score = (("full" in name) * 2 + ("zip" in name) + ("geotiff" in name))
        if o["entityId"] not in pick or score > pick[o["entityId"]][0]:
            pick[o["entityId"]] = (score, o)
    label = "naip-%d" % int(time.time())
    reqs = [{"entityId": e, "productId": o["id"]} for e, (sc, o) in pick.items()]
    if not reqs:
        sys.exit("fetch_naip_ee: no downloadable product among %d options: %s" % (len(opts), json.dumps(opts[:2])[:400]))
    r = call("download-request", {"downloads": reqs, "label": label}, key) or {}
    todo = list(r.get("availableDownloads", []))
    waited = 0
    while r.get("preparingDownloads") or r.get("requestedDownloadsCount", 0) > len(todo):
        if waited > 600:
            print("fetch_naip_ee: some downloads are still being prepared; run again later", file=sys.stderr)
            break
        time.sleep(10); waited += 10
        r = call("download-retrieve", {"label": label}, key) or {}
        todo = list(r.get("available", [])) or todo
        if not r.get("requested") and not r.get("preparing"):
            break
    names = {s["entityId"]: s.get("displayId") or s["entityId"] for s in scenes}
    for d in todo:
        url = d.get("url")
        if not url:
            continue
        out = os.path.join(dest, "%s.ZIP" % names.get(d.get("entityId"), d.get("entityId")))
        if os.path.exists(out) and zipfile.is_zipfile(out):
            print("  have", os.path.basename(out)); continue
        print("  downloading", os.path.basename(out), flush=True)
        part = out + ".part"
        with urllib.request.urlopen(url, timeout=600) as src, open(part, "wb") as f:
            while True:
                b = src.read(1 << 20)
                if not b:
                    break
                f.write(b)
        if not zipfile.is_zipfile(part):
            sys.exit("fetch_naip_ee: %s is not a ZIP (%d bytes); left as %s" % (os.path.basename(out), os.path.getsize(part), part))
        os.replace(part, out)


def site_box(site):
    sys.path.insert(0, HERE)
    import fetch_assets as F
    if site not in F.SITES:
        sys.exit("fetch_naip_ee: no site %r in fetch_assets.SITES (try --list-sites)" % site)
    b = F.ring_bounds(F.SITES[site], F.RINGS[0][0])
    return tuple(float(x) for x in b)


def main():
    global DEBUG
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("sites", nargs="*")
    ap.add_argument("--after", default="1990-01-01")
    ap.add_argument("--before", default="2007-06-01", help="the latest acquisition date wanted (STS-117 flew 2007-06-08)")
    ap.add_argument("--dest", default="/mnt/STORAGE/forClaude")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--list-sites", action="store_true")
    ap.add_argument("--debug", action="store_true")
    a = ap.parse_args()
    DEBUG = a.debug
    if a.list_sites:
        sys.path.insert(0, HERE)
        import fetch_assets as F
        for k, v in F.SITES.items():
            if v.get("naip"):
                print("%-6s %s" % (k, v["name"]))
        return 0
    if not a.sites:
        ap.error("name at least one SITE (see --list-sites)")
    key = login()
    dataset = naip_dataset(key)
    print("dataset %s; searching %s .. %s" % (dataset, a.after, a.before))
    try:
        for site in a.sites:
            box = site_box(site)
            print("\n%s: box W%.4f S%.4f E%.4f N%.4f" % (site, *box))
            scenes = search(key, dataset, box, a.after, a.before)
            chosen, groups, covered = choose(scenes, box)
            if not scenes:
                print("  no NAIP scenes in that range (the archive may start later for this state)"); continue
            for year, ss in groups:
                mark = "<-- chosen" if ss is chosen else ""
                print("  %s: %2d scene(s) %s" % (year, len(ss), mark))
                if a.dry_run:
                    for s in sorted(ss, key=lambda s: s.get("displayId", "")):
                        print("      %s  %s" % (scene_date(s), s.get("displayId") or s.get("entityId")))
            names = sorted(s.get("displayId") or s["entityId"] for s in chosen)
            listing = os.path.join(a.dest, "naip-%s-chosen.txt" % site)
            if os.path.isdir(a.dest) or not a.dry_run:
                os.makedirs(a.dest, exist_ok=True)
                with open(listing, "w") as f:
                    f.write("\n".join(names) + "\n")
                print("  the %d chosen scene names are in %s (to download them by hand in EarthExplorer)" % (len(names), listing))
            if not covered:
                print("  WARNING: no single year's scenes cover the whole box; the newest year is chosen -- check the gaps")
            if not a.dry_run:
                os.makedirs(a.dest, exist_ok=True)
                download(key, dataset, chosen, a.dest)
    finally:
        try:
            call("logout", {}, key)
        except Exception:                     # noqa: BLE001 -- a logout that fails changes nothing
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
