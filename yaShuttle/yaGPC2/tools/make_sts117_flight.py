#!/usr/bin/env python3
"""Make STS-117's flight files from STS-135's, the way make_sts081_flight.py made STS-81's.

    tools/make_sts117_flight.py [--iss-tle FILE] [--orbiter-tle FILE] [--out DIR]

Writes examples/flights/sts117-flight.json and sts117-dolilu.json: the flight constants fly_sts134.py --flight takes and the
DOLILU (launch targeting for the ISS's plane, OMS-2 TIG, masses, OMS assist, MECO velocity).  Everything not changed here is
STS-135's (the tables shaped for STS-134): STS-117 is a first run on the generic model, to be retuned by flight, as STS-81 was.

Sources (all flown or tracked data, nothing assumed but where the notes say so):
  * STS-117 Mission Report JSC-63978 and the Missions Summary (A-8): SRB ignition 159/23:38:04.012, ET separation 23:46:50.147,
    OMS-2 TIG 160/00:16:34.2 (63.6 s, 96.7 ft/s), MECO VI 25,818.5 ft/s, OMS assist 170.4 s, weights at SRB ignition: orbiter 270,517 lb,
    ET 1,657,157 lb, SRB 1,298,138 lb each; the burn sequence NC-2 .. Ti and the orbits between (in memory: reference_sts117_mission_data).
  * ISS elements: Space-Track's history of NORAD 25544 (/mnt/STORAGE/forClaude/orbital-elements/NORAD-25544-20040101-20120101.tle),
    the set before SRB ignition, for the ISS's orbital plane (SGP4, TEME, UTC).
  * Atlantis' own elements, Space-Track NORAD 31600 (NORAD-31600-20070608-20070625.tle): the first set after OMS-2 gives the post-burn
    orbit's apsides (mean elements; a = (mu/n^2)^(1/3)).
LC-39A (the tape's pad; STS-117 stood on it).  No 2007 Cape sounding is used: the wind table stays STS-135's (said in the notes).
"""
import argparse
import copy
import datetime
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FLIGHTS = os.path.join(os.path.dirname(os.path.dirname(HERE)), "discretePanel", "examples", "flights")
ELEMENTS = "/mnt/STORAGE/forClaude/orbital-elements"

UTC = datetime.timezone.utc
NM_KM = 1.852
RE_KM = 6378.137
MU_KM = 398600.4418
FT_LB_G = 32.174

SRB_IGN = datetime.datetime(2007, 6, 8, 23, 38, 4, 12000, tzinfo=UTC)
ET_SEP = datetime.datetime(2007, 6, 8, 23, 46, 50, 147000, tzinfo=UTC)
OMS2_TIG = datetime.datetime(2007, 6, 9, 0, 16, 34, 200000, tzinfo=UTC)
# The vehicle clock's start on STS-134/135 was T-5187.99 s, which puts the end of the IMU phase (and so the COUNT capture) at T-1177 s on STS-117.
# The count then spends 16 s on the day-of-launch uplink and ~35 s on the CRT timer and MET adjust before OPS 101 PRO, so it came at about T-1130 s;
# the flight's own call was at T-20:00 (T-1200 s).  Starting the clock 130 s earlier puts the capture at T-1307 s and OPS 101 at about T-1250 s.
# (Ledger #377 first blamed the timer for a platform misalignment; it is a run-to-run variable, #403, whatever the count's timing.)
COUNT_LEAD_S = 130.0
CLOCK_START = SRB_IGN - datetime.timedelta(seconds=5187.99 + COUNT_LEAD_S)
ORBITER_LB, ET_LB, SRB_LB = 270517.0, 1657157.0, 1298138.0
TAPE_ET_LB = 1662224.0           # the tape's default ET (sts135's MASS_VEHICLE_ET shift), as in make_sts081_flight.py
MECO_VDMAG = 25818.5             # the flown MECO VI, ft/s (Missions Summary); the sim's own cutoff bias is to be measured on the first run
OMS_ASSIST_S = 170.4
PAD = (28.60844, -80.60409)      # LC-39A, the nav base (the ET axis, portview.PADS, less 9.12 m north)

# THE ORBITS BETWEEN OMS-2 AND Ti (Mission Report, heights above a 6,371 km sphere, nmi): (start GMT day/hh:mm, perigee, apogee)
ORBITS = [((160, 0, 16), 85.1, 124.7),       # after OMS-2 (MR; the Missions Summary has 84.7 x 123.7)
          ((160, 16, 40), 99.1, 130.0),      # after NC-2 (OMS-3)
          ((161, 1, 9), 129.0, 180.2),       # after NC-3 (OMS-4)
          ((161, 15, 27), 174.0, 179.7)]     # after NC-4 (OMS-5), through Ti at 161/17:00
RENDEZVOUS_TI = (161, 17, 0)


def gmt_s(t):
    return (t - datetime.datetime(2007, 1, 1, tzinfo=UTC)).total_seconds() + 86400.0


def read_sets(path, catnr):
    """[(epoch datetime, line1, line2)] of the element sets in a TLE file (several sets, a name line allowed)."""
    L = [l.rstrip("\n") for l in open(path, errors="replace")]
    out = []
    for i in range(len(L) - 1):
        if L[i].startswith("1 %05dU" % catnr) and L[i + 1].startswith("2 %05d" % catnr):
            ep = L[i][18:32]
            yy = int(ep[:2])
            yr = 2000 + yy if yy < 57 else 1900 + yy
            t = datetime.datetime(yr, 1, 1, tzinfo=UTC) + datetime.timedelta(days=float(ep[2:]) - 1)
            out.append((t, L[i], L[i + 1]))
    out.sort(key=lambda s: s[0])
    return out


def iss_plane(path):
    """(inclination deg, Earth-fixed node east longitude deg at SRB ignition, in-plane time, element epoch, off-plane deg at SRB ignition)."""
    from sgp4.api import Satrec, jday
    from skyfield.api import load
    sets = read_sets(path, 25544)
    c = [s for s in sets if s[0] <= SRB_IGN][-1]
    sat = Satrec.twoline2rv(c[1], c[2])
    ts = load.timescale()

    def state(t):
        jd, fr = jday(t.year, t.month, t.day, t.hour, t.minute, t.second + t.microsecond * 1e-6)
        e, r, v = sat.sgp4(jd, fr)
        h = [r[1] * v[2] - r[2] * v[1], r[2] * v[0] - r[0] * v[2], r[0] * v[1] - r[1] * v[0]]
        n = math.sqrt(sum(x * x for x in h))
        return [x / n for x in h]

    def gst(t):
        return ts.from_datetime(t).gast * 15.0
    h = state(SRB_IGN)
    inc = math.degrees(math.acos(h[2]))
    raan = math.degrees(math.atan2(h[0], -h[1])) % 360.0
    node_ef = (raan - gst(SRB_IGN)) % 360.0
    lat, lon = math.radians(PAD[0]), math.radians(PAD[1])

    def oop(t):
        ra = math.radians(gst(t)) + lon
        s = [math.cos(lat) * math.cos(ra), math.cos(lat) * math.sin(ra), math.sin(lat)]
        return math.asin(sum(a * b for a, b in zip(h, s)))      # the plane frozen at liftoff, as CGGB_EF_PLANE_SW does
    # the pad crosses the plane once in a window: scan for the zero crossing nearest the actual liftoff
    best = None
    prev = oop(SRB_IGN + datetime.timedelta(seconds=-600))
    for s in range(-590, 901, 5):
        cur = oop(SRB_IGN + datetime.timedelta(seconds=s))
        if prev * cur <= 0:
            lo, hi = s - 5, s
            for _ in range(50):
                mid = (lo + hi) / 2
                if oop(SRB_IGN + datetime.timedelta(seconds=mid)) * prev > 0:
                    lo = mid
                else:
                    hi = mid
            if best is None or abs(lo) < abs(best):
                best = lo
        prev = cur
    t_in = SRB_IGN + datetime.timedelta(seconds=best if best is not None else 0.0)
    return inc, node_ef, t_in, c[0], math.degrees(oop(SRB_IGN)), c


def node_lead(iss_set):
    """Degrees the launch plane's node must lead the ISS's at SRB ignition: the Orbiter's lower orbit regresses faster (J2), integrated over
    ORBITS from OMS-2 to Ti against the ISS's own mean motion (its TLE line 2)."""
    n_iss = float(iss_set[2][52:63])                                    # rev/day
    a_iss = (MU_KM / (n_iss * 2 * math.pi / 86400.0) ** 2) ** (1.0 / 3.0)
    inc = math.radians(float(iss_set[2][8:16]))

    def rate(a):           # deg/day, J2 nodal regression (circular)
        return -9.964 * (RE_KM / a) ** 3.5 * math.cos(inc)
    total = 0.0
    for i, (t0, hp, ha) in enumerate(ORBITS):
        t1 = ORBITS[i + 1][0] if i + 1 < len(ORBITS) else RENDEZVOUS_TI
        dt = ((t1[0] - t0[0]) * 24 + (t1[1] - t0[1]) + (t1[2] - t0[2]) / 60.0) / 24.0
        a = 6371.0 + (hp + ha) / 2 * NM_KM
        total += (rate(a) - rate(a_iss)) * dt
    return -total        # the Orbiter's node ends up this far west of the ISS's: lead by it


def post_oms2_orbit(path):
    """(perigee, apogee) nmi above the equatorial radius, mean elements, from the first Atlantis set after OMS-2 + 10 min."""
    sets = read_sets(path, 31600)
    c = [s for s in sets if s[0] >= OMS2_TIG + datetime.timedelta(minutes=10)][0]
    n = float(c[2][52:63])
    e = float("0." + c[2][26:33].strip())
    a = (MU_KM / (n * 2 * math.pi / 86400.0) ** 2) ** (1.0 / 3.0)
    return (a * (1 - e) - RE_KM) / NM_KM, (a * (1 + e) - RE_KM) / NM_KM, c


def iyd(inc, node):
    i, o = math.radians(inc), math.radians(node)
    return [round(-math.sin(i) * math.sin(o), 5), round(math.sin(i) * math.cos(o), 5), round(-math.cos(i), 5)]


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--iss-tle", default=os.path.join(ELEMENTS, "NORAD-25544-20040101-20120101.tle"))
    ap.add_argument("--orbiter-tle", default=os.path.join(ELEMENTS, "NORAD-31600-20070608-20070625.tle"))
    ap.add_argument("--out", default=FLIGHTS)
    ap.add_argument("--vdmag", type=float, default=MECO_VDMAG, help="DOLILU message 96's VDMAG, ft/s (default the flown MECO VI)")
    ap.add_argument("--node-lead", type=float, default=None, help="deg; default the J2 integration over the flown orbits")
    ap.add_argument("--liftoff-shift", type=float, default=0.0,
                    help="s; move SRB ignition (and the clock with it) later by this much.  369 puts the pad IN the target plane at liftoff "
                         "(STS-117 flew ~6 min before in-plane: ledger #392); writes sts117-<--tag>-flight/-dolilu.json instead of sts117-*.json")
    ap.add_argument("--tag", default="", help="a name for a variant's output files (sts117-<tag>-flight.json); required with --liftoff-shift")
    a = ap.parse_args()
    global SRB_IGN, CLOCK_START
    if a.liftoff_shift:
        if not a.tag:
            sys.exit("make_sts117_flight: --liftoff-shift needs --tag (it must not overwrite the as-flown files)")
        SRB_IGN = SRB_IGN + datetime.timedelta(seconds=a.liftoff_shift)
        CLOCK_START = SRB_IGN - datetime.timedelta(seconds=5187.99 + COUNT_LEAD_S)
    pre = "sts117-" + a.tag + "-" if a.tag else "sts117-"
    inc, node, t_in, setep, off, iss_set = iss_plane(a.iss_tle)
    lead = a.node_lead if a.node_lead is not None else node_lead(iss_set)
    node += lead
    pl = iyd(inc, node)
    in_plane = gmt_s(t_in)
    hp, ha, oset = post_oms2_orbit(a.orbiter_tle)
    d = copy.deepcopy(json.load(open(os.path.join(a.out, "sts135-dolilu.json"))))
    d["flight"] = "STS-117, Atlantis, LC-39A, 2007-06-08 23:38:04 UTC"
    d["sources"] = [
        "STS-117 Mission Report JSC-63978 and the Missions Summary A-8: SRB ignition 159/23:38:04.012, ET separation 23:46:50.147, OMS-2 TIG 160/00:16:34.2, MECO VI 25,818.5 ft/s, OMS assist 170.4 s, weights at SRB ignition",
        "the ISS's plane: Space-Track NORAD 25544, the element set of %s UTC (SGP4), inclination %.4f deg" % (setep.strftime("%Y-%m-%dT%H:%M:%S"), inc),
        "Atlantis' post-OMS-2 orbit: Space-Track NORAD 31600, the set of %s UTC: %.1f x %.1f nmi above the equatorial radius (mean elements)" % (oset[0].strftime("%Y-%m-%dT%H:%M:%S"), hp, ha),
        "Everything else as sts135-dolilu.json: STS-117 is a first run on the generic model",
    ]
    d["notes"] = [
        "IYD: the ISS's plane at SRB ignition LEADING by %.3f deg, the J2 regression the lower Orbiter gains over the ISS from OMS-2 to Ti (the flown orbit sequence in make_sts117_flight.py ORBITS); --node-lead overrides." % lead,
        "MASSES: orbiter %.0f lb, ET %.0f lb, SRB %.0f lb at SRB ignition (Missions Summary A-8, medium confidence in the column assignment)." % (ORBITER_LB, ET_LB, SRB_LB),
        "NO WIND TABLE: the 2007 Cape sounding was not fetched; the wind table is STS-135's.",
        "OMS 2: TIG = ET separation + %.1f s (ET sep 23:46:50.147, OMS-2 160/00:16:34.2); the ground designs the targets after MECO." % (OMS2_TIG - ET_SEP).total_seconds(),
        "PITCH (THET, message 13) and THROTTLE VELOCITIES (QPOLY/TREF, message 14): STS-134's, the 2026-12-07 re-shaped High-Q first stage (ledger #370), NOT STS-135's old lofted "
        "table (which lofts the ascent ~27 kft at MET 261 s and costs the ECAL pre-bank toward the site, ledger #390).  QPOLY/TREF are STS-134's, not re-read at STS-117's flown throttle times.",
    ]
    slug = ORBITER_LB / FT_LB_G
    dm = slug - 6315.438         # the tape's MASS_ORBITER_LIFTOFF
    for m in d["messages"]:
        if m["op"] in (15, 25):
            for f in m["fields"]:
                n = f.get("name", "")
                if n.startswith("T_GMTLO_REF"):
                    f["D"] = float(round(in_plane)); f["name"] = "T_GMTLO_REF 159/%s (the in-plane time)" % t_in.strftime("%H:%M:%S")
                elif n in ("IY_MIN", "IYD", "IYD_NOM") or n.startswith("IYD_OMS"):
                    f["D"] = pl
                    if n.startswith("IYD_OMS(1)"):
                        f["name"] = "IYD_OMS(1): the ISS plane (PEG 4 flies the present orbit's plane regardless, GGILTV step 31)"
                elif n.startswith("OMS 2:"):
                    f["E"] = [round((OMS2_TIG - ET_SEP).total_seconds(), 1), round(hp, 1), 330.0, 0.0, 0.0]
                    f["name"] = "OMS 2: TIG = ET separation + %.1f s (STS-117: ET sep 23:46:50.147, OMS-2 160/00:16:34.2); placeholders -- the ground designs them for %.1f x %.1f nmi" % ((OMS2_TIG - ET_SEP).total_seconds(), hp, ha)
        elif m["op"] == 96:
            for f in m["fields"]:
                if f.get("name") == "VDMAG":
                    f["E"] = a.vdmag
        elif m["op"] == 37:
            for f in m["fields"]:
                n = f.get("name", "")
                if n in ("M_EMPTY", "MASS_VEHICLE_ET", "ET_LEVEL_SENSOR_MASS", "MASS_ORBITER_LIFTOFF", "OMS_CUTOFF_MASS(1)", "OMS_CUTOFF_MASS(2)", "MBOD_ONE", "MBOD_TWO"):
                    f["E"] = round(f["was"] + dm + ((ET_LB - TAPE_ET_LB) / FT_LB_G if n == "MASS_VEHICLE_ET" else 0.0), 2)
                    f["note"] = "STS-117: orbiter %.0f lb at SRB ignition (Missions Summary A-8); the tape's value moved with it" % ORBITER_LB
                elif n == "ASSIST_OMS_DT":
                    f["E"] = OMS_ASSIST_S
                    f["note"] = "STS-117's OMS assist, 170.4 s (Mission Report)"
    # THE #370 PITCH-TABLE FIX (ledger #390): STS-117's builder copied STS-135's old table; messages 13 (THET) and 14 (QPOLY/TREF) come from the
    # re-shaped STS-134 file, as make_sts081_flight.py does for STS-81 with thet_reshaped()
    d134 = json.load(open(os.path.join(a.out, "sts134-dolilu.json")))
    for i, m in enumerate(d["messages"]):
        if m["op"] in (13, 14):
            d["messages"][i] = copy.deepcopy(next(x for x in d134["messages"] if x["op"] == m["op"]))
    json.dump(d, open(os.path.join(a.out, pre + "dolilu.json"), "w"), indent=1)
    flight = {"name": "sts117", "dolilu": pre + "dolilu.json", "rnp": [2007, 159],
              "epoch": CLOCK_START.strftime("%Y-%m-%dT%H:%M:%S"), "t0": [159, SRB_IGN.hour, SRB_IGN.minute, round(SRB_IGN.second + SRB_IGN.microsecond / 1e6, 3)],
              "gmtlo": [159, SRB_IGN.hour, SRB_IGN.minute, round(SRB_IGN.second + SRB_IGN.microsecond / 1e6 - 3.012, 3)],
              "oms2_dtig": round((OMS2_TIG - ET_SEP).total_seconds(), 1), "oms2_hp": round(hp, 1), "oms2_ha": round(ha, 1), "apsis_eq": True, "oms2_ahead": 174.3,
              "orbiter_kg": round(ORBITER_LB * 0.45359237),
              "reuplink_ops": "11,13,14,15,25,37,39,96",
              "timer_in_imu": True,       # the CRT countdown timer and MET adjust are set in the prelaunch scenarios (the IMU phase), not in COUNT
              "env": {"YAGPC_VEHDYN_ET_LB": "%.0f" % ET_LB, "YAGPC_VEHDYN_SRB_LB": "%.0f" % SRB_LB},
              "notes": ["STS-117 (Mission Report JSC-63978): SRB ignition 159/23:38:04.012; GMTLO 23:38:01.0 gives T-0 at :03.8 (PASS's 2.8 s, see fly_sts134.py).",
                        "Weights: orbiter %.0f lb, ET %.0f, SRB %.0f at SRB ignition (Missions Summary A-8)." % (ORBITER_LB, ET_LB, SRB_LB),
                        "The ISS's plane from Space-Track's NORAD 25544 history; Atlantis' post-OMS-2 orbit from NORAD 31600 (%.1f x %.1f nmi)." % (hp, ha),
                        "oms2_ahead 174.3: STS-81's, an assumption (OMS-2 near apogee).",
                        "OV-104 on OI-30: single-string GPS and the abort-area I-loads come from oi30_iloads (name-carried); there is no reconfig overlay (its cells are OI-34 addresses).",
                        "Made by tools/make_sts117_flight.py%s; do not edit by hand." % ((" --liftoff-shift %g --tag %s: SRB ignition moved later so that the pad is in the target plane at liftoff (what-if; ledger #392)" % (a.liftoff_shift, a.tag)) if a.liftoff_shift else "")]}
    json.dump(flight, open(os.path.join(a.out, pre + "flight.json"), "w"), indent=1)
    print("ISS plane: inc %.4f node(EF) %.4f (lead %+.3f)  element epoch %s  pad off-plane at SRB ign %.3f deg  in-plane %s (%+.0f s)" %
          (inc, node, lead, setep.strftime("%d %H:%M:%S"), off, t_in.strftime("%H:%M:%S"), (t_in - SRB_IGN).total_seconds()))
    print("IYD", pl, " T_GMTLO_REF", round(in_plane), " clock start", CLOCK_START.isoformat())
    print("post-OMS-2: %.1f x %.1f nmi (equatorial) from the %s set" % (hp, ha, oset[0].strftime("%d %H:%M")))


if __name__ == "__main__":
    main()
