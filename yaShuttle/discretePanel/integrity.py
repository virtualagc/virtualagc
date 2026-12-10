#!/usr/bin/env python3
"""ORBITER INTEGRITY MONITOR: would the vehicle have survived the path the simulation flew?

    integrity.py YAGPC2_LOG [--site SITE.json] [--slot N] [--every S] [--calibrate NOMINAL_LOG]

vehdyn models the air (atmosphere, Mach, dynamic pressure, alpha, beta) and the aerodynamic coefficients, and nothing about what
the air does TO the vehicle: no temperatures, no structural loads, no failure.  This reads vehdyn's own log lines (vehdyn-entry:
and vehdyn-state:) and adds that layer -- an ESTIMATE, good for "this path is far outside the envelope", not for a margin of a
few percent:

  * LOAD FACTOR   n = q S (CL cos a + CD sin a) / (m g), the aerodynamic normal load factor, from the log's own CL, CD, q, mass.
                  Design limit 2.5 g; ultimate taken as 1.4 x limit = 3.5 g.
  * DYNAMIC PRESSURE q; ultimate taken as 700 psf (the airframe's ascent design region), a generic flag only.
  * HEATING       Sutton-Graves stagnation-point heat flux  qdot = 1.7415e-4 sqrt(rho/Rn) V^3  (SI), rho from q and the
                  air-relative speed, on two RCC nodes (nose cap Rn 0.6 m, wing leading edge Rn 0.25 m), with a thermal lag
                  (lumped RCC, C = 18 kJ/m^2/K, emissivity 0.85, radiating).  Each node's flux is scaled by one constant so that a
                  NOMINAL entry (the log given to --calibrate; default the stored constants) peaks at 90% of the 1650 C (3000 F) RCC
                  limit -- the flux is calibrated, its dependence on density and speed is physics.  No angle-of-attack dependence of
                  the heating is modelled, so a path flown at an unusual attitude is only roughly judged.
  * ATTITUDE      tail-first (|alpha| >= 120 deg) at q >= 20 psf: the aft fuselage, OMS pods and SSME nozzles carry no entry
                  thermal protection and the vehicle is not designed for base-first loads.  A judgement, not a measurement.
  * FAILURE       the first of: |n| >= 3.5 g, q >= 700 psf, an RCC node at 1.2 x its limit (1980 C), or the attitude condition.
                  Warnings at the limits.
The result is a threshold crossing, not a structural simulation: it says WHEN the path left the envelope and WHERE that was.
"""
import argparse
import bisect
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import deorbit_target as DT  # noqa: E402

S_FT2 = 2690.0
G = 9.80665
PSF = 47.880259
FT = 0.3048
SIGMA = 5.670374e-8
EPS = 0.85
C_RCC = 18.0e3            # J/m^2/K
RN = {"nose": 0.6, "LE": 0.25}
NOMINAL_PEAK_C = 0.90 * 1650.0
LIM_N, ULT_N, ULT_Q = 2.5, 3.5, 700.0
LIM_T, ULT_T = 1650.0, 1980.0
K_STORED = {"nose": 1.0, "LE": 1.0}       # replaced by --calibrate; see calib.json
CALIB = os.path.join(HERE, "integrity-calib.json")


def dms(text):
    m = re.match(r"(\d+)-(\d+)-([\d.]+)([NSEW])", text)
    v = int(m.group(1)) + int(m.group(2)) / 60.0 + float(m.group(3)) / 3600.0
    return -v if m.group(4) in "SW" else v


def a_sound(h_m):
    for hb, T0, L in ((0, 288.15, -6.5e-3), (11000, 216.65, 0), (20000, 216.65, 1e-3), (32000, 228.65, 2.8e-3),
                      (47000, 270.65, 0), (51000, 270.65, -2.8e-3), (71000, 214.65, -2e-3), (84852, 186.87, 0)):
        nxt = {0: 11000, 11000: 20000, 20000: 32000, 32000: 47000, 47000: 51000, 51000: 71000, 71000: 84852}.get(hb, 1e9)
        if h_m < nxt:
            return math.sqrt(1.4 * 287.05 * (T0 + L * (h_m - hb)))
    return math.sqrt(1.4 * 287.05 * 186.87)


def parse(path):
    st, ent = [], []
    with open(path, errors="replace") as fh:
        for l in fh:
            if l.startswith("vehdyn-state:"):
                m = re.search(r"t=([\d.]+) gmt=(-?[\d.]+) r_ft=(\S+) (\S+) (\S+) v_fts=(\S+) (\S+) (\S+) mass_kg=([\d.]+)", l)
                if m:
                    v = [float(x) for x in m.groups()]
                    st.append((v[0], v[1], v[2:5], v[5:8], v[8]))
            elif l.startswith("vehdyn-entry:"):
                m = re.match(r"vehdyn-entry: t=([\d.]+) h=(-?\d+) ft M=([\d.]+) alpha=(-?[\d.]+) beta=(-?[\d.]+) q=([\d.]+) psf "
                             r"CL=(-?[\d.]+) CD=(-?[\d.]+)", l)
                if m:
                    ent.append(tuple(float(x) for x in m.groups()))
    return st, ent


def series(path, k, site=None, slot=1):
    st, ent = parse(path)
    ts = [s[0] for s in st]
    if site:
        rw = [x for x in json.load(open(site))["runways"] if x["slot"] == slot][0]
        lat_rw, lon_rw = math.radians(dms(rw["lat_dms"])), math.radians(dms(rw["lon_dms"]))
    T = {"nose": 280.0, "LE": 280.0}
    peakT = {"nose": 0.0, "LE": 0.0}
    out = []
    tprev = None
    for (t, h, M, al, be, q, cl, cd) in ent:
        i = min(max(bisect.bisect_left(ts, t), 0), len(st) - 1)
        s = st[i]
        mass = s[4]
        ar = math.radians(al)
        n = q * S_FT2 * (cl * math.cos(ar) + cd * math.sin(ar)) / (mass / 0.45359237)      # q psf, S ft^2 -> lbf; mass lb
        hm = h * FT
        V = M * a_sound(hm)
        rho = 2.0 * q * PSF / V ** 2 if q >= 2.0 else 1.225 * math.exp(-hm / 7160.0)
        dt = 0.0 if tprev is None else max(0.0, t - tprev)
        tprev = t
        for node in T:
            qd = k[node] * 1.7415e-4 * math.sqrt(rho / RN[node]) * V ** 3
            for _ in range(max(1, int(dt / 0.5))):
                step = dt / max(1, int(dt / 0.5)) if dt > 0 else 0.0
                T[node] += step * (qd - EPS * SIGMA * T[node] ** 4) / C_RCC
            peakT[node] = max(peakT[node], T[node] - 273.15)
        row = dict(t=t, h_ft=h, M=M, alpha=al, beta=be, q=q, n=n, Tn=T["nose"] - 273.15, Tl=T["LE"] - 273.15, gmt=s[1])
        if site:
            lat, lon, _ = DT.geodetic(DT.to_earth([x * 1.0 for x in s[2]], s[1]))
            row.update(lat=math.degrees(lat), lon=math.degrees(lon), miles=DT.surface_range(lat, lon, lat_rw, lon_rw) * 1.15078)
        out.append(row)
    return out, peakT


def calibrate(nominal):
    k = {"nose": 1.0, "LE": 1.0}
    for node in k:
        lo, hi = 1e-3, 1e3
        for _ in range(40):
            mid = math.sqrt(lo * hi)
            kk = dict(k); kk[node] = mid
            _, pk = series(nominal, kk)
            if pk[node] > NOMINAL_PEAK_C:
                hi = mid
            else:
                lo = mid
        k[node] = math.sqrt(lo * hi)
    json.dump(dict(k=k, nominal=os.path.abspath(nominal), peak_c=NOMINAL_PEAK_C), open(CALIB, "w"), indent=1)
    return k


def load_k():
    try:
        return json.load(open(CALIB))["k"]
    except OSError:
        return dict(K_STORED)


class Live(object):
    """The same assessment, a line at a time: feed() it the newest lines of the log, it keeps the heating state between calls."""

    def __init__(self, k, site=None, slot=1):
        self.k, self.site, self.slot = k, site, slot
        self.T = {"nose": 280.0, "LE": 280.0}
        self.tprev = None
        self.last_t = -1.0
        self.state = []
        self.failure = None
        self.rows = []
        if site:
            rw = [x for x in json.load(open(site))["runways"] if x["slot"] == slot][0]
            self.rw = (math.radians(dms(rw["lat_dms"])), math.radians(dms(rw["lon_dms"])))

    def feed(self, text):
        for l in text.splitlines():
            if l.startswith("vehdyn-state:"):
                m = re.search(r"t=([\d.]+) gmt=(-?[\d.]+) r_ft=(\S+) (\S+) (\S+) v_fts=(\S+) (\S+) (\S+) mass_kg=([\d.]+)", l)
                if m:
                    v = [float(x) for x in m.groups()]
                    self.state.append((v[0], v[1], v[2:5], v[3:5], v[8]))
                    del self.state[:-40]
            elif l.startswith("vehdyn-entry:"):
                m = re.match(r"vehdyn-entry: t=([\d.]+) h=(-?\d+) ft M=([\d.]+) alpha=(-?[\d.]+) beta=(-?[\d.]+) q=([\d.]+) psf "
                             r"CL=(-?[\d.]+) CD=(-?[\d.]+)", l)
                if not m or not self.state:
                    continue
                t, h, M, al, be, q, cl, cd = (float(x) for x in m.groups())
                if t <= self.last_t:
                    continue
                self.last_t = t
                s = min(self.state, key=lambda x: abs(x[0] - t))
                self._step(t, h, M, al, be, q, cl, cd, s)

    def _step(self, t, h, M, al, be, q, cl, cd, s):
        ar = math.radians(al)
        n = q * S_FT2 * (cl * math.cos(ar) + cd * math.sin(ar)) / (s[4] / 0.45359237)
        hm = h * FT
        V = M * a_sound(hm)
        rho = 2.0 * q * PSF / V ** 2 if q >= 2.0 else 1.225 * math.exp(-hm / 7160.0)
        dt = 0.0 if self.tprev is None else max(0.0, t - self.tprev)
        self.tprev = t
        for node in self.T:
            qd = self.k[node] * 1.7415e-4 * math.sqrt(rho / RN[node]) * V ** 3
            nsub = max(1, int(dt / 0.5))
            for _ in range(nsub):
                self.T[node] += (dt / nsub) * (qd - EPS * SIGMA * self.T[node] ** 4) / C_RCC
        row = dict(t=t, h_ft=h, M=M, alpha=al, beta=be, q=q, n=n, Tn=self.T["nose"] - 273.15, Tl=self.T["LE"] - 273.15, gmt=s[1])
        if self.site:
            lat, lon, _ = DT.geodetic(DT.to_earth(list(s[2]), s[1]))
            row.update(lat=math.degrees(lat), lon=math.degrees(lon), miles=DT.surface_range(lat, lon, *self.rw) * 1.15078)
        self.rows.append(row)
        if self.failure is None:
            ev = events([row])
            bk = [nm for nm in ev if "BREAKUP" in nm or "BURN-THROUGH" in nm]
            if bk:
                self.failure = (bk[0], row)


def events(rows):
    ev = {}
    for r in rows:
        for name, cond in (("|n|>%.1f g (design limit)" % LIM_N, abs(r["n"]) >= LIM_N), ("|n|>%.1f g (ultimate): BREAKUP" % ULT_N, abs(r["n"]) >= ULT_N),
                           ("tail-first at q>=20 psf: BREAKUP", abs(r["alpha"]) >= 120.0 and r["q"] >= 20.0),
                           ("q>%.0f psf: BREAKUP" % ULT_Q, r["q"] >= ULT_Q),
                           ("nose RCC > %.0f C (limit)" % LIM_T, r["Tn"] >= LIM_T), ("leading edge RCC > %.0f C (limit)" % LIM_T, r["Tl"] >= LIM_T),
                           ("nose RCC > %.0f C: BURN-THROUGH" % ULT_T, r["Tn"] >= ULT_T),
                           ("leading edge RCC > %.0f C: BURN-THROUGH" % ULT_T, r["Tl"] >= ULT_T)):
            if cond and name not in ev:
                ev[name] = r
    return ev


def fmt(r):
    s = "t %.0f  alt %5.1f nmi  M %5.1f  alpha %5.1f  q %4.0f psf  n %4.2f g  nose %4.0f C  LE %4.0f C" % (
        r["t"], r["h_ft"] / 6076.1, r["M"], r["alpha"], r["q"], r["n"], r["Tn"], r["Tl"])
    if "miles" in r:
        s += "  at %.1fN %.1fE, %.0f mi from the runway" % (r["lat"], r["lon"], r["miles"])
    return s


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("log")
    ap.add_argument("--site", default=os.path.join(HERE, "..", "yaGPC2", "tools", "sites", "ksc.json"))
    ap.add_argument("--slot", type=int, default=1)
    ap.add_argument("--every", type=float, default=60.0)
    ap.add_argument("--calibrate", help="a nominal entry's yaGPC2.log: set the heating constants so it peaks at 90%% of the RCC limit")
    a = ap.parse_args()
    if a.calibrate:
        k = calibrate(a.calibrate)
        print("calibrated on %s: k %s" % (a.calibrate, k))
    k = load_k()
    rows, pk = series(a.log, k, a.site, a.slot)
    if not rows:
        print("no vehdyn-entry lines (no atmosphere logged)")
        return 1
    nxt = -1e9
    for r in rows:
        if r["t"] >= nxt and r["q"] >= 0.5:
            print(fmt(r)); nxt = r["t"] + a.every
    print("peaks: n %.2f g, q %.0f psf, nose %.0f C, LE %.0f C" % (max(r["n"] for r in rows), max(r["q"] for r in rows), pk["nose"], pk["LE"]))
    ev = events(rows)
    for name, r in sorted(ev.items(), key=lambda kv: kv[1]["t"]):
        print("EVENT %-42s %s" % (name, fmt(r)))
    bk = [r for n_, r in ev.items() if "BREAKUP" in n_ or "BURN-THROUGH" in n_]
    if bk:
        r = min(bk, key=lambda x: x["t"])
        print("FIRST FAILURE: %s" % fmt(r))
    else:
        print("no failure criterion reached")
    return 0


if __name__ == "__main__":
    sys.exit(main())
