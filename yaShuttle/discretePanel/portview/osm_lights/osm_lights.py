#!/usr/bin/env python3
"""Night lights for a landing site from OpenStreetMap, carrying NASA Black Marble's brightness.  (c) OpenStreetMap contributors, ODbL: the pictures this
makes are produced works and carry that credit.  Not flight software.

    osm_lights.py SITE --lat DEG --lon DEG --pbf FILE.osm.pbf [--near-km 100 --near-px-m 20] [--far-km 300 --far-px-m 60]

reads the roads, land use and street lamps in the far box round (lat, lon) from a Geofabrik extract (needs the osmium module) and the Black Marble 500 m tile
(portview/cache/nightlights500/, fetch_assets.py), and writes portview/cache/sites/SITE/lights.png (the near box), lights_far.png (the far one, three times
coarser: the same number of pixels, so the two sit in one array texture) and lights.json (both boxes, degrees), which portview.py loads with the site's rings.
--far-km 0 makes the near picture only.

HOW THE PICTURE IS MADE.  Black Marble says HOW MUCH light there is (a 463 m pixel is a box and blurry); OpenStreetMap says WHERE it is.  Every road, class by class
and WHATEVER its 'lit' tag says (the tags are patchy), every lamp and the built-up land get a weight.  In each 500 m neighbourhood the weights are divided by their
mean and multiplied by Black Marble's radiance there, so the neighbourhood carries Black Marble's light and puts it on the roads and houses; where Black Marble
sees no light there is none, however many roads.  Where it sees light but nothing is mapped (a launch complex, a plant) the light is broken up with fine noise,
so that it does not show as a square of Black Marble's pixels."""
import argparse
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

Image.MAX_IMAGE_PIXELS = None
HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "..", "cache")
HW = {"motorway": (1.0, 3), "trunk": (0.9, 3), "primary": (0.8, 2), "secondary": (0.65, 2), "tertiary": (0.55, 2), "unclassified": (0.4, 1),
      "residential": (0.45, 1), "living_street": (0.35, 1), "service": (0.25, 1), "motorway_link": (0.7, 2), "trunk_link": (0.7, 2),
      "primary_link": (0.6, 1), "secondary_link": (0.5, 1), "tertiary_link": (0.45, 1)}
LU = {"commercial": 0.45, "retail": 0.45, "industrial": 0.4, "residential": 0.22}
LIT_YES, LIT_NO = 1.5, 0.35          # a road marked lit lights up a little more, one marked unlit a little less; none is switched off by a tag


def extract(pbf, S, W, N, E):
    """[(kind, tags, [(lon, lat)...])] in the box: kind 'way' or 'lamp'.  PBF is one file or a list (adjacent regions' extracts: a way or lamp
    that two of them hold, as the ways crossing a border are, is kept once)."""
    import osmium
    out = []
    seen = set()
    if isinstance(pbf, str):
        pbf = [pbf]

    class H(osmium.SimpleHandler):
        def node(self, n):
            if n.tags.get("highway") == "street_lamp" and n.location.valid() and W <= n.location.lon <= E and S <= n.location.lat <= N:
                if ("n", n.id) in seen:
                    return
                seen.add(("n", n.id))
                out.append(("lamp", {}, [(n.location.lon, n.location.lat)]))

        def way(self, w):
            t = w.tags
            if not (t.get("highway") in HW or t.get("landuse") in LU):
                return
            try:
                g = [(n.lon, n.lat) for n in w.nodes if n.location.valid()]
            except osmium.InvalidLocationError:
                return
            if g and any(W <= x <= E and S <= y <= N for x, y in g):
                if ("w", w.id) in seen:
                    return
                seen.add(("w", w.id))
                out.append(("way", {k: t[k] for k in ("highway", "landuse", "lit") if k in t}, g))
    for f in pbf:
        H().apply_file(f, locations=True, idx="flex_mem")
    return out


def blur(a, s):
    return np.asarray(Image.fromarray(np.clip(a * 255, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(s)), np.float32) / 255.0


def noise(h, w, cell, seed):
    """Value noise, one random value per `cell` pixels, smoothly interpolated, 0..1."""
    r = np.random.RandomState(seed)
    g = r.rand(h // cell + 3, w // cell + 3).astype(np.float32)
    im = Image.fromarray((g * 255).astype(np.uint8)).resize(((w // cell + 3) * cell, (h // cell + 3) * cell), Image.BICUBIC)
    return (np.asarray(im, np.float32) / 255.0)[:h, :w]


def box_of(lat, lon, size_km):
    dlat = size_km / 2.0 / 111.32
    dlon = size_km / 2.0 / (111.32 * math.cos(math.radians(lat)))
    return lat - dlat, lat + dlat, lon - dlon, lon + dlon                        # S, N, W, E


def black_marble(W, S, E, N, Wd, H):
    """NASA Black Marble 2016 over the box as an (Wd x H) greyscale picture: the 500 m tiles (90 degrees, 21600 pixels each) that the box touches, joined."""
    PX = 90.0 / 21600
    x0, x1, y0, y1 = (W + 180.0) / PX, (E + 180.0) / PX, (90.0 - N) / PX, (90.0 - S) / PX          # in the whole 86400 x 43200 map
    x0, y0, x1, y1 = int(math.floor(x0)) - 4, int(math.floor(y0)) - 4, int(math.ceil(x1)) + 4, int(math.ceil(y1)) + 4
    canvas = Image.new("L", (x1 - x0, y1 - y0), 0)
    for col in range(max(0, x0 // 21600), min(3, (x1 - 1) // 21600) + 1):
        for row in range(max(0, y0 // 21600), min(1, (y1 - 1) // 21600) + 1):
            path = os.path.join(CACHE, "nightlights500", "BlackMarble_2016_%s%d_gray.jpg" % ("ABCD"[col], row + 1))
            tile = Image.open(path).convert("L")
            cx0, cy0 = max(x0, col * 21600), max(y0, row * 21600)
            cx1, cy1 = min(x1, (col + 1) * 21600), min(y1, (row + 1) * 21600)
            canvas.paste(tile.crop((cx0 - col * 21600, cy0 - row * 21600, cx1 - col * 21600, cy1 - row * 21600)), (cx0 - x0, cy0 - y0))
            del tile
    # the box inside the margin, to this picture's size
    fx0, fy0 = (W + 180.0) / PX - x0, (90.0 - N) / PX - y0
    return canvas.resize((Wd, H), Image.BICUBIC, box=(fx0, fy0, fx0 + (E - W) / PX, fy0 + (N - S) / PX))


def render(site, lat, lon, size_km, px_m, items, name):
    """One picture of the box from the extracted elements -> the file `name` in the site's directory; returns its metadata."""
    S, N, W, E = box_of(lat, lon, size_km)
    d = px_m / 111320.0
    H, Wd = int(round((N - S) / d)), int(round((E - W) / d))
    print("%s %s: box lat %.4f..%.4f lon %.4f..%.4f, %d x %d px" % (site, name, S, N, W, E, Wd, H), flush=True)
    items = [(k, t, g) for k, t, g in items if any(W <= x <= E and S <= y <= N for x, y in g)]

    def xy(x, y):
        return ((x - W) / (E - W) * Wd, (N - y) / (N - S) * H)
    roads, area, lamps = [Image.new("L", (Wd, H), 0) for _ in range(3)]
    dr, da, dl = ImageDraw.Draw(roads), ImageDraw.Draw(area), ImageDraw.Draw(lamps)
    for kind, t, g in items:
        pts = [xy(x, y) for x, y in g]
        if kind == "lamp":
            x, y = pts[0]
            dl.ellipse((x - 1.2, y - 1.2, x + 1.2, y + 1.2), fill=255)
        elif t.get("landuse") in LU and len(pts) >= 3:
            da.polygon(pts, fill=int(255 * LU[t["landuse"]]))
        elif t.get("highway") in HW and len(pts) >= 2:
            wgt, wd = HW[t["highway"]]
            wgt *= LIT_YES if t.get("lit") in ("yes", "24/7", "automatic") else LIT_NO if t.get("lit") == "no" else 1.0
            dr.line(pts, fill=int(min(1.0, wgt) * 255), width=wd)
    r, a, la = (np.asarray(x, np.float32) / 255.0 for x in (roads, area, lamps))
    w = 0.9 * r + 0.6 * a + 1.0 * la
    w = 0.55 * blur(w, 1.0) + 0.45 * blur(w, 7.0)
    # Black Marble over the box, softened (its pixels are 463 m boxes)
    bm = black_marble(W, S, E, N, Wd, H)
    amp = np.asarray(bm.filter(ImageFilter.GaussianBlur(0.6 * 463.0 / px_m)), np.float32) / 255.0
    # the weights' mean over each 500 m neighbourhood
    k = max(3, int(round(500.0 / px_m)) | 1)
    mean = np.asarray(Image.fromarray(np.clip(w * 255, 0, 255).astype(np.uint8)).filter(ImageFilter.BoxBlur(k // 2)), np.float32) / 255.0
    mapped = np.clip((mean - 0.004) / 0.012, 0.0, 1.0)                       # 1 where something is mapped round here
    ratio = np.clip(w / np.maximum(mean, 1e-3), 0.0, 8.0)
    ratio = 0.15 + 0.85 * ratio / 1.0                                          # a little light everywhere in a lit neighbourhood: windows, yards, glow
    grain = 0.25 + 1.5 * np.clip(noise(H, Wd, 5, 1) * 0.6 + noise(H, Wd, 14, 2) * 0.4 - 0.2, 0, 1)   # where nothing is mapped: fine grain, mean about 1
    t = np.clip((amp - 0.08) / 0.17, 0.0, 1.0)
    unmapped = t * t * (3.0 - 2.0 * t)                                         # only a strong light with nothing mapped under it is kept: Black Marble's faint tails, which spill over water and refuge, are not
    out = amp * (mapped * ratio + (1.0 - mapped) * grain * 0.8 * unmapped)
    print("Black Marble mean %.4f, picture mean %.4f, mapped %.0f%%" % (amp.mean(), out.mean(), 100 * (mapped > 0.5).mean()))
    d_out = os.path.join(CACHE, "sites", site)
    os.makedirs(d_out, exist_ok=True)
    Image.fromarray((np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8)).save(os.path.join(d_out, name), optimize=True)
    print("wrote", os.path.join(d_out, name))
    return {"file": name, "west": W, "east": E, "south": S, "north": N, "width": Wd, "height": H, "pixel_m": px_m}


def make(site, lat, lon, near_km, near_px, far_km, far_px, pbf):
    layers = [(near_km, near_px, "lights.png")] + ([(far_km, far_px, "lights_far.png")] if far_km else [])
    S, N, W, E = box_of(lat, lon, max(k for k, _, _ in layers))
    cache = os.environ.get("OSM_LIGHTS_ITEMS")        # development: the extraction kept in this JSON file (it is the slow step)
    if cache and os.path.exists(cache):
        items = [(k, t, [tuple(p) for p in g]) for k, t, g in json.load(open(cache))]
    else:
        items = extract(pbf, S, W, N, E)
        if cache:
            json.dump(items, open(cache, "w"))
    print(len(items), "elements", flush=True)
    meta = [render(site, lat, lon, k, px, items, name) for k, px, name in layers]
    if len(meta) == 2 and (meta[0]["width"], meta[0]["height"]) != (meta[1]["width"], meta[1]["height"]):
        sys.exit("osm_lights: the near and far pictures differ in size (%s, %s): they must match to share an array texture"
                 % ((meta[0]["width"], meta[0]["height"]), (meta[1]["width"], meta[1]["height"])))
    out = {"near": meta[0], "credit": "(c) OpenStreetMap contributors (ODbL); NASA Earth Observatory Black Marble 2016"}
    if len(meta) == 2:
        out["far"] = meta[1]
    json.dump(out, open(os.path.join(CACHE, "sites", site, "lights.json"), "w"), indent=1)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("site")
    ap.add_argument("--lat", type=float, required=True)
    ap.add_argument("--lon", type=float, required=True)
    ap.add_argument("--pbf", required=True, nargs="+", help="one or more extracts (adjacent regions)")
    ap.add_argument("--near-km", type=float, default=100.0)
    ap.add_argument("--near-px-m", type=float, default=20.0)
    ap.add_argument("--far-km", type=float, default=300.0, help="0: no far picture")
    ap.add_argument("--far-px-m", type=float, default=60.0)
    a = ap.parse_args()
    make(a.site, a.lat, a.lon, a.near_km, a.near_px_m, a.far_km, a.far_px_m, a.pbf)


if __name__ == "__main__":
    main()
