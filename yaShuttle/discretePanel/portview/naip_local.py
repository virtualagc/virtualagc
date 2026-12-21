#!/usr/bin/env python3
"""A site's ring 0 and fine ring from locally downloaded NAIP quarter-quad GeoTIFFs (an older survey than the service's latest).

    python3 portview/naip_local.py SITE DIR_WITH_THE_ZIPS_OR_TIFS [--zone 18] [--only n_34076] [--label naip-2006] [--no-levels] [--restore]

SITE is a key of cache/sites (nkt, ...).  The tiles come from USGS EarthExplorer (NAIP, "full resolution", n_<quad>_<ne|nw|se|sw>_<zone>_<res>_<date>);
NAIP is a US government work, no restrictions.  They are UTM NAD83 GeoTIFFs (--zone, default 18).  Each ring pixel (lon, lat linear, as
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


def match_gains(tiles, bounds, size, zone):
    """Per tile (name order) a per-channel (gain, offset) that matches its overlaps with the others to the tile that is easternmost,
    chained: each tile is matched to the next one east (by origin easting) over their common area, sampled on a coarse grid."""
    LON, LAT = grid(bounds, 1024, 0, 1024)
    E, N = utm_forward(LON, LAT, zone)
    samp = [sample(t[1], E, N) for t in tiles]
    order = sorted(range(len(tiles)), key=lambda i: tiles[i][1][1][0])      # by origin easting, west to east
    gains = {i: (np.ones(3, np.float32), np.zeros(3, np.float32)) for i in range(len(tiles))}
    for a, b in zip(order[:-1], order[1:]):
        both = (samp[a][1] > 0.05) & (samp[b][1] > 0.05)
        if both.sum() < 5000:
            print("  %s and %s barely overlap in the ring: not colour-matched" % (tiles[a][0], tiles[b][0]))
            continue
        ca = samp[a][0][both] * gains[a][0] + gains[a][1]                    # a as already adjusted
        cb = samp[b][0][both]
        g = np.ones(3, np.float32)         # offset only: a gain fitted over a mostly dark overlap (forest, water) blows concrete out
        o = cb.mean(0) - ca.mean(0)
        ga, oa = gains[a]
        gains[a] = (ga * g, oa * g + o)
        print("  %s matched to %s over %d samples: gain %s offset %s" % (tiles[a][0], tiles[b][0], both.sum(),
                                                                       np.round(gains[a][0], 3), np.round(gains[a][1], 1)))
    return gains


def render(tiles, bounds, size, zone, gains, band=256, fallback=None):
    out = np.zeros((size, size, 3), np.uint8)
    have = np.zeros((size, size), bool)
    for r0 in range(0, size, band):
        r1 = min(size, r0 + band)
        LON, LAT = grid(bounds, size, r0, r1)
        E, N = utm_forward(LON, LAT, zone)
        acc = np.zeros(E.shape + (3,), np.float32); wsum = np.zeros(E.shape, np.float32)
        for i, (name, t) in enumerate(tiles):
            c, w = sample(t, E, N)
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
    for k in ("--zone", "--label", "--only"):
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
    zone = int(flags.get("--zone", 18))
    src = args[1]
    tmp = tempfile.mkdtemp(prefix="naip-")
    try:
        only = flags.get("--only", "n_")           # a directory may hold other sites' tiles (Edwards': n_3411..., zone 11): name a prefix
        tifs = sorted(glob.glob(os.path.join(src, only + "*.tif")))
        for z in sorted(glob.glob(os.path.join(src, only + "*.ZIP")) + glob.glob(os.path.join(src, only + "*.zip"))):
            with zipfile.ZipFile(z) as zf:
                for m in zf.namelist():
                    if m.lower().endswith(".tif"):
                        zf.extract(m, tmp); tifs.append(os.path.join(tmp, m))
        if not tifs:
            print("no NAIP .tif or .ZIP files in", src); return 1
        tiles = []
        for f in tifs:
            print("reading", os.path.basename(f), flush=True)
            tiles.append((os.path.basename(f), load_tile(f)))
        dates = sorted(set(re.search(r"_(\d{8})\.", n).group(1) for n, _ in tiles if re.search(r"_(\d{8})\.", n)))
        label = flags.get("--label") or ("naip-" + "+".join(d[:4] + "-" + d[4:6] + "-" + d[6:] for d in dates))
        rj = json.load(open(site + "/ring.json"))
        levels = gains = None
        for name, bounds, size in (("ring0", rj["rings"][0]["bounds"], 8192), ("ringF", rj["fine"]["bounds"], 8192)):
            cur = "%s/%s.jpg" % (site, name)
            if os.path.exists(cur) and not os.path.exists("%s/%s_pre_naip.jpg" % (site, name)):
                shutil.copy(cur, "%s/%s_pre_naip.jpg" % (site, name))
            print("rendering", name, flush=True)
            if gains is None:                  # from ring 0's wide overlap, kept for the fine ring (its own overlap is runway, not terrain)
                gains = match_gains(tiles, bounds, size, zone)
            pre = "%s/%s_pre_naip.jpg" % (site, name)
            img = render(tiles, bounds, size, zone, gains, fallback=Image.open(pre) if os.path.exists(pre) else None)
            if levels is None and "--no-levels" not in sys.argv:
                # the 2006 flights are hazy (concrete at 255): stretch each channel from its 0.5 and 99.8 percentiles to the full range, from
                # ring 0 and then the same for the fine ring, so the two agree
                sub = img[::8, ::8].reshape(-1, 3)
                levels = (np.percentile(sub, 0.5, axis=0), np.percentile(sub, 99.8, axis=0))
                print("  levels: low %s high %s" % (np.round(levels[0]), np.round(levels[1])))
            if levels is not None:
                img = np.clip((img.astype(np.float32) - levels[0]) / (levels[1] - levels[0]) * 255.0, 0, 255).astype(np.uint8)
            Image.fromarray(img).save(cur, quality=93, subsampling=0); print("wrote", cur, flush=True)
        rj["rings"][0]["source"] = label; rj["fine"]["source"] = label
        json.dump(rj, open(site + "/ring.json", "w"), indent=1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
