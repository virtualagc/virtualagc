#!/usr/bin/env python3
"""A site's ring 0 and fine ring from locally downloaded NAIP quarter-quad GeoTIFFs (an older survey than the service's latest).

    python3 portview/naip_local.py SITE DIR_WITH_THE_ZIPS_OR_TIFS [--only n_34076] [--label naip-2006] [--no-match] [--restore]

SITE is a key of cache/sites (nkt, ...).  The tiles come from USGS EarthExplorer (NAIP, "full resolution", n_<quad>_<ne|nw|se|sw>_<zone>_<res>_<date>);
NAIP is a US government work, no restrictions.  They are UTM NAD83 GeoTIFFs; each tile's zone is the number in its name (a directory may mix zones 11, 18, 19), and the tiles used for SITE are
picked by themselves: those that overlap its ring 0 box, of the NEWEST survey year among them (--only PREFIX restricts the names considered).  Each ring pixel (lon, lat linear, as
portview's rings are) is projected to UTM and sampled bilinearly from every tile that covers it.  Where two tiles overlap (different flights,
different colours) the western ones are matched in per-channel mean to the others over the overlap and the tiles are blended with a
weight that falls to zero at each tile's edge, so no seam shows.

Written for Cherry Point (nkt): the service's latest NAIP is 2022 (after the 2012 and 2022 runway work); STS-117's ECAL was June 2007, and the
2006 quarter-quads n_3407601_se (2006-10-14) and n_3407602_sw (2006-09-18) cover the whole airfield.  Unlike naip_edw.py this applies no
position shift or colour table (nothing was measured against another picture); NAIP is specified to +-5 m.
The previous ring0.jpg / ringF.jpg are kept as ring0_pre_naip.jpg / ringF_pre_naip.jpg (--restore puts them back)."""
import sys, os, glob, json, math, zipfile, tempfile, shutil, re
import numpy as np
from PIL import Image
Image.MAX_IMAGE_PIXELS = None

HERE = os.path.dirname(os.path.abspath(__file__))
A_, F_ = 6378137.0, 1 / 298.257222101      # GRS80 (NAD83)
K0, FE = 0.9996, 500000.0
FEATHER_PX = 250                            # the blend's width at a tile's edge, in tile pixels


def utm_forward(lon_deg, lat_deg, zone):
    """Krueger series, lon/lat degrees -> UTM easting, northing (m), northern hemisphere."""
    lon0 = math.radians(-183.0 + 6.0 * zone)
    n = F_ / (2 - F_)
    A = A_ / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64)
    al = [n / 2 - 2 * n ** 2 / 3 + 5 * n ** 3 / 16, 13 * n ** 2 / 48 - 3 * n ** 3 / 5, 61 * n ** 3 / 240]
    phi, dl = np.radians(lat_deg), np.radians(lon_deg) - lon0
    s = math.sqrt(n) * 2 / (1 + n)
    t = np.sinh(np.arctanh(np.sin(phi)) - s * np.arctanh(s * np.sin(phi)))
    xi = np.arctan2(t, np.cos(dl)); eta = np.arctanh(np.sin(dl) / np.sqrt(1 + t * t))
    xs, es = xi.copy(), eta.copy()
    for j, a in enumerate(al, 1):
        xs += a * np.sin(2 * j * xi) * np.cosh(2 * j * eta)
        es += a * np.cos(2 * j * xi) * np.sinh(2 * j * eta)
    return FE + K0 * A * es, K0 * A * xs


def zone_of(name):
    """The UTM zone in a NAIP tile name: n_<quad>_<corner>_<zone>_<res>_<date>."""
    m = re.search(r"_(\d\d)_\d+_(\d{8})", name)
    if not m:
        sys.exit("naip_local: cannot read the UTM zone from %r" % name)
    return int(m.group(1))


def year_of(name):
    return int(re.search(r"_(\d{8})\.", name).group(1)[:4])


def header(path):
    """(extent west, south, east, north in the tile's UTM, zone, year) without decoding the picture."""
    im = Image.open(path)
    tie, sc = im.tag_v2[33922], im.tag_v2[33550]
    X0, Y0, w, h = tie[3], tie[4], im.size[0], im.size[1]
    return (X0, Y0 - h * sc[1], X0 + w * sc[0], Y0), zone_of(os.path.basename(path)), year_of(os.path.basename(path))


def load_tile(path):
    im = Image.open(path)
    tie, sc = im.tag_v2[33922], im.tag_v2[33550]        # ModelTiepoint, ModelPixelScale
    return np.asarray(im.convert("RGB")), (tie[3], tie[4]), (sc[0], sc[1])


def sample(tile, E, N):
    """Bilinear samples (h, w, 3) float32 of a tile at UTM (E, N) grids, and its feathered weight (0 outside / on black no-data)."""
    img, (X0, Y0), (sx, sy) = tile
    mx = (E - X0) / sx - 0.5
    my = (Y0 - N) / sy - 0.5
    H, W = img.shape[:2]
    inside = (mx >= 0) & (my >= 0) & (mx <= W - 1.001) & (my <= H - 1.001)
    out = np.zeros(E.shape + (3,), np.float32)
    w = np.zeros(E.shape, np.float32)
    if not inside.any():
        return out, w
    ix = np.clip(np.floor(mx[inside]).astype(np.int64), 0, W - 2)
    iy = np.clip(np.floor(my[inside]).astype(np.int64), 0, H - 2)
    fx = (mx[inside] - ix)[:, None].astype(np.float32)
    fy = (my[inside] - iy)[:, None].astype(np.float32)
    c = (img[iy, ix] * (1 - fx) * (1 - fy) + img[iy, ix + 1] * fx * (1 - fy)
         + img[iy + 1, ix] * (1 - fx) * fy + img[iy + 1, ix + 1] * fx * fy)
    out[inside] = c
    edge = np.minimum(np.minimum(mx[inside], W - 1 - mx[inside]), np.minimum(my[inside], H - 1 - my[inside]))
    wt = np.clip(edge / FEATHER_PX, 0.0, 1.0) + 1e-3
    wt[c.sum(1) < 6] = 0.0                                # pure black is no data
    w[inside] = wt
    return out, w


def grid(bounds, size, r0, r1):
    lon = bounds[0] + (np.arange(size) + 0.5) / size * (bounds[2] - bounds[0])
    lat = bounds[3] - (np.arange(r0, r1) + 0.5) / size * (bounds[3] - bounds[1])
    return np.meshgrid(lon, lat)


def match_gains(tiles, bounds, size, zone=None):
    """Per tile a per-channel (gain 1, offset) that makes the tiles agree over their overlaps: for every overlapping pair the mean colour difference
    over their common samples (a coarse grid over the ring) is one equation, offset_b - offset_a = difference, weighted by the number of samples; the
    least-squares solution with the mean offset zero.  Offsets only: a gain fitted over an overlap that is mostly dark (forest, water) blows concrete out."""
    LON, LAT = grid(bounds, 1024, 0, 1024)
    EN = {}
    samp = []
    for name, t in tiles:
        z = zone_of(name)
        if z not in EN:
            EN[z] = utm_forward(LON, LAT, z)
        samp.append(sample(t, *EN[z]))
    n = len(tiles)
    rows, rhs, wts = [], [], []
    for a in range(n):
        for b in range(a + 1, n):
            both = (samp[a][1] > 0.05) & (samp[b][1] > 0.05)
            k = int(both.sum())
            if k < 5000:
                continue
            r = np.zeros(n); r[a], r[b] = -1.0, 1.0
            rows.append(r); wts.append(math.sqrt(k))
            rhs.append(samp[b][0][both].mean(0) - samp[a][0][both].mean(0))
            print("  %s / %s overlap %d samples, mean difference %s" % (tiles[a][0][:22], tiles[b][0][:22], k, np.round(rhs[-1], 1)))
    gains = {i: (np.ones(3, np.float32), np.zeros(3, np.float32)) for i in range(n)}
    if rows:
        A = np.array(rows) * np.array(wts)[:, None]
        A = np.vstack([A, np.ones((1, n)) * 1e-3])                 # gauge: the offsets sum to zero
        for c in range(3):
            y = np.append(np.array([r[c] for r in rhs]) * np.array(wts), 0.0)
            o = np.linalg.lstsq(A, y, rcond=None)[0]
            for i in range(n):
                gains[i][1][c] = -o[i]                              # a tile's picture is moved by minus its offset to reach the common level
        print("  tile offsets applied:", {tiles[i][0][:22]: np.round(gains[i][1], 1).tolist() for i in range(n)})
    return gains


def render(tiles, bounds, size, zone, gains, band=256, fallback=None):
    out = np.zeros((size, size, 3), np.uint8)
    have = np.zeros((size, size), bool)
    for r0 in range(0, size, band):
        r1 = min(size, r0 + band)
        LON, LAT = grid(bounds, size, r0, r1)
        EN = {}
        acc = np.zeros(LON.shape + (3,), np.float32); wsum = np.zeros(LON.shape, np.float32)
        for i, (name, t) in enumerate(tiles):
            z = zone_of(name)
            if z not in EN:
                EN[z] = utm_forward(LON, LAT, z)
            c, w = sample(t, *EN[z])
            c = c * gains[i][0] + gains[i][1]
            acc += c * w[..., None]; wsum += w
        ok = wsum > 0
        have[r0:r1] = ok
        out[r0:r1][ok] = np.clip(acc[ok] / wsum[ok][:, None], 0, 255).astype(np.uint8)
    missing = int((~have).sum())
    if missing:
        print("  %.2f%% of the ring has no tile" % (100.0 * missing / (size * size)), end="")
        if fallback is not None:
            # that part from the picture the ring had (the service's latest), matched to the new one over the band along the gap's border
            from itertools import product
            near = np.zeros_like(have)
            for dy, dx in product(range(-60, 61, 12), range(-60, 61, 12)):
                near |= np.roll(np.roll(have, dy, 0), dx, 1)
            near &= ~have
            ring = have & np.roll(near, 0, 0)
            band = np.zeros_like(have)
            for dy, dx in product(range(-80, 81, 8), range(-80, 81, 8)):
                band |= np.roll(np.roll(~have, dy, 0), dx, 1)
            band &= have
            fb = np.asarray(fallback.convert("RGB"), np.float32)
            a, b = out[band].astype(np.float32), fb[band]
            g = a.std(0) / np.maximum(b.std(0), 1e-3); o = a.mean(0) - b.mean(0) * g
            out[~have] = np.clip(fb[~have] * g + o, 0, 255).astype(np.uint8)
            print(": filled from the previous picture, matched (gain %s)" % np.round(g, 2), end="")
        print()
    return out


def main():
    argv = sys.argv[1:]
    flags = {}
    for k in ("--label", "--only"):
        if k in argv:
            i = argv.index(k); flags[k] = argv[i + 1]; del argv[i:i + 2]
    restore = "--restore" in argv
    no_levels = "--no-levels" in argv
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        print(__doc__); return 2
    site = os.path.join(HERE, "cache", "sites", args[0])
    if restore:
        for n in ("ring0", "ringF"):
            if os.path.exists("%s/%s_pre_naip.jpg" % (site, n)):
                shutil.copy("%s/%s_pre_naip.jpg" % (site, n), "%s/%s.jpg" % (site, n)); print("restored", n)
        return 0
    if len(args) < 2:
        print(__doc__); return 2
    zone = None
    src = args[1]
    tmp = tempfile.mkdtemp(prefix="naip-")
    try:
        only = flags.get("--only", "n_")           # a directory may hold other sites' tiles: --only names a prefix
        rj = json.load(open(site + "/ring.json"))
        box = rj["rings"][0]["bounds"]                # west south east north: the tiles wanted are those that overlap it
        cands = [(f, None) for f in sorted(glob.glob(os.path.join(src, only + "*.tif")))]
        cands += [(z, m) for z in sorted(glob.glob(os.path.join(src, only + "*.ZIP")) + glob.glob(os.path.join(src, only + "*.zip")))
                  for m in [None]]
        found = []                                     # (path of a .tif, year), the overlapping ones only
        for f, _ in cands:
            if f.lower().endswith(".tif"):
                paths = [f]
            else:
                with zipfile.ZipFile(f) as zf:
                    mem = [m for m in zf.namelist() if m.lower().endswith(".tif")]
                    if not mem or not re.search(r"_(\d\d)_\d+_(\d{8})", os.path.basename(f)):
                        continue
                    # judge by the name's quad and the extent in the header, which needs the .tif out of the zip: only for the right region
                    zone = zone_of(os.path.basename(f))
                    paths = []
                    for m in mem:
                        zf.extract(m, tmp); paths.append(os.path.join(tmp, m))
            for t in paths:
                ext, zone, year = header(t)
                cx = [utm_forward(lo, la, zone) for lo in (box[0], box[2]) for la in (box[1], box[3])]
                e0, e1 = min(c[0] for c in cx), max(c[0] for c in cx)
                n0, n1 = min(c[1] for c in cx), max(c[1] for c in cx)
                if ext[0] < e1 and ext[2] > e0 and ext[1] < n1 and ext[3] > n0:
                    found.append((t, year))
                elif t.startswith(tmp):
                    os.remove(t)                      # not wanted: free the space
        if not found:
            print("no NAIP tile in %s overlaps %s's ring 0 box" % (src, args[0])); return 1
        newest = max(y for _, y in found)
        older = sorted(set(y for _, y in found) - {newest})
        if older:
            print("  tiles of %s also overlap; using the newest survey, %d (%d tile(s))" % (older, newest, sum(1 for _, y in found if y == newest)))
        tifs = [t for t, y in found if y == newest]
        tiles = []
        for f in tifs:
            print("reading", os.path.basename(f), flush=True)
            tiles.append((os.path.basename(f), load_tile(f)))
        dates = sorted(set(re.search(r"_(\d{8})\.", n).group(1) for n, _ in tiles if re.search(r"_(\d{8})\.", n)))
        label = flags.get("--label") or ("naip-" + "+".join(d[:4] + "-" + d[4:6] + "-" + d[6:] for d in dates))
        gains = None
        parent_file, parent_bounds = os.path.join(site, rj["rings"][1]["file"]), rj["rings"][1]["bounds"]
        for name, bounds, size in (("ring0", rj["rings"][0]["bounds"], 8192), ("ringF", rj["fine"]["bounds"], 8192)):
            cur = "%s/%s.jpg" % (site, name)
            if os.path.exists(cur) and not os.path.exists("%s/%s_pre_naip.jpg" % (site, name)):
                shutil.copy(cur, "%s/%s_pre_naip.jpg" % (site, name))
            print("rendering", name, flush=True)
            if gains is None:                  # from ring 0's wide overlap, kept for the fine ring (its own overlap is runway, not terrain)
                gains = match_gains(tiles, bounds, size, zone)
            pre = "%s/%s_pre_naip.jpg" % (site, name)
            img = render(tiles, bounds, size, zone, gains, fallback=Image.open(pre) if os.path.exists(pre) else None)
            # The picture's colours are made to meet its surroundings, as fetch_assets.prepare_site does for the rings it fetches: ring 0 is matched to
            # ring 1 (Sentinel-2, 10 m, +-40 km) in mean and spread over its area, then in large-scale colour, and the fine ring to the matched ring 0.
            # Without this the airfield was a bright square in a darker landscape (2006's hazy flights against the 2016 Sentinel colours).
            if "--no-match" not in sys.argv:
                sys.path.insert(0, HERE)
                import fetch_assets as FA
                parent = Image.open(parent_file) if parent_file else None
                if parent is not None:
                    img = np.asarray(FA.match_colours(Image.fromarray(img), bounds, parent, parent_bounds))
                    print("  colours matched to %s" % os.path.basename(parent_file))
            if name == "ring0":
                parent_file, parent_bounds = cur + ".matched.tmp.jpg", bounds         # the fine ring follows the matched ring 0
                Image.fromarray(img).save(parent_file, quality=95, format="JPEG")
            Image.fromarray(img).save(cur, quality=93, subsampling=0); print("wrote", cur, flush=True)
        tmp0 = os.path.join(site, "ring0.jpg.matched.tmp.jpg")
        if os.path.exists(tmp0):
            os.remove(tmp0)
        rj["rings"][0]["source"] = label; rj["fine"]["source"] = label
        json.dump(rj, open(site + "/ring.json", "w"), indent=1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
