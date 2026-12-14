#!/usr/bin/env python3
"""Writes sites/ecal-tacan.json: the TACAN stations of the East-coast ECAL airfields, which the flown STS-134 I-loads
(OV-105 had no TACAN) leave empty.  The channels and primary/secondary order are Flight Maps and Charts, JSC-48029 Rev G PCN 3
(ibiblio Shuttle/Charts), the 'TACAN:' line of each site; the station positions are the public OurAirports navaid list
(https://davidmegginson.github.io/ourairports-data/navaids.csv).  Slots: a landing area N uses TACAN slots 2N-1 and 2N, which
for these sites are their runway slots.  Station heights are MSL with no geoid offset.  The result feeds landing_sites.py
(--navaids-tacan for the sensor, the cells for oi30_iloads.py --sites)."""
import csv, json, sys, os
SITES = {  # site: (first slot, [(ident, channel, mode)]) -- primary then secondary, PCN 3
    "NKT": (13, [("EWN", 83, "X"), ("NCA", 101, "X")]),
    "NTU": (15, [("NGU", 48, "X"), ("ORF", 116, "X")]),
    "WAL": (17, [("SBY", 49, "X"), ("SWL", 71, "X")]),
    "FOK": (29, [("HTO", 83, "X"), ("GON", 45, "Y")]),
    "FMH": (31, [("BOS", 74, "X"), ("PVD", 103, "X")]),
    "PSM": (33, [("ENE", 118, "X"), ("BOS", 74, "X")]),
}
def dms(v, pos, neg, w):
    h = pos if v >= 0 else neg; v = abs(v); d = int(v); m = int((v - d) * 60); s = (v - d - m / 60) * 3600
    return "%0*d-%02d-%06.3f%s" % (w, d, m, s, h)
# Flight Maps Rev G PCN 3 (02/16/07, in effect for STS-117) marks these ECAL stations Pri-DME / Sec-DME: range only, no bearing (ledger #384).
# (A later PCN also marks BOS at Pease/Portsmouth and makes ACK a Cape Cod secondary; not the STS-117 edition.)
DME_ONLY = {"EWN", "GON"}
nav = {}
for r in csv.DictReader(open(sys.argv[1])):
    if r["iso_country"] == "US": nav.setdefault(r["ident"], r)
tac = []
for site, (slot0, st) in SITES.items():
    for k, (ident, ch, mode) in enumerate(st):
        r = nav[ident]; assert r["dme_channel"] in ("", "%03d%s" % (ch, mode)) or r["dme_channel"].upper() == "%03d%s" % (ch, mode), (ident, r["dme_channel"])
        tac.append(dict(slot=slot0 + k, id=ident, channel=ch, mode=mode, site=site, dme_only=ident in DME_ONLY,
                        lat_dms=dms(float(r["latitude_deg"]), "N", "S", 2), lon_dms=dms(float(r["longitude_deg"]), "E", "W", 3),
                        alt_ft=float(r["elevation_ft"] or 0), delh_ft=0.0, mag_var_deg=float(r["slaved_variation_deg"] or r["magnetic_variation_deg"])))
json.dump(dict(site="ECAL TACAN", notes=__doc__.split("\n")[0], runways=[], mls=[], tacans=tac), open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "sites", "ecal-tacan.json"), "w"), indent=1)
print(len(tac), "stations")
