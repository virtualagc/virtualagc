#!/usr/bin/env python3
"""Edwards ring 0 and the fine ring from the USGS/USDA NAIP survey of 2005-06-05 (1 m, before runway 23R and the 2008-9 rebuilding).

    python3 portview/naip_edw.py DIR_WITH_THE_ZIPS_OR_TIFS [--site DIR] [--restore]

The six quarter-quads n_3411701_ne, n_3411701_se, n_3411702_nw, n_3411702_sw, n_3411709_ne and n_3411710_nw (..._11_1_20050605) come from
USGS EarthExplorer (NAIP, "full resolution"); NAIP is a US government work, no restrictions.  They are UTM 11N NAD83 GeoTIFFs.
Each ring pixel (lon, lat linear, as portview's rings are) is projected to UTM and sampled cubically.  Two corrections, both measured
once against a photoreal flight-simulator mosaic of the same ground (not needed to rebuild; only their results are kept here):
  SHIFT_M   the NAIP lies 1.66 m west and 0.78 m south of that mosaic, which agrees with the surveyed runway centreline to about
            1.5 m; NAIP is specified only to +-5 m and measured 4 m off.
  LUT       NAIP 2005 has a green cast; a per-channel histogram match to that mosaic gives desert colours.
The previous ring0.jpg / ringF.jpg are kept as ring0_pre_naip.jpg / ringF_pre_naip.jpg (--restore puts them back)."""
import sys, os, glob, json, math, zipfile, tempfile, shutil
import numpy as np, cv2
from PIL import Image
Image.MAX_IMAGE_PIXELS = None

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(HERE, "cache", "sites", "edw")
SHIFT_M = (-1.66, 0.78)                    # east, south (metres) applied to the NAIP picture
LUT = [                                    # per channel, B then G then R (OpenCV's order), 256 entries each
    [0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,1,1,2,3,4,5,6,7,9,11,13,15,18,20,23,26,30,33,36,40,43,46,49,52,55,58,61,64,67,69,72,75,78,80,83,85,87,90,92,94,96,97,99,101,102,104,105,106,107,109,110,111,112,113,114,116,117,118,119,120,121,122,123,123,124,125,126,128,129,129,130,131,132,132,133,134,135,136,137,138,138,139,139,140,141,142,143,144,145,146,147,147,148,148,148,148,149,149,150,151,152,153,153,154,155,155,156,156,156,156,156,157,157,157,158,159,160,161,162,162,163,163,163,163,164,164,165,165,166,168,169,170,171,171,172,172,173,174,175,176,179,180,181,186,189,192,200,211,226,232,234,236,237,237,237,237,237,238,238,238,238,239,239,240,241,242,244,244,245,245,246,247,248,250,252,253,254,255,255,255,255,255,255,255,255,255,255,255,255,255,255,255,255,255,255,255],
    [0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,1,1,1,1,2,3,5,6,7,8,9,9,10,11,12,13,14,15,17,18,19,21,22,23,24,26,27,29,30,31,33,35,36,38,40,41,43,45,47,49,51,54,56,58,60,63,65,68,70,72,75,77,79,81,83,85,87,89,91,93,95,96,98,100,101,103,104,106,107,109,111,112,114,115,116,118,119,121,122,123,125,126,127,129,130,131,132,133,134,135,136,137,138,139,140,142,143,144,145,147,148,149,150,151,152,153,155,156,156,157,158,160,161,162,163,164,164,164,165,166,167,169,170,171,172,172,172,172,173,174,176,178,179,180,180,180,181,183,186,188,189,189,189,190,191,194,196,197,198,199,204,207,220,234,238,239,239,240,242,244,245,246,246,247,249,253,254,255,255,255,255,255,255,255,255,255,255,255,255,255,255,255,255,255],
    [0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,1,1,2,2,3,3,4,4,5,6,6,7,8,9,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,23,24,25,26,27,28,29,30,31,32,34,35,36,38,39,40,41,43,45,47,49,50,52,54,56,58,59,61,63,65,67,69,71,73,75,77,79,81,83,85,87,89,90,92,94,96,98,99,101,103,104,106,108,110,111,113,115,116,118,120,121,123,124,126,128,129,131,132,134,135,137,139,140,142,143,145,146,148,149,150,151,153,154,155,156,157,158,159,159,160,161,162,163,164,164,165,165,166,167,168,168,169,170,170,171,171,171,171,172,172,172,172,172,173,173,174,175,176,177,178,179,179,179,180,180,180,181,182,184,186,187,188,189,189,190,191,193,195,197,197,199,202,204,207,209,214,222,235,241,245,245,246,247,248,249,250,251,253,254,255,255,255,255,255,255,255,255,255,255,255,255,255,255,255,255,255,255,255,255,255],
]

A_, F_ = 6378137.0, 1 / 298.257222101      # GRS80 (NAD83)
K0, FE, LON0 = 0.9996, 500000.0, math.radians(-117.0)       # UTM zone 11


def utm_forward(lon_deg, lat_deg):
    """Krueger series, lon/lat degrees -> UTM 11N easting, northing (m)."""
    n = F_ / (2 - F_)
    A = A_ / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64)
    al = [n / 2 - 2 * n ** 2 / 3 + 5 * n ** 3 / 16, 13 * n ** 2 / 48 - 3 * n ** 3 / 5, 61 * n ** 3 / 240]
    phi, dl = np.radians(lat_deg), np.radians(lon_deg) - LON0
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


def render(tiles, bounds, size):
    """The ring image (RGB): size x size over bounds (west south east north), the NAIP picture shifted by SHIFT_M."""
    w = h = size
    lon = bounds[0] + (np.arange(w) + 0.5) / w * (bounds[2] - bounds[0])
    lat = bounds[3] - (np.arange(h) + 0.5) / h * (bounds[3] - bounds[1])
    LON, LAT = np.meshgrid(lon, lat)
    E, N = utm_forward(LON, LAT)
    E = E - SHIFT_M[0]; N = N + SHIFT_M[1]               # where, in the NAIP, the shifted picture's pixel came from
    out = np.zeros((h, w, 3), np.uint8); have = np.zeros((h, w), bool)
    for name, (img, (X0, Y0), (sx, sy)) in tiles:
        mx = ((E - X0) / sx - 0.5).astype(np.float32); my = ((Y0 - N) / sy - 0.5).astype(np.float32)
        inside = (mx > 2) & (my > 2) & (mx < img.shape[1] - 3) & (my < img.shape[0] - 3)
        if not inside.any():
            continue
        samp = cv2.remap(img, mx, my, cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        ok = inside & (samp.sum(2) > 6) & ~have          # pure black is no data
        out[ok] = samp[ok]; have |= ok
    if not have.all():
        print("  warning: %.2f%% of the ring has no NAIP" % (100.0 * (1 - have.mean())))
    lut = np.array(LUT, np.uint8)
    return np.stack([lut[2 - c][out[..., c]] for c in range(3)], -1)    # RGB in, RGB out; LUT rows are B, G, R


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    site = SITE
    if "--site" in sys.argv:
        site = sys.argv[sys.argv.index("--site") + 1]; args = [a for a in args if a != site]
    if "--restore" in sys.argv:
        for n in ("ring0", "ringF"):
            if os.path.exists("%s/%s_pre_naip.jpg" % (site, n)):
                shutil.copy("%s/%s_pre_naip.jpg" % (site, n), "%s/%s.jpg" % (site, n)); print("restored", n)
        return 0
    if not args:
        print(__doc__); return 2
    src = args[0]
    tmp = tempfile.mkdtemp(prefix="naip-")
    try:
        tifs = sorted(glob.glob(os.path.join(src, "*.tif")))
        for z in sorted(glob.glob(os.path.join(src, "n_3411*.ZIP")) + glob.glob(os.path.join(src, "n_3411*.zip"))):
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
        rj = json.load(open(site + "/ring.json"))
        for name, bounds, size in (("ring0", rj["rings"][0]["bounds"], 8192), ("ringF", rj["fine"]["bounds"], 4096)):
            img = render(tiles, bounds, size)
            cur = "%s/%s.jpg" % (site, name)
            if os.path.exists(cur) and not os.path.exists("%s/%s_pre_naip.jpg" % (site, name)):
                shutil.copy(cur, "%s/%s_pre_naip.jpg" % (site, name))
            cv2.imwrite(cur, img[..., ::-1], [cv2.IMWRITE_JPEG_QUALITY, 93]); print("wrote", cur, flush=True)
        rj["rings"][0]["source"] = "naip-2005-06-05"; rj["fine"]["source"] = "naip-2005-06-05"
        json.dump(rj, open(site + "/ring.json", "w"), indent=1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
