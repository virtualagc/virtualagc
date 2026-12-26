"""PROTOTYPE (ledger #432): rasterize what osm_extract.py found into a night-lights picture normalised to NASA Black Marble 500 m (see osm_extract.py)."""
import glob, json, math, os, sys
import numpy as np
from PIL import Image, ImageDraw, ImageFilter
Image.MAX_IMAGE_PIXELS = None
S, W, N, E = 28.345, -81.0, 28.885, -80.38
PX_M = 20.0
dl = PX_M / 111320.0
H = int(round((N - S) / dl)); Wd = int(round((E - W) / dl))
def xy(lon, lat):
    return ((lon - W) / (E - W) * Wd, (N - lat) / (N - S) * H)
ways, lamps = [], []
for f in sorted(glob.glob("tile_*.json")):
    for el in json.load(open(f))["elements"]:
        if el["type"] == "way" and "geometry" in el:
            ways.append(el)
        elif el["type"] == "node":
            lamps.append((el["lon"], el["lat"]))
print(len(ways), "ways", len(lamps), "lamps", Wd, "x", H)
def canvas(): return Image.new("L", (Wd, H), 0)
urban, roads, lampc = canvas(), canvas(), canvas()
du, dr = ImageDraw.Draw(urban), ImageDraw.Draw(roads)
UR = {"commercial": 150, "retail": 150, "industrial": 130, "residential": 70}
for w in ways:
    t = w["tags"]; pts = [xy(g["lon"], g["lat"]) for g in w["geometry"]]
    if "landuse" in t and len(pts) >= 3:
        du.polygon(pts, fill=UR.get(t["landuse"], 0))
urb = np.asarray(urban, np.float32) / 255.0
urbm = np.asarray(urban.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(6)), np.float32) / 255.0   # "inside built-up land" with a margin
CL = {"motorway": (255, 2), "trunk": (240, 2), "primary": (220, 2), "secondary": (190, 1), "tertiary": (160, 1), "unclassified": (110, 1),
      "residential": (120, 1), "living_street": (100, 1), "service": (60, 1), "motorway_link": (200, 1), "trunk_link": (190, 1), "primary_link": (170, 1),
      "secondary_link": (150, 1), "tertiary_link": (130, 1)}
# roads are drawn at their class brightness; WHETHER they are lit is decided after: tagged lit=yes lights them, lit=no darkens them, otherwise a road is
# lit where it runs through built-up land (and a major road a little anywhere)
lit_yes, lit_no = canvas(), canvas()
dy, dn = ImageDraw.Draw(lit_yes), ImageDraw.Draw(lit_no)
for w in ways:
    t = w["tags"]
    if "highway" not in t: continue
    v, wd = CL.get(t["highway"], (0, 1)); pts = [xy(g["lon"], g["lat"]) for g in w["geometry"]]
    if len(pts) < 2: continue
    dr.line(pts, fill=v, width=wd)
    lit = t.get("lit")
    if lit in ("yes", "24/7", "automatic"): dy.line(pts, fill=255, width=wd + 2)
    elif lit == "no": dn.line(pts, fill=255, width=wd + 2)
r = np.asarray(roads, np.float32) / 255.0
ly = np.asarray(lit_yes, np.float32) / 255.0; ln = np.asarray(lit_no, np.float32) / 255.0
major = np.asarray(roads.point(lambda v: 255 if v >= 190 else 0), np.float32) / 255.0
rural = 0.15
roadlight = r * np.clip(np.maximum(np.maximum(ly, urbm), major * rural) * (1 - ln), 0, 1)
dl_ = ImageDraw.Draw(lampc)
for lon, lat in lamps:
    x, y = xy(lon, lat); dl_.ellipse((x - 1.2, y - 1.2, x + 1.2, y + 1.2), fill=255)
lampl = np.asarray(lampc, np.float32) / 255.0
L = 0.9 * roadlight + 0.55 * urb + 1.0 * lampl
def blur(a, s): return np.asarray(Image.fromarray(np.clip(a * 255, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(s)), np.float32) / 255.0
L = 0.55 * blur(L, 1.0) + 0.45 * blur(L, 8.0)
# Black Marble 500 m, same patch, bilinear to this grid
bm = Image.open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "cache", "nightlights500", "BlackMarble_2016_B1_gray.jpg")).convert("L")
px0 = (W + 90.0) / 0.0041666667; px1 = (E + 90.0) / 0.0041666667; py0 = (90.0 - N) / 0.0041666667; py1 = (90.0 - S) / 0.0041666667
bm = bm.crop((int(px0) - 4, int(py0) - 4, int(px1) + 5, int(py1) + 5))
bmw = np.asarray(bm.resize((Wd, H), Image.BICUBIC).filter(ImageFilter.GaussianBlur(11)), np.float32) / 255.0      # Black Marble's pixels are 463 m boxes: softened so that where nothing is mapped they do not show as squares
# the structure of L at 500 m scale is divided out and Black Marble's own radiance put back: the mean over each 500 m cell is Black Marble's
Lb = np.asarray(Image.fromarray(np.clip(L * 255, 0, 255).astype(np.uint8)).filter(ImageFilter.BoxBlur(12)), np.float32) / 255.0
ratio = np.where(Lb > 0.02, L / np.maximum(Lb, 1e-3), 1.0)
ratio = np.clip(ratio, 0.0, 6.0)
K = 0.4                                     # a third of a cell's light is spread evenly: skyglow, lights OSM does not map; without it the unmapped gaps go black against Black Marble's bright cell
out = np.clip(bmw * (ratio * (1 - K) + K), 0, 1)
print("BM mean %.4f  out mean %.4f  OSM L mean %.4f" % (bmw.mean(), out.mean(), L.mean()))
Image.fromarray((out * 255 + 0.5).astype(np.uint8)).save("ksc-lights.png")
Image.fromarray((np.clip(L, 0, 1) * 255).astype(np.uint8)).save("ksc-osm-only.png")
Image.fromarray((bmw * 255).astype(np.uint8)).save("ksc-bm.png")
json.dump({"west": W, "east": E, "south": S, "north": N, "width": Wd, "height": H, "pixel_m": PX_M}, open("ksc-lights.json", "w"))
