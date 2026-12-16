#!/usr/bin/env python3
"""Aerial imagery for a portview site from a Flight Simulator X photoreal add-on (resampled BGL files).

    # 1. decode each BGL (Windows utility bgldec.exe by Sean Isom, runs under Wine; plain BMP mode, one folder per file)
    wine bgldec.exe SEZ_West41_FSXSX.bgl BMP 'Z:\\path\\out\\SEZ_West41_FSXSX'
    # 2. build the site's rings from the decoded tiles
    python3 portview/msfs_bgl.py --site edw --tiles out [--keep 1.0]
    python3 portview/msfs_bgl.py --site edw --restore        (the Sentinel-2 images back)

Needs numpy, Pillow and OpenCV; portview itself does not.

WHAT THE DECODED FILES ARE.  FSX's terrain engine uses a lat/lon quadtree (QMID).  At level L the world is 3*2^(L-2) tiles
wide and 2*2^(L-2) tall, tile (u, v) is 256 x 256 pixels, u counts east from 180 W and v south from 90 N, so a tile is
360/3/2^(L-2) degrees wide and 180/2/2^(L-2) high.  bgldec names each tile PHOTO-L-u-v-<months>.bmp.  Level 17 is
0.0036621 x 0.0027466 degrees a tile: 1.3 m a pixel at Edwards.  No registration against other imagery is needed, the
position is in the name (the add-on's own georeferencing is trusted; a mismatch with the airfield shows as a runway
displaced from apt.dat's thresholds, which the caller should look at).

OUTPUT in the git-ignored cache for SITE, as msfs_cgl.py's: ring0.jpg (+-4 km, 8192 px) and ringF.jpg (+-1.5 km) from the
finest tiles, blended into the Sentinel-2 base with a feathered edge and the mean colour difference removed over the
covered part; ring.json gets 'fine' and ring 0's source named; the originals are kept as ring0_s2.jpg, ring.json.s2.
The add-on's licence terms are not stated: the images stay in the cache and are not committed.
"""
import argparse
import glob
import json
import math
import os
import re
import shutil
import sys

import numpy as np
from PIL import Image

try:
    import cv2
except ImportError:
    sys.exit("msfs_bgl: needs OpenCV: pip install opencv-python")

Image.MAX_IMAGE_PIXELS = None
HERE = os.path.dirname(os.path.abspath(__file__))
SITES = os.path.join(HERE, "cache", "sites")
LEVEL = 17
RING0_PX, FINE_HALF_KM, FINE_PX = 8192, 1.5, 4096
NODATA_PX = 400                # an all-black block of at least this many pixels is a hole in the imagery, not shadow


def log(*a):
    print("msfs_bgl:", *a, flush=True)


def tile_index(root, level):
    ix = {}
    for f in glob.glob(os.path.join(root, "**", "PHOTO-%d-*.bmp" % level), recursive=True):
        m = re.match(r"PHOTO-%d-(\d+)-(\d+)-" % level, os.path.basename(f))
        if m:
            ix[(int(m[1]), int(m[2]))] = f
    return ix


def mosaic(ix, level, bounds):
    """The tiles covering bounds (lon0, lat0, lon1, lat1), as an RGB array plus a coverage mask, and the mosaic's
    (u0, v0) and the degrees per pixel."""
    W, H = 3 * 2 ** (level - 2), 2 * 2 ** (level - 2)
    u0 = int(math.floor((bounds[0] + 180) / 360 * W)) - 1
    u1 = int(math.floor((bounds[2] + 180) / 360 * W)) + 1
    v0 = int(math.floor((90 - bounds[3]) / 180 * H)) - 1
    v1 = int(math.floor((90 - bounds[1]) / 180 * H)) + 1
    M = np.zeros(((v1 - v0 + 1) * 256, (u1 - u0 + 1) * 256, 3), np.uint8)
    K = np.zeros(M.shape[:2], np.uint8)
    for u in range(u0, u1 + 1):
        for v in range(v0, v1 + 1):
            f = ix.get((u, v))
            if f is None:
                continue
            a = np.array(Image.open(f).convert("RGB"))
            y, x = (v - v0) * 256, (u - u0) * 256
            M[y:y + 256, x:x + 256] = a
            K[y:y + 256, x:x + 256] = 255
    # Holes: the resampled imagery has no-data areas (where two photo flights meet or a flight ends) stored as pure black, which the
    # decoder cannot tell from data.  Real pixels are never exactly (0,0,0) in a block this large (NODATA_PX), so such blocks are
    # taken out of the coverage and the lower-resolution base shows through, feathered, in build_ring().
    z = (M.max(2) == 0).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(z)
    big = np.isin(lab, [i for i in range(1, n) if st[i, 4] >= NODATA_PX]).astype(np.uint8)
    big = cv2.dilate(big, np.ones((3, 3), np.uint8), iterations=3)
    K[big > 0] = 0
    return M, K, u0, v0, W, H


def build_ring(ix, bounds, N, base_path, base_bounds, out_path, keep, strip=512):
    S = np.array(Image.open(base_path).convert("RGB"))
    M, K, u0, v0, W, H = mosaic(ix, LEVEL, bounds)
    lons = bounds[0] + (np.arange(N) + 0.5) / N * (bounds[2] - bounds[0])
    lats = bounds[3] - (np.arange(N) + 0.5) / N * (bounds[3] - bounds[1])
    sx = ((lons - base_bounds[0]) / (base_bounds[2] - base_bounds[0]) * S.shape[1] - 0.5).astype(np.float32)
    sy = ((base_bounds[3] - lats) / (base_bounds[3] - base_bounds[1]) * S.shape[0] - 0.5).astype(np.float32)
    mx = (((lons + 180) / 360 * W - u0) * 256 - 0.5).astype(np.float32)
    my = (((90 - lats) / 180 * H - v0) * 256 - 0.5).astype(np.float32)
    base = np.zeros((N, N, 3), np.uint8)
    rgb = np.zeros((N, N, 3), np.uint8)
    cov = np.zeros((N, N), np.float32)
    for r in range(0, N, strip):
        r1 = min(N, r + strip)
        base[r:r1] = cv2.remap(S, np.tile(sx[None, :], (r1 - r, 1)), np.tile(sy[r:r1, None], (1, N)),
                               cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        MX = np.tile(mx[None, :], (r1 - r, 1)); MY = np.tile(my[r:r1, None], (1, N))
        rgb[r:r1] = cv2.remap(M, MX, MY, cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        cov[r:r1] = cv2.remap(K, MX, MY, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0).astype(np.float32) / 255
    inside = cov > 0.99
    off = np.zeros(3, np.float32)
    if inside.any() and keep:
        sm = cv2.resize(base, (N // 8, N // 8), interpolation=cv2.INTER_AREA).astype(np.float32)
        am = cv2.resize(rgb, (N // 8, N // 8), interpolation=cv2.INTER_AREA).astype(np.float32)
        cm = cv2.resize(inside.astype(np.uint8), (N // 8, N // 8), interpolation=cv2.INTER_NEAREST) > 0
        if cm.any():
            off = np.array([keep * float(sm[..., c][cm].mean() - am[..., c][cm].mean()) for c in range(3)], np.float32)
    # the base fills the holes: bring its brightness to the photo's (Edwards' Sentinel-2 ring 0 is over-exposed), per channel
    if inside.any():
        g = np.array([float(rgb[..., c][inside].mean()) / max(1.0, float(base[..., c][inside].mean())) for c in range(3)], np.float32)
        base = np.clip(base.astype(np.float32) * g, 0, 255).astype(np.uint8)
        log("%s: base brightness gain %s" % (os.path.basename(out_path), np.round(g, 2)))
    else:
        g = None
    log("%s: tiles cover %.1f%% of the ring; colour shift %s" % (os.path.basename(out_path), 100 * inside.mean(), np.round(off, 1)))
    k = cv2.erode(inside.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=max(2, N // 1024))
    al = cv2.GaussianBlur(k.astype(np.float32), (0, 0), max(3, N / 340.0))[..., None]
    res = np.clip(rgb.astype(np.float32) * al + base.astype(np.float32) * (1 - al) + off * al, 0, 255)
    Image.fromarray(res.astype(np.uint8)).save(out_path, quality=93, subsampling=0)
    return g


def tone_rings(d, rj, g, full_km=60.0, fade_km=500.0):
    """Bring the Sentinel-2 rings 1-3 (kept as ringN_s2.jpg) to the photograph's brightness near the site and let the gain fade to 1
    with distance: g (per channel) out to full_km from the site, then a smoothstep to 1 at fade_km.  The same function of the
    distance on every ring, so the rings agree where they meet.  (Edwards' Sentinel-2 is far too bright over the desert and dry
    lake: gain about 0.65.)"""
    lat0, lon0 = rj["lat"], rj["lon"]
    g = np.full(3, float(np.mean(g)), np.float32)          # one gain for all three channels: per-channel ones tinted the clipped lake bed
    for k in (1, 2, 3):
        src = os.path.join(d, "ring%d_s2.jpg" % k)
        cur = os.path.join(d, "ring%d.jpg" % k)
        if not os.path.exists(src):
            shutil.copyfile(cur, src)
        a = np.array(Image.open(src).convert("RGB")).astype(np.float32)
        h, w = a.shape[:2]
        b = rj["rings"][k]["bounds"]
        lon = b[0] + (np.arange(w) + 0.5) / w * (b[2] - b[0])
        lat = b[3] - (np.arange(h) + 0.5) / h * (b[3] - b[1])
        dx = (lon - lon0) * 111.320 * math.cos(math.radians(lat0))
        dy = (lat - lat0) * 110.574
        r = np.hypot(dx[None, :], dy[:, None])
        t = np.clip((r - full_km) / (fade_km - full_km), 0.0, 1.0)
        f = 1.0 - t * t * (3.0 - 2.0 * t)
        for c in range(3):
            a[..., c] *= 1.0 + (g[c] - 1.0) * f
        Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).save(cur, quality=93, subsampling=0)
        log("ring%d.jpg toned (gain %s at the site, 1.0 beyond %g km)" % (k, np.round(g, 2), fade_km))


def restore(d):
    done = False
    for name in ("ring0", "ring1", "ring2", "ring3"):
        s2 = os.path.join(d, name + "_s2.jpg")
        if os.path.exists(s2):
            shutil.copyfile(s2, os.path.join(d, name + ".jpg")); done = True
    if os.path.exists(os.path.join(d, "ring.json.s2")):
        shutil.copyfile(os.path.join(d, "ring.json.s2"), os.path.join(d, "ring.json")); done = True
    if os.path.exists(os.path.join(d, "ringF.jpg")):
        os.remove(os.path.join(d, "ringF.jpg"))
    log("restored" if done else "nothing to restore")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--site", required=True)
    ap.add_argument("--tiles", help="the folder holding bgldec's output (searched recursively)")
    ap.add_argument("--keep", type=float, default=1.0, help="fraction of the mean colour difference to remove (default 1.0)")
    ap.add_argument("--tone", type=int, default=1, help="1 (default): bring rings 1-3 to the photograph's brightness near the site, fading with distance; 0: leave them")
    ap.add_argument("--restore", action="store_true")
    args = ap.parse_args()
    d = os.path.join(SITES, args.site)
    if not os.path.exists(os.path.join(d, "ring.json")):
        sys.exit("msfs_bgl: no cache/sites/%s (run portview/fetch_assets.py --sites %s first)" % (args.site, args.site))
    if args.restore:
        return restore(d)
    if not args.tiles:
        sys.exit("msfs_bgl: give --tiles DIR (or --restore)")
    for name in ("ring0",):
        s2 = os.path.join(d, name + "_s2.jpg")
        if not os.path.exists(s2):
            shutil.copyfile(os.path.join(d, name + ".jpg"), s2)
    if not os.path.exists(os.path.join(d, "ring.json.s2")):
        shutil.copyfile(os.path.join(d, "ring.json"), os.path.join(d, "ring.json.s2"))
    rj = json.load(open(os.path.join(d, "ring.json.s2")))
    cur = json.load(open(os.path.join(d, "ring.json")))
    for key in ("heights", "patches"):                      # what was added to the site after the Sentinel-2 set (terrain heights)
        if key in cur and key not in rj:
            rj[key] = cur[key]
    ix = tile_index(args.tiles, LEVEL)
    log("%d tiles at level %d" % (len(ix), LEVEL))
    b0 = rj["rings"][0]["bounds"]
    lat, lon = rj["lat"], rj["lon"]
    dl = FINE_HALF_KM / 110.574
    dn = FINE_HALF_KM / (111.320 * math.cos(math.radians(lat)))
    bf = [lon - dn, lat - dl, lon + dn, lat + dl]
    base0 = os.path.join(d, "ring0_s2.jpg")
    build_ring(ix, bf, FINE_PX, base0, b0, os.path.join(d, "ringF.jpg"), args.keep)
    g = build_ring(ix, b0, RING0_PX, base0, b0, os.path.join(d, "ring0.jpg"), args.keep)
    if args.tone and g is not None:
        tone_rings(d, rj, g)
    rj["rings"][0]["source"] = "fsx-bgl+s2"
    rj["fine"] = {"file": "ringF.jpg", "bounds": bf, "half_km": FINE_HALF_KM, "source": "fsx-bgl"}
    json.dump(rj, open(os.path.join(d, "ring.json"), "w"), indent=1)
    log("done")


if __name__ == "__main__":
    main()
