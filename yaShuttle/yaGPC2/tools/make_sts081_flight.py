#!/usr/bin/env python3
"""Make STS-81's flight files from STS-135's and STS-134's, the way sts135 was made from sts134.

    tools/make_sts081_flight.py [--archive S16609.txt] [--out DIR]

Writes examples/flights/sts081-flight.json, sts081-dolilu.json and sts081-reconfig.json: the flight
constants fly_sts134.py --flight takes, the DOLILU (launch targeting from MIR's plane, OMS-2 TIG,
masses) and the OPS 1 overlay I-loads (MECO velocity, radius, flight-path angle).  Everything not
changed here is STS-135's (the DOLILU tables shaped for STS-134) -- STS-81 is flown first as a cross-check
flight, as STS-135 was, and the tables retuned by flight.  What is sourced and what is not is said in each
file's notes; the weights are the Missions Summary's Appendix A-6 table (pdf page 278).

Sources: STS-81 Space Shuttle Mission Report (Table I, events; mission summary), Space Shuttle Missions
Summary 2-98 (MECO VI 25,922 fps actual, 25,915 predicted; MECO 8:29.9; post OMS-2 159.9 x 84.9 nmi;
104/104/109 % throttle; MPS Isp tag 453.18 s; fuel bias 884 lb; ET-83 LWT), and Mir's own plane from
the element archive (tools/mir_elements.py).
"""
import argparse
import copy
import datetime
import json
import math
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FLIGHTS = os.path.join(os.path.dirname(os.path.dirname(HERE)), "discretePanel", "examples", "flights")
sys.path.insert(0, HERE)
import mir_elements  # noqa: E402
from mission_reconfig import ibm_long, ibm_short  # noqa: E402

UTC = datetime.timezone.utc
FT = 0.3048
NM_FT = 6076.115
A_PASS_FT = 20925646.3           # PASS's equatorial radius (fly_sts134 / sts134-reconfig notes)
MU_FT = 1.407644e16              # ft^3/s^2

SRB_IGN = datetime.datetime(1997, 1, 12, 9, 27, 22, 984000, tzinfo=UTC)
ET_SEP = datetime.datetime(1997, 1, 12, 9, 36, 14, tzinfo=UTC)
OMS2_TIG = datetime.datetime(1997, 1, 12, 10, 10, 23, 300000, tzinfo=UTC)
# a flight-day start: the vehicle's clock starts 5,187.99 s before SRB ignition on STS-134 and 135
COUNT_LEAD_S = 130.0              # the clock starts this much earlier since the CRT timer and MET adjust moved into the IMU phase (ledger #426), so COUNT still starts at T-19:40
CLOCK_START = SRB_IGN - datetime.timedelta(seconds=5187.99 + COUNT_LEAD_S)
# Space Shuttle Missions Summary, Appendix A-6 (pdf page 278), STS-81 row: orbiter 250,167 lb at SRB ignition (242,178 at
# insertion; landing 215,337), ET 1,663,879 lb and SRBs 1,298,753 (left, the row) and 1,298,212 lb (right, the row beneath) at SRB
# ignition, shuttle total 4,511,011 = their sum.  vehdyn gives both boosters one weight: the mean (until 2026-12-07 the left's for
# both, 541 lb heavy -- ledger #370)
ORBITER_LB = 250167.0
ET_LB = 1663879.0
SRB_LB = (1298753.0 + 1298212.0) / 2
TAPE_ET_LB = 1662224.0           # the tape's default ET, from sts135's MASS_VEHICLE_ET shift (1,657,525 lb gave -146.05 slug)


# THE MECO TARGETS, from the Orbiter's own tracked orbit (planet4589 elements/24700/S24711, NORAD 24711).  The first
# element set is NASA's state 2 s after the OMS-2 cutoff (epoch 012/10:11:12.9): altitude 159.80 nmi above the equatorial
# radius, 25,232.1 ft/s, flight-path angle -0.073 deg, osculating 160.1 x 90.6.  Backing the Mission Report's 75.5 ft/s
# OMS-2 out of it (47.6 s, inertial hold along the velocity) and coasting back in the J2-J4 field gives the coast state
# just after MECO (MET 513.3, the Mission Report's SSME shutdown is MET 511.8): 57.56 nmi, 25,879.7 ft/s, +0.604 deg,
# and before OMS-2 160.0 x 49.4.  The sim's cutoff lands +7.9 ft/s, +0.15 nmi and +0.033 deg from its targets (run9), so
# the targets are those less that bias.  THE MISSIONS SUMMARY'S "MECO CMD 8:29.9, VI 25922 / 25915" ON THE STS-81 PAGE
# ARE STS-80'S, COPIED (the two pages' MECO blocks are identical; STS-80 flew 28.45 deg): the earlier targets (VI
# 25,915, a + 49-53 nmi, 0.5 deg) put MECO 6.6 nmi low and 45 ft/s fast, the post-OMS-2 apsis line 14 deg off and OMS-2
# at 82 ft/s for 75.5.
MECO_VI = 25880.0
# VDMAG, the day-of-launch MECO velocity (DOLILU message 96; the tape's CGGS_V_MAG_MECO_NOM stays MECO_VI, so the volumes and the
# snapshots stamped for them do not change): after the 2026-12-07 engine and weight corrections (ledger #370) the cutoff
# overshoots MECO_VI by 12 ft/s more than run9's bias (resnap P2: Vi 25,890 after tail-off against the tracked 25,878 coasted to
# the same time), which put the coast's apogee at 167.5 nmi; at 25,868, 159.7 (resnap t96; tracked 160.1)
MECO_VDMAG = 25868.0
MECO_ALT_NMI = 57.41
MECO_FPA_DEG = 0.571
# OMS-2's aim, osculating at the cutoff, from the same tracked state (the Missions Summary's 159.9 x 84.9 are mean-element
# heights; 75.5 ft/s from 160.0 x 49.4 reaches the osculating 90.6, not 84.9)
# the angle from the burn to the perigee target: the tracked post-burn true anomaly 187.5 at the epoch, 184.2 at TIG, so ~175.8;
# 174.3 reproduced the tracked phase in run10 (187.4 against 187.5)
OMS2_AHEAD = 174.3
OMS2_HP_OSC = 90.6
OMS2_HA_OSC = 160.1

# THE PLANE LEAD.  Differential nodal regression, J2, Orbiter against Mir (209 nmi circular), integrated over the
# documented orbits (heights above a 6,371 km sphere, perigee x apogee, nmi) from OMS-2 to Ti: 12 Jan 10:10 -> OMS-3
# 13:03 at 84.9 x 159.9 (-0.053 deg); OMS-3 -> OMS-5 (14 Jan 09:10, 44.1 h) at 122.6 x 165.0, the orbit the sim's
# burn table gives after OMS-3 (the report gives none): -0.605 deg; OMS-5 -> OMS-6 (14.5 h) at 142.4 x 209.7:
# -0.099 deg; the last 1.6 h: -0.000.  Total -0.758 deg, the Orbiter's node west of where it was relative to Mir's, so
# the launch plane must lead by that much (the trial-and-error figure of the rendezvous start analysis, 0.76 deg).
NODE_LEAD_DEG = 0.758

# THE LAUNCH PAD IS A CHOICE (--pad): the two pads are 2.6 km apart and flights used both (STS-81 stood on LC-39B; the
# generic software, and STS-134, have LC-39A).  Degrees N, E of the nav base; portview draws the structure round it
# (its PADS hold the ET axis, 9.12 m north), so the truth stack, PASS's navigation (CGGS_NAVBASE_LAT / _LONG on the
# volume) and the scenery agree.  39B's position was measured from the aerial imagery (see portview.PADS).
PADS = {"39a": (28.60844, -80.60409), "39b": (28.62733, -80.62084)}   # the NAV BASE: the ET axis (portview.PADS) less 9.12 m north
PAD = "39b"
# What the volume's nav-base cells hold now (the generic OI-34 tape, LC-39A: .4993115 and -1.4068068 rad) as read out of
# a G16 image by tools/pasvar.py, the cells' "was".
NAVBASE_WAS = {"CGGS_NAVBASE_LAT": ("05b2c", "407FD2DB03C734DD", (133308, 841020)),
               "CGGS_NAVBASE_LONG": ("05b30", "C1168247D0CF0FF3", (133312, 841024))}   # flat halfword positions of each copy (mission_reconfig.load), as the G2 file sts134-gnc-iloads.json has 133309 for LAT+1


def gmt_s(t):
    return (t - datetime.datetime(1997, 1, 1, tzinfo=UTC)).total_seconds() + 86400.0


def mir_plane(archive):
    """(inclination deg, Earth-fixed node east longitude deg at SRB ignition, in-plane GMT)."""
    from sgp4.api import Satrec, jday
    from skyfield.api import load
    sets, _ = mir_elements.read_sets(archive)
    sets.sort(key=lambda s: s[0])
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
    lat, lon = math.radians(PADS[PAD][0]), math.radians(PADS[PAD][1])

    def oop(t):
        ra = math.radians(gst(t)) + lon
        s = [math.cos(lat) * math.cos(ra), math.cos(lat) * math.sin(ra), math.sin(lat)]
        hh = state(SRB_IGN)          # the plane frozen at liftoff, as CGGB_EF_PLANE_SW does
        return math.asin(sum(a * b for a, b in zip(hh, s)))
    lo, hi = 0.0, 900.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if oop(SRB_IGN + datetime.timedelta(seconds=mid)) > 0:
            lo = mid
        else:
            hi = mid
    t_in = SRB_IGN + datetime.timedelta(seconds=lo)
    return inc, node_ef, t_in, c[0], oop(SRB_IGN)


def iyd(inc, node):
    i, o = math.radians(inc), math.radians(node)
    return [round(-math.sin(i) * math.sin(o), 5), round(math.sin(i) * math.cos(o), 5), round(-math.cos(i), 5)]


def meco_radius_for_apogee(ha_nmi, vi, gamma_deg):
    """The MECO radius (ft) at inertial velocity vi (ft/s) and flight-path angle gamma_deg whose coast
    reaches an apogee of ha_nmi above PASS's equatorial radius."""
    ra = A_PASS_FT + ha_nmi * NM_FT
    vt = vi * math.cos(math.radians(gamma_deg))
    lo, hi = A_PASS_FT, ra
    for _ in range(100):
        r = (lo + hi) / 2
        h = r * vt
        en = vi * vi / 2 - MU_FT / r
        a = -MU_FT / (2 * en)
        e = math.sqrt(max(0.0, 1 - h * h / (MU_FT * a)))
        if a * (1 + e) < ra:
            lo = r
        else:
            hi = r
    return (lo + hi) / 2


def words(ws):
    return "".join("%04X" % w for w in ws)


def read_sounding(path):
    rows = []
    for ln in open(path).read().splitlines()[1:]:
        c = [x.strip() for x in ln.split(",")]
        if len(c) < 13 or not c[4] or not c[11] or not c[12]:
            continue
        rows.append(dict(raw=c, h=float(c[4]), dirn=float(c[11]), spd=float(c[12])))
    rows.sort(key=lambda r: r["h"])
    return rows


def uv_fps(r):
    """(east, north) wind in ft/s toward which it blows (the file's direction is where it comes FROM)."""
    sp = r["spd"] / FT
    d = math.radians(r["dirn"])
    return -sp * math.sin(d), -sp * math.cos(d)


def wind_tab(rows):
    """WNDE_TAB, WNDN_TAB at 0/8/18/28/38/48/58/80 kft: the mean over +-1,000 ft, as sts134's."""
    ek, nk = [], []
    for alt in (0, 8, 18, 28, 38, 48, 58, 80):
        lo, hi = max(0.0, (alt - 1.0)) * 1000 * FT, (alt + 1.0) * 1000 * FT
        sel = [r for r in rows if lo <= r["h"] <= hi] or [min(rows, key=lambda r: abs(r["h"] - alt * 1000 * FT))]
        uv = [uv_fps(r) for r in sel]
        ek.append(round(sum(x[0] for x in uv) / len(uv), 1))
        nk.append(round(sum(x[1] for x in uv) / len(uv), 1))
    return ek, nk


def interp_sounding(before, after, w, out):
    """The air at launch: the two balloons' profiles (columns by height) blended, weight w on the later."""
    def at(rows, h, col):
        xs = [r for r in rows if r["raw"][col] not in ("",)]
        for a, b in zip(xs, xs[1:]):
            if a["h"] <= h <= b["h"] and b["h"] > a["h"]:
                t = (h - a["h"]) / (b["h"] - a["h"])
                return float(a["raw"][col]) * (1 - t) + float(b["raw"][col]) * t
        return float(xs[0 if h < xs[0]["h"] else -1]["raw"][col])
    hdr = open(os.path.join(FLIGHTS, "sts081-sounding-72206-1997011211Z.csv")).readline().strip()
    lines = [hdr]
    for r in after:
        h = r["h"]
        v = []
        for col in (3, 5, 6, 7, 8, 9, 10):
            v.append(w * float(r["raw"][col] or 0) + (1 - w) * at(before, h, col))
        u1, v1 = uv_fps(r)
        u0 = [uv_fps({"spd": at(before, h, 12), "dirn": at(before, h, 11)})][0]
        ue, vn = w * u1 + (1 - w) * u0[0], w * v1 + (1 - w) * u0[1]
        spd = math.hypot(ue, vn) * FT
        dirn = (math.degrees(math.atan2(-ue, -vn))) % 360.0
        lines.append("1997-01-12 09:27:23,%s,%s,%.1f,%5d,%5.1f,%5.1f,%5.1f,%3.0f,%3.0f,%.2f,%3.0f,%5.1f" % (
            r["raw"][1], r["raw"][2], v[0], round(h), v[1], v[2], v[3], v[4], v[5], v[6], dirn, spd))
    open(out, "w").write("\n".join(lines) + "\n")


# 2026-12-07 RE-TUNE (ledger #370), applied to STS-135's tables: the pitch table re-shaped (deg added at Vrel lo..hi on the
# PPOLY grid; the last row the further STS-81 flattening to its flown max-q), the throttle velocities and TREF re-read on the
# simulated vehicle, the bucket I-load 67 raised by adaptive throttling to the flown 70.
CAPE_SOUNDING = "sts081-sounding-74794-1997011209Z.csv"
PPOLY = [0, 118.45, 287.5, 330.05, 460, 603.75, 747.5, 862.5, 977.5, 1063.75, 1138.5, 1259.25, 1351.25, 1436.35, 1523.75,
         1610, 1696.25, 1771, 1897.5, 2012.5, 2127.5, 2300, 2530, 2760, 3105, 3450, 4025, 4370, 4715, 5750]
THET_DELTAS = [(330, 1140, -3.0), (1259, 1437, -4.0), (1523, 2128, -7.0), (2299, 2301, -3.0), (2529, 3451, 2.5),
               (4024, 4371, 0.5), (600, 1700, -0.5)]
QPOLY = (66.0, 775.0, 1470.0, 10000.0)
TREF = 20.96


def thet_reshaped(tab):
    out = [tab[0]]
    for i, v in enumerate(tab[1:], 1):
        d = sum(x for lo, hi, x in THET_DELTAS if lo <= PPOLY[i] <= hi)
        out.append(round(math.tan(math.radians(4 * math.degrees(math.atan(v)) + d) / 4), 6))
    return out


def main():
    global PAD
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--archive", default=os.path.expanduser("~/Desktop/Shuttle Stuff/S16609.txt"))
    ap.add_argument("--out", default=FLIGHTS)
    ap.add_argument("--orbiter-lb", type=float, default=ORBITER_LB)
    ap.add_argument("--oms-assist-dt", type=float, default=0.0, help="ASSIST_OMS_DT, s: 0 = no OMS assist, as flown (the Missions Summary, pdf p. 127, makes STS-90 the first to use it); the tape's STS-134 value is 109")
    ap.add_argument("--node-lead", type=float, default=NODE_LEAD_DEG, help="deg the launch plane's node leads (is east of) Mir's at SRB ignition: the lower Orbiter's node regresses faster than Mir's, so by Ti (015 01:14) the planes coincide only if the launch plane led; the J2 integral over the documented orbits is %.3f deg (see NODE_LEAD_DEG); 0 = launch into Mir's plane as it was" % NODE_LEAD_DEG)
    ap.add_argument("--apogee-trim", type=float, default=-6.9, help="nmi added to the 159.9 nmi MECO apogee aim: run 2 (VI aim 25,915) came out 6.7 nmi high after OMS-2 (166.6 vs 159.9), so the aim is lowered by that")
    ap.add_argument("--pad", choices=sorted(PADS), default=PAD, help="launch pad: 39b (STS-81's, the default) or 39a")
    a = ap.parse_args()
    PAD = a.pad
    inc, node, t_in, setep, off = mir_plane(a.archive)
    node += a.node_lead
    pl = iyd(inc, node)
    in_plane = gmt_s(t_in)
    d135 = json.load(open(os.path.join(a.out, "sts135-dolilu.json")))
    d = copy.deepcopy(d135)
    d["flight"] = "STS-81, Atlantis, LC-%s, 1997-01-12 09:27:23 UTC" % PAD.upper()
    d["sources"] = [
        "STS-81 Space Shuttle Mission Report: Table I (SRB ignition 012:09:27:22.984, MECO 09:35:55, ET separation 09:36:14, OMS-2 TIG 10:10:23.3); Missions Summary NASA/TM-2011-216142 p. 2-98 (MECO VI 25,922 actual / 25,915 predicted, MECO cmd 8:29.9, 104/104/109%, ET-83 LWT, post OMS-2 159.9 x 84.9 nmi, launch window 6m59s, Mir planar/phase window)",
        "Mir's plane: the element set of %s UTC from S16609.txt (tools/mir_elements.py), inclination %.4f deg" % (setep.strftime("%Y-%m-%dT%H:%M:%S"), inc),
        "Everything else as sts135-dolilu.json, which is as sts134-dolilu.json: STS-81 is flown first as a cross-check flight",
    ]
    d["notes"] = [
        "A CROSS-CHECK FLIGHT, as STS-135: the vehicle model and first-stage tables were built for STS-134; flown with them to see which differences from the real flight are the model's.  The first run will show how far the yaw, pitch and throttle tables are off; retune by flight.",
        "IYD: MIR's plane at SRB ignition LEADING by the J2 regression the lower Orbiter will have gained by Ti (NODE_LEAD_DEG in make_sts081_flight.py; --node-lead 0 for Mir's plane as it was), Earth-fixed: inclination %.4f deg, node %.4f deg east (RAAN of date less GMST); IYD = (-sin i sin node, sin i cos node, -cos i), the form sts134/135's use.  The pad (39B) is %.2f deg off this plane at SRB ignition and in plane at 1997 day 12 GMT %s (T_GMTLO_REF), about %d s later: the flown launch was at the opening of the 6m59s planar window, so the window closed about when the pad passed through the plane." % (inc, node, math.degrees(off), t_in.strftime("%H:%M:%S"), (t_in - SRB_IGN).total_seconds()),
        "MASSES: the Space Shuttle Missions Summary's Appendix A-6 weight table (pdf page 278), STS-81 row: orbiter %.0f lb at SRB ignition (242,178 at insertion), ET 1,663,879 lb, SRB 1,298,753 lb, shuttle total 4,511,011 lb.  The first run used an estimate of 242,000 lb and MECO came 7 s early." % a.orbiter_lb,
        "NO WIND TABLE YET: add message 11 from the 1997-01-12 Cape sounding (74794) before this is flown for comparison; until then PASS indexes its first-stage tables with the tape's default wind.",
        "OMS 2: TIG = ET separation + %.1f s (ET sep 09:36:14, OMS-2 10:10:23.3); pre-flight targets are placeholders -- the ground designs them after MECO for 159.9 x 84.9 nmi (75.5 ft/s flown)." % (OMS2_TIG - ET_SEP).total_seconds(),
    ]
    slug = a.orbiter_lb / 32.174
    dm = slug - 6315.438         # the tape's MASS_ORBITER_LIFTOFF
    for m in d["messages"]:
        if m["op"] in (15, 25):
            for f in m["fields"]:
                n = f.get("name", "")
                if n.startswith("T_GMTLO_REF"):
                    f["D"] = float(round(in_plane)); f["name"] = "T_GMTLO_REF 012/%s (the in-plane time)" % t_in.strftime("%H:%M:%S")
                elif n in ("IY_MIN", "IYD", "IYD_NOM") or n.startswith("IYD_OMS"):
                    f["D"] = pl
                    if n.startswith("IYD_OMS(1)"):
                        f["name"] = "IYD_OMS(1): the Mir plane (PEG 4 flies the present orbit's plane regardless, GGILTV step 31)"
                elif n.startswith("OMS 2:"):
                    f["E"] = [round((OMS2_TIG - ET_SEP).total_seconds(), 1), 84.9, 330.0, 0.0, 0.0]
                    f["name"] = "OMS 2: TIG = ET separation + %.1f s (STS-81: ET sep 09:36:14, OMS-2 TIG 10:10:23.3); placeholders -- the ground designs them for 159.9 x 84.9 nmi" % (OMS2_TIG - ET_SEP).total_seconds()
        elif m["op"] == 14:
            # THROTTLE VELOCITIES: the Vrel (ft/s) on the simulated vehicle at the flown throttle times (Mission Report Table I:
            # up to 104 % at T+4.2 s, down to 70 % at T+31.1 s, up to 104 % at T+60.7 s; the vehicle's Vrel at those times in
            # the STS-81 runs, sts081 run4: 31.1 s 770 ft/s, 60.7 s 1447 ft/s, T+4.2 about 66)
            m["fields"][0]["E"] = list(QPOLY)
            m["fields"][0]["name"] = ("QPOLY(1-4): Vrel at STS-81's flown throttle times T+4.2, 31.1, 60.7 s (Mission Report Table I) on the "
                                      "simulated vehicle -- re-read 2026-12-07 on the re-shaped pitch table, the flight base axial force and "
                                      "STS-81's measured SRB impulse gates (ledger #370)")
            m["fields"][1]["E"] = TREF
            m["fields"][1]["name"] = ("TREF_ADJUST: set so adaptive throttling raises the 67%% bucket I-load to the flown 70%%: +ROUND(THRT_FACL "
                                      "4500 x TDEL / (QPOLY3 - QPOLY2)) = +3 needs TDEL 0.40-0.56 s on our QPOLY spacing, and guidance's first "
                                      "look past 488 ft/s jitters ~0.16 s with its cycle phase.  The flight's TDEL was +0.238 in PASS's sign "
                                      "(Missions Summary -0.04 P / -0.238 A, printed with the opposite sign), which gives +3 only with a spacing "
                                      "<= 428 ft/s: the bucket level is matched, the TDEL is not (ledger #370)")
        elif m["op"] == 13:
            f = m["fields"][0]
            f["E"] = thet_reshaped(f["E"])
            f["name"] = ("THET(1,1-30), tan(theta/4): STS-135's (= STS-134's 2026-10 table) RE-SHAPED 2026-12-07 (ledger #370): %s deg at "
                         "Vrel lo-hi ft/s on the tape's PPOLY grid; the old table's rise to 78.8 deg near Vrel 1,280-1,696 lofted the "
                         "first stage (max-q 645 psf; flown 719).  THET is applied before the yaw turn and load relief, so it runs above "
                         "the flown pitch." % ", ".join("%+g at %g-%g" % (d, lo, hi) for lo, hi, d in THET_DELTAS))
        elif m["op"] == 39:
            m["fields"][0]["I"] = [104, 67, 104, 104]
            m["fields"][0]["name"] = ("THROT(1-4): 104, 67, 104, 104 -- the bucket I-load is 67, STS-81's PREDICTED profile (Missions Summary: "
                                      "predicted 100/104/104/67/104, actual 100/104/104/70/104): adaptive throttling raised it to 70 on the day "
                                      "(TREF above), as it does here")
        elif m["op"] == 96:
            for f in m["fields"]:
                if f.get("name") == "VDMAG":
                    f["E"] = MECO_VDMAG
        elif m["op"] == 37:
            for f in m["fields"]:
                n = f.get("name", "")
                if n in ("M_EMPTY", "MASS_VEHICLE_ET", "ET_LEVEL_SENSOR_MASS", "MASS_ORBITER_LIFTOFF", "OMS_CUTOFF_MASS(1)", "OMS_CUTOFF_MASS(2)", "MBOD_ONE", "MBOD_TWO"):
                    f["E"] = round(f["was"] + dm + ((ET_LB - TAPE_ET_LB) / 32.174 if n == "MASS_VEHICLE_ET" else 0.0), 2)
                    f["note"] = "STS-81: orbiter %.0f lb at SRB ignition (Missions Summary A-6); the tape's value moved with it" % a.orbiter_lb
                elif n == "ASSIST_OMS_DT":
                    f["E"] = a.oms_assist_dt
                    f["note"] = "STS-81 flew no OMS assist (Missions Summary, pdf p. 127: STS-90 the first); the tape's is 109 s"
    # the air: Cape Canaveral's own balloon (74794), from NOAA's IGRA (the Wyoming archive lacks 1997): the 09Z sounding of
    # launch morning, 27 min before SRB ignition, converted by tools/igra_to_csv.py -- the last balloon before liftoff, so both
    # the truth's air and PASS's wind table, as STS-134's (until 2026-12-07 Jacksonville's 72206, 240 km away; ledger #370)
    s1 = read_sounding(os.path.join(a.out, CAPE_SOUNDING))
    ek, nk = wind_tab(s1)
    d["messages"].append({"op": 11, "name": "wind table (WNDE_TAB, WNDN_TAB)", "fields": [
        {"E": ek, "name": "WNDE_TAB(1-8), ft/s toward east, at ALT_WND 0/8/18/28/38/48/58/80 kft: Cape Canaveral 74794 of 1997-01-12 09Z (NOAA IGRA, tools/igra_to_csv.py), the last balloon before liftoff, averaged over +-1,000 ft"},
        {"E": nk, "name": "WNDN_TAB(1-8), ft/s toward north, the same sounding"}]})
    d["notes"][3] = "Message 11, the wind table: Cape Canaveral's (74794) balloon of 1997-01-12 09Z from NOAA's IGRA (the Wyoming archive lacks 1997), the last before liftoff; the truth flies the same profile (%s).  It was Jacksonville's (72206) until 2026-12-07." % CAPE_SOUNDING
    json.dump(d, open(os.path.join(a.out, "sts081-dolilu.json"), "w"), indent=1)
    # the flight file
    f135 = json.load(open(os.path.join(a.out, "sts135-flight.json")))
    t0 = [12, 9, 27, 22.984]
    flight = {"name": "sts081", "dolilu": "sts081-dolilu.json", "rnp": [1997, 12],
              "epoch": CLOCK_START.strftime("%Y-%m-%dT%H:%M:%S"), "t0": t0, "gmtlo": [12, 9, 27, 20.0],
              "oms2_dtig": round((OMS2_TIG - ET_SEP).total_seconds(), 1), "oms2_hp": OMS2_HP_OSC, "oms2_ha": OMS2_HA_OSC, "apsis_eq": True, "oms2_ahead": OMS2_AHEAD,
              "orbiter_kg": round(a.orbiter_lb * 0.45359237),
              "reuplink_ops": "11,13,14,39,96",
              "timer_in_imu": True,       # the CRT countdown timer and MET adjust are set in the prelaunch scenarios (the IMU phase), not in COUNT (ledger #426)
              "env": {"YAGPC_VEHDYN_ET_INERT_LB": "66353", "YAGPC_VEHDYN_SSME_ISP": "453.18", "YAGPC_VEHDYN_SRB_PC50_S": "120.41", "YAGPC_VEHDYN_FUEL_BIAS_LB": "884",
                      "YAGPC_VEHDYN_SOUNDING": CAPE_SOUNDING, "YAGPC_SSME_K104": "104",
                      "YAGPC_VEHDYN_SRB_ISP": "268.6", "YAGPC_VEHDYN_SRB_IAT": "296.885",
                      "YAGPC_VEHDYN_SRB_I20": "64.31", "YAGPC_VEHDYN_SRB_I60": "173.75",
                      "YAGPC_VEHDYN_PAD_ALT": "64.1" if PAD == "39b" else "62.0", "NSTS_PAD": "lc" + PAD,
                      "YAGPC_VEHDYN_ET_LB": "%.0f" % ET_LB, "YAGPC_VEHDYN_SRB_LB": "%.0f" % SRB_LB},
              "notes": ["STS-81 (Mission Report Table I; Missions Summary p. 2-98): SRB ignition 012/09:27:22.984; GMTLO 09:27:20 gives T-0 at :22.8 (PASS's 2.8 s, see fly_sts134.py).",
                        "Weights (Missions Summary A-6, pdf page 278): orbiter %.0f lb, ET 1,663,879, SRB 1,298,753 at SRB ignition; SSME Isp tag 453.18 s and fuel bias 884 lb from the Missions Summary p. 2-98." % a.orbiter_lb,
                        "Air: Cape Canaveral's (74794) 1997-01-12 09Z balloon, 27 min before SRB ignition, from NOAA's IGRA (tools/igra_to_csv.py; the Wyoming archive lacks 1997; it was Jacksonville's until 2026-12-07).  Pad: LC-%s (--pad; STS-81 stood on 39B, the default; 39A is 2.6 km away): vehdyn's stack (YAGPC_VEHDYN_PAD_LAT/LON, set for 39B only: unset is 39A) and PASS's nav-base I-loads (CGGS_NAVBASE_LAT/LONG cells in sts081-reconfig.json) are at the same place, and portview draws that pad (NSTS_PAD); the height is the pad's: 64.1 m for 39B (55 ft), 62.0 m for 39A (48 ft)." % PAD.upper() + "",
                        "SSME Isp 453.18 s, the MPS tag value (Mission Report): vehdyn sets the flow from it, as STS-134's from its tag 452.07.  The report's flight-derived 453.59 s came from the measured acceleration at the PREDICTED flow, i.e. 0.09%% more thrust, not less flow; flying 453.59 as the flow made the engines draw 0.09%% too little and MECO 0.28 s later (runs s81cape4 513.12 vs s81tag 512.84).  The thrust half (+0.09%%) moves MECO 0.08 s more (s81thr), within run noise, and is not modelled (ledger #370).",
                        "SSMEs: the 104 command at 104.0%% (YAGPC_SSME_K104): before STS-89 the reports say 'Throttle up to 104 Percent' (STS-81's Mission Report; Phase II engines).",
                        "RSRM (Mission Report, RSRM propulsion performance): vacuum Isp actual 268.2 / 269.0 s (mean 268.6), I-AT 296.55 / 297.22 Mlbf s (mean 296.885), impulse gates I-20 64.35 / 64.27 (mean 64.31), I-60 173.53 / 173.97 (mean 173.75): YAGPC_VEHDYN_SRB_ISP / _IAT / _I20 / _I60.",
                        "ET-83 (an LWT) dry weight 66,353 lb: the one LWT the Missions Summary weighed (STS-89's ET, App. A note); was the 66,000 lb nominal (ledger #370).",
                        "reuplink_ops: the DOLILU messages a snapshot launch re-uplinks before OPS 101 (fly_sts134 --reuplink): the ones changed since the snapshots were captured.",
                        "Made by tools/make_sts081_flight.py; do not edit by hand."]}
    if PAD != "39a":                 # 39A is vehdyn's own default (and the tape's): only another pad is given
        flight["env"]["YAGPC_VEHDYN_PAD_LAT"] = "%.5f" % PADS[PAD][0]
        flight["env"]["YAGPC_VEHDYN_PAD_LON"] = "%.5f" % PADS[PAD][1]
    json.dump(flight, open(os.path.join(a.out, "sts081-flight.json"), "w"), indent=1)
    # the OPS 1 overlay: the MECO targets
    rc = json.load(open(os.path.join(a.out, "sts134-reconfig.json")))
    rc["flight"] = "STS-81, Atlantis"
    vi = MECO_VI
    gam = MECO_FPA_DEG
    r_ft = A_PASS_FT + MECO_ALT_NMI * NM_FT        # (--apogee-trim is no longer used: the radius is the tracked one)
    alt = (r_ft - A_PASS_FT) / NM_FT
    rc["notes"] = ["STS-81 MECO targets: VI 25,915 ft/s (predicted; 25,922 flown, Missions Summary 2-98), the tape's flight-path angle 0.5 deg (STS-81's value NOT found), and the radius that makes the coast's apogee 159.9 nmi, the post OMS-2 apogee (OMS-2 at apogee raises the perigee): %.2f nmi above PASS's equatorial radius.  104%% throttle as STS-134 (K_CMD 104).  The rest as sts134-reconfig.json." % alt]
    for c in rc["cells"]:
        # the volume this goes on already carries STS-134's overlay (the KSC6 lineage, tools/mission_reconfig.py): what
        # the cell holds now is STS-134's value, so that is its "was"
        for k in ("E", "H"):
            if k in c:
                c["was"] = c[k]
                break
        if c["name"] == "CGGS_V_MAG_MECO_NOM":
            c["E"] = vi
        elif c["name"] in ("CGGS_RAD_MECO_NOM", "CGGV_RAD_MECO"):
            c["H"] = words(ibm_long(r_ft)); c["value"] = "%.0f ft = a + %.2f nmi (the tracked MECO altitude less the sim's cutoff bias, see MECO_ALT_NMI; tape 21,290,308 = a + 60.02 nmi)" % (r_ft, alt)
        elif c["name"] == "CGGS_FPA_MECO_NOM":
            c["H"] = words(ibm_short(math.radians(gam))); c["value"] = "%.3f deg: the tracked flight-path angle less the sim's cutoff bias (MECO_FPA_DEG; the tape's is 0.5)" % gam
    # PASS's navigation starts where the truth stack stands: the nav-base latitude and longitude (radians, long floats)
    for nm, val in (("CGGS_NAVBASE_LAT", math.radians(PADS[PAD][0])), ("CGGS_NAVBASE_LONG", math.radians(PADS[PAD][1]))):
        addr, was, flats = NAVBASE_WAS[nm]
        # both copies of the GNC common block on the volume, placed by "flat": the one-sided context search cannot
        # place LONG (a load-block boundary), and "was" still refuses a different build
        rc["cells"] = [c for c in rc["cells"] if c["name"] != nm] + [
            {"name": nm, "config": "G16", "addr": addr, "flat": f, "H": words(ibm_long(val)), "was": was,
             "value": "%.6f rad = LC-%s (%.5f deg); the generic tape holds LC-39A's" % (val, PAD.upper(), math.degrees(val))}
            for f in flats]
    # OV-104 flew STS-81 with no GPS installed: CGBGPS.hal:158 INITIAL(3) is OV-105's.  With 3, SPEC 50 items 19-21 (TACAN AUTO /
    # INHIBIT / FORCE) are an ILLEGAL ENTRY (GKFHOR.hal:625) and PASS never takes TACAN fixes (STS-81 TALs crashed 14-41 kft short
    # until this was 0).  Re-validated 2026-12-01 across the mainline (launch, rendezvous to hard mate, undock to landing).
    rc["cells"] = [c for c in rc["cells"] if c["name"] != "CGNV_NUM_GPS_INSTALLED"] + [
        {"name": "CGNV_NUM_GPS_INSTALLED", "config": "G16", "addr": "064f4", "H": "0000", "was": "0003",
         "value": "0: OV-104 had no GPS in 1997 (the tape's 3 is OV-105's); with 3 TACAN AUTO is illegal"}]
    json.dump(rc, open(os.path.join(a.out, "sts081-reconfig.json"), "w"), indent=1)
    print("Mir plane: inc %.4f node(EF) %.4f  pad off-plane at SRB ign %.3f deg  in-plane %s (+%.0f s)" % (inc, node, math.degrees(off), t_in.strftime("%H:%M:%S"), (t_in - SRB_IGN).total_seconds()))
    print("IYD", pl, " T_GMTLO_REF", round(in_plane), " clock start", CLOCK_START.isoformat(), " MECO radius %.0f ft = a + %.2f nmi" % (r_ft, alt))


if __name__ == "__main__":
    main()
