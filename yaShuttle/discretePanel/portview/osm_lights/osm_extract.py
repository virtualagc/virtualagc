"""PROTOTYPE (ledger #432): extract OpenStreetMap roads, land use and street lamps near KSC from a Geofabrik Florida extract (needs the osmium module).

    osm_extract.py   reads florida.osm.pbf in the current directory, writes tile_all.json   (bounding box set at the top)
    osm_raster.py    reads tile_all.json and portview/cache/nightlights500/BlackMarble_2016_B1_gray.jpg, writes ksc-lights.png + ksc-lights.json
                     into portview/cache/osmlights/ for portview.py (NSTS_PORTVIEW_OSMLIGHTS=off to ignore).

Data: (c) OpenStreetMap contributors, ODbL; the rasters are produced works and carry that credit.  Not flight software."""
import json, osmium
S, W, N, E = 28.345, -81.0, 28.885, -80.38
HW = {"motorway","trunk","primary","secondary","tertiary","unclassified","residential","service","living_street","motorway_link","trunk_link","primary_link","secondary_link","tertiary_link"}
LU = {"residential","commercial","industrial","retail"}
out = []
class H(osmium.SimpleHandler):
    def node(self, n):
        if n.tags.get("highway") == "street_lamp" and n.location.valid() and W <= n.location.lon <= E and S <= n.location.lat <= N:
            out.append({"type": "node", "lon": n.location.lon, "lat": n.location.lat})
    def way(self, w):
        t = w.tags
        hw = t.get("highway"); lu = t.get("landuse")
        if not ((hw in HW) or (lu in LU) or t.get("aeroway")): return
        try:
            g = [{"lon": n.lon, "lat": n.lat} for n in w.nodes if n.location.valid()]
        except osmium.InvalidLocationError:
            return
        if not g or not any(W <= p["lon"] <= E and S <= p["lat"] <= N for p in g): return
        out.append({"type": "way", "tags": {k: t[k] for k in ("highway", "landuse", "aeroway", "lit") if k in t}, "geometry": g})
H().apply_file("florida.osm.pbf", locations=True, idx="flex_mem")
print(len(out), "elements")
json.dump({"elements": out}, open("tile_all.json", "w"))
