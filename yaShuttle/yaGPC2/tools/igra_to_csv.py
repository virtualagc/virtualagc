#!/usr/bin/env python3
"""igra_to_csv.py -- one sounding from NOAA's Integrated Global Radiosonde Archive (IGRA v2) in the University of Wyoming CSV
form vehdyn reads (YAGPC_VEHDYN_SOUNDING).

    igra_to_csv.py STATION-data.txt[.zip] YYYY MM DD HH OUT.csv [--stamp "YYYY-MM-DD HH:MM:SS"]

IGRA's per-station "data-por" file (www.ncei.noaa.gov/data/integrated-global-radiosonde-archive/access/data-por/; for Cape
Canaveral USM00074794).  It holds what the Wyoming archive lacks: Cape Canaveral's 1997 balloons, which STS-81 needs (ledger
#370).  The sounding at YYYY-MM-DD HH UTC (the header's nominal hour) becomes one row per level that has pressure and
temperature: geopotential height where IGRA gives it, otherwise carried up hypsometrically from the level below in virtual
temperature; dew point from IGRA's dew-point depression; mixing ratio and relative humidity from it (Bolton's saturation vapour
pressure over water); wind direction (from) and speed where given, else empty (vehdyn holds the last wind).  The ice columns
repeat the water ones (vehdyn uses only p, z, T, w and the wind).  IGRA gives the wind and the temperature on separate
levels; a wind-only level takes T and dew point interpolated in ln p from the temperature levels either side.

IGRA v2 data line (fixed columns, 1-based): LVLTYP 1-2, ETIME 4-8, PRESS 10-15 (Pa), PFLAG 16, GPH 17-21 (m), ZFLAG 22,
TEMP 23-27 (0.1 C), TFLAG 28, RH 29-33 (0.1 %), DPDP 35-39 (0.1 C), WDIR 41-45 (deg), WSPD 47-51 (0.1 m/s); missing -9999,
removed -8888.  Header: '#' ID 2-12, YEAR 14-17, MONTH 19-20, DAY 22-23, HOUR 25-26, LAT 56-62 (1e-4 deg), LON 64-71.
"""
import argparse
import io
import math
import zipfile

RD, G0 = 287.05, 9.80665


def lines(path):
    if path.endswith(".zip"):
        z = zipfile.ZipFile(path)
        with z.open(z.namelist()[0]) as f:
            for raw in io.TextIOWrapper(f, encoding="ascii", errors="replace"):
                yield raw.rstrip("\n")
    else:
        with open(path, encoding="ascii", errors="replace") as f:
            for raw in f:
                yield raw.rstrip("\n")


def num(s, scale=1.0):
    s = s.strip()
    if not s:
        return None
    v = int(s)
    return None if v in (-9999, -8888) else v * scale


def es_hpa(t_c):
    return 6.112 * math.exp(17.67 * t_c / (t_c + 243.5))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("data")
    ap.add_argument("year", type=int)
    ap.add_argument("month", type=int)
    ap.add_argument("day", type=int)
    ap.add_argument("hour", type=int)
    ap.add_argument("out")
    ap.add_argument("--stamp", help="the time column's text (default: the sounding's own YYYY-MM-DD HH:00:00)")
    a = ap.parse_args()
    want = (a.year, a.month, a.day, a.hour)
    head, levels, inside = None, [], False
    for ln in lines(a.data):
        if ln.startswith("#"):
            if inside:
                break
            key = (int(ln[13:17]), int(ln[18:20]), int(ln[21:23]), int(ln[24:26]))
            inside = key == want
            if inside:
                head = ln
            continue
        if inside:
            p = num(ln[9:15], 0.01)
            t = num(ln[22:27], 0.1)
            wdir, wspd = num(ln[40:45]), num(ln[46:51], 0.1)
            if p is None or (t is None and (wdir is None or wspd is None)):
                continue
            levels.append(dict(p=p, z=num(ln[16:21]), t=t, dpdp=num(ln[34:39], 0.1), wdir=wdir, wspd=wspd))
    if head is None:
        raise SystemExit("igra_to_csv: no sounding at %04d-%02d-%02d %02dZ in %s" % (want + (a.data,)))
    lat = int(head[55:62]) * 1e-4
    lon = int(head[63:71]) * 1e-4
    stamp = a.stamp or "%04d-%02d-%02d %02d:00:00" % want
    levels.sort(key=lambda r: -r["p"])
    # IGRA reports the wind and the temperature on separate levels: a wind-only level takes its temperature and dew point
    # from the temperature levels either side, linear in ln p (above the last temperature level it is dropped)
    tl = [r for r in levels if r["t"] is not None]
    for r in levels:
        if r["t"] is not None:
            continue
        lo = [x for x in tl if x["p"] >= r["p"]]
        hi = [x for x in tl if x["p"] < r["p"]]
        if not lo or not hi:
            continue
        a_, b_ = lo[-1], hi[0]
        f = (math.log(a_["p"]) - math.log(r["p"])) / (math.log(a_["p"]) - math.log(b_["p"]))
        r["t"] = a_["t"] + f * (b_["t"] - a_["t"])
        if a_["dpdp"] is not None and b_["dpdp"] is not None:
            r["dpdp"] = a_["dpdp"] + f * (b_["dpdp"] - a_["dpdp"])
    levels = [r for r in levels if r["t"] is not None]
    out = ["time,longitude,latitude,pressure_hPa,geopotential height_m,temperature_C,dew point temperature_C,"
           "ice point temperature_C,relative humidity_%,humidity wrt ice_%,mixing ratio_g/kg,wind direction_degree,"
           "wind speed_m/s"]
    prev = None
    for r in levels:
        td = r["t"] - r["dpdp"] if r["dpdp"] is not None else None
        w = rh = None
        if td is not None:
            e = es_hpa(td)
            w = 622.0 * e / (r["p"] - e)
            rh = 100.0 * e / es_hpa(r["t"])
        tv = (r["t"] + 273.15) * (1.0 + 0.61 * (w or 0.0) / 1000.0)
        z = r["z"]
        if z is None:
            if prev is None:
                continue
            z = prev["z"] + RD * 0.5 * (tv + prev["tv"]) / G0 * math.log(prev["p"] / r["p"])
        if prev is not None and z <= prev["z"]:
            continue
        prev = dict(p=r["p"], z=z, tv=tv)
        f = lambda v, fmt: (fmt % v) if v is not None else ""
        wind = (r["wdir"] is not None and r["wspd"] is not None)
        out.append("%s,%.4f,%.4f,%.1f,%5d,%5.1f,%s,%s,%s,%s,%s,%s,%s" % (
            stamp, lon, lat, r["p"], round(z), r["t"], f(td, "%5.1f"), f(td, "%5.1f"), f(rh, "%3.0f"), f(rh, "%3.0f"),
            f(w, "%.2f"), "%3.0f" % r["wdir"] if wind else "", "%5.1f" % r["wspd"] if wind else ""))
    open(a.out, "w").write("\n".join(out) + "\n")
    print("igra_to_csv: %s %04d-%02d-%02d %02dZ, %.4f N %.4f E: %d levels to %s" % ((head[1:12],) + want + (lat, lon, len(out) - 1, a.out)))


if __name__ == "__main__":
    main()
