#include "vehdyn.h"

#include <errno.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <time.h>

#include "envcache.h"
#include "eiumodel.h"
#include "mecmodel.h"

/* =====================================================================
 * THE JETS.
 *
 * Positions are Orbiter structural coordinates in inches -- Xo increasing
 * aft from a point ahead of the nose (the nose is at Xo 238), Yo to the
 * right, Zo up -- and converted below to body axes about the centre of
 * gravity.  27 of the 38 primaries are MEASURED: Table 2-1 of "Space Shuttle
 * Orbiter Reaction Control System Interactions With the Vehicle Flow Field"
 * (test IA148, configuration 102 lines), decoded against the Draper "RCS Jet
 * Locations and Plume Directions" figure (from STS 81-0009).  The rest are
 * ESTIMATED from symmetry and the figures and marked so; they are the
 * forward-firing F1F/F2F/F3F, the aft-firing L1A/L3A/R1A/R3A, L1L/R1R (a
 * dummy nozzle in the test), F2R/F4R (mirrors of F1L/F3L) and the six
 * verniers.  JSC-19350, the I-load document that has the true values, is not
 * available.
 *
 * DIRECTION, MAGNITUDE AND POINT ARE PASS'S OWN (2026-10-09,
 * ~/workspace/pass-run/rndz/rcs-jet-geometry-findings.md).  The on-orbit DAP
 * holds the jets' geometry per GROUP, not per jet: GCQORB's K-loads
 * CGCS_REF_FORCE (lbf, body axes) and CGCS_REF_TORQUE (about CGCS_REF_CG
 * Xo 1076.7 Zo 375), 14 primary groups and the 6 verniers (FSSR STS
 * 83-0009-34 Tables 4.2.2.2.1-4/-4b), identical in our tape and every DASS
 * G2 dump.  Each jet carries its group's REF_FORCE (fx, fy, fz) -- the cant
 * and nozzle scarfing (JSC-10511 Rev A p. 7-11): the X jets 10 deg toward
 * +Z, the forward down-firers 44 deg outboard, the aft down-firers 32 deg
 * with an aft component -- and its position is the point that makes the
 * group's torque PASS's ("eff" in the findings).  The magnitudes are PASS's
 * effective ones (aft down-firers 691 lbf, L5D/R5D 14.3), which the findings
 * read, without a document saying so, as plume impingement; the propellant
 * flow stays the nominal 870/24 lbf over Isp.  Before this every jet fired
 * along a pure axis and LOW Z, which takes its +Z from the X jets' cant,
 * pushed the Orbiter toward its target (Mac-portview, 2026-10-09).
 * Body axes: +X forward, +Y right, +Z down.
 *
 * The fire bit is the jet's place in its MDM's B word (GRORCS.hal:138-151,
 * GRRRCS.hal:283-373, GP1ORB.hal:104-108).
 * ===================================================================== */
typedef struct {
    const char *name;
    char mdm;            /* 'F' forward, 'A' aft */
    int unit;            /* MDM 1-4 */
    uint16_t bit;
    double xo, yo, zo;   /* inches, Orbiter structural: PASS's effective point */
    bool vernier;
    bool estimated;
    double fx, fy, fz;   /* lbf, body axes: PASS's REF_FORCE of the jet's group */
} Jet;

static const Jet JETS[VEHDYN_NJETS] = {
    /* forward module */
    { "F1F", 'F', 1, 0x8000, 325.1, -14.0, 390.6, false, true, -875.12, 0.00, 150.87 },
    { "F1L", 'F', 1, 0x4000, 363.7, -69.6, 366.3, false, false, -20.98, 870.34, 0.52 },
    { "F1U", 'F', 1, 0x2000, 350.9, -14.1, 413.3, false, false, -31.90, 0.00, 873.49 },
    { "F1D", 'F', 1, 0x1000, 341.5, -64.6, 357.5, false, false, -24.80, 612.53, -639.37 },
    { "F2F", 'F', 2, 0x8000, 325.1, 14.0, 390.6, false, true, -875.12, 0.00, 150.87 },
    { "F2R", 'F', 2, 0x4000, 363.7, 69.6, 366.3, false, true, -20.98, -870.34, 0.52 },
    { "F2U", 'F', 2, 0x2000, 350.9, 14.1, 413.3, false, false, -31.90, 0.00, 873.49 },
    { "F2D", 'F', 2, 0x1000, 341.5, 64.6, 357.5, false, false, -24.80, -612.53, -639.37 },
    { "F4R", 'F', 3, 0x8000, 365.7, 71.5, 352.2, false, true, -20.98, -870.34, 0.52 },
    { "F4D", 'F', 3, 0x4000, 355.5, 68.7, 358.4, false, false, -24.80, -612.53, -639.37 },
    { "F5L", 'F', 3, 0x2000, 328.1, -61.5, 348.4, true, true, -0.80, 17.01, -17.61 },
    { "F5R", 'F', 3, 0x1000, 328.1, 61.5, 348.4, true, true, -0.80, -17.01, -17.61 },
    { "F3F", 'F', 4, 0x8000, 325.1, 0.0, 392.6, false, true, -875.12, 0.00, 150.87 },
    { "F3L", 'F', 4, 0x4000, 365.7, -71.5, 352.2, false, false, -20.98, 870.34, 0.52 },
    { "F3U", 'F', 4, 0x2000, 350.9, 0.0, 414.2, false, false, -31.90, 0.00, 873.49 },
    { "F3D", 'F', 4, 0x1000, 355.5, -68.7, 358.4, false, false, -24.80, 612.53, -639.37 },
    /* aft: FA1 */
    { "L1A", 'A', 1, 0x8000, 1564.6, -137.0, 482.2, false, true, 856.78, 0.00, 151.12 },
    { "L1L", 'A', 1, 0x4000, 1574.3, -149.5, 456.5, false, true, 1.30, 869.81, -11.74 },
    { "L1U", 'A', 1, 0x2000, 1555.2, -123.9, 498.9, false, false, 0.00, 39.33, 871.13 },
    { "R1A", 'A', 1, 0x1000, 1564.6, 137.0, 482.2, false, true, 856.78, 0.00, 151.12 },
    { "R1R", 'A', 1, 0x0800, 1561.3, 149.5, 456.5, false, true, 1.30, -869.81, -11.74 },
    { "R1U", 'A', 1, 0x0400, 1555.2, 123.9, 498.9, false, false, 0.00, -39.33, 871.13 },
    { "L5D", 'A', 1, 0x0200, 1568.8, -109.1, 419.7, true, true, 3.91, 4.34, -13.05 },
    { "L5L", 'A', 1, 0x0100, 1565.0, -149.9, 459.0, true, true, 0.00, 23.99, -0.60 },
    /* FA2 */
    { "L3A", 'A', 2, 0x8000, 1564.6, -137.0, 467.2, false, true, 856.78, 0.00, 151.12 },
    { "L3L", 'A', 2, 0x4000, 1561.3, -149.5, 456.5, false, false, 1.30, 869.81, -11.74 },
    { "L3D", 'A', 2, 0x2000, 1558.0, -113.0, 434.5, false, false, 196.01, 305.11, -588.66 },
    { "R3A", 'A', 2, 0x1000, 1564.6, 137.0, 467.2, false, true, 856.78, 0.00, 151.12 },
    { "R3R", 'A', 2, 0x0800, 1548.3, 149.5, 456.5, false, false, 1.30, -869.81, -11.74 },
    { "R3D", 'A', 2, 0x0400, 1558.0, 113.0, 434.5, false, false, 196.01, -305.11, -588.66 },
    { "R5R", 'A', 2, 0x0200, 1565.0, 149.9, 459.0, true, true, 0.00, -23.99, -0.60 },
    { "R5D", 'A', 2, 0x0100, 1568.8, 109.1, 419.7, true, true, 3.91, -4.34, -13.05 },
    /* FA3 */
    { "L2L", 'A', 3, 0x8000, 1548.3, -149.5, 456.5, false, false, 1.30, 869.81, -11.74 },
    { "L2U", 'A', 3, 0x4000, 1542.2, -123.9, 498.9, false, false, 0.00, 39.33, 871.13 },
    { "L2D", 'A', 3, 0x2000, 1544.9, -113.9, 456.1, false, false, 196.01, 305.11, -588.66 },
    { "R2R", 'A', 3, 0x1000, 1535.4, 149.5, 456.5, false, false, 1.30, -869.81, -11.74 },
    { "R2U", 'A', 3, 0x0800, 1542.2, 123.9, 498.9, false, false, 0.00, -39.33, 871.13 },
    { "R2D", 'A', 3, 0x0400, 1544.9, 113.9, 456.1, false, false, 196.01, -305.11, -588.66 },
    /* FA4 */
    { "L4L", 'A', 4, 0x8000, 1535.3, -149.5, 456.5, false, false, 1.30, 869.81, -11.74 },
    { "L4U", 'A', 4, 0x4000, 1529.2, -123.9, 498.9, false, false, 0.00, 39.33, 871.13 },
    { "L4D", 'A', 4, 0x2000, 1532.0, -114.5, 429.3, false, false, 196.01, 305.11, -588.66 },
    { "R4R", 'A', 4, 0x1000, 1522.3, 149.5, 456.5, false, false, 1.30, -869.81, -11.74 },
    { "R4U", 'A', 4, 0x0800, 1529.2, 123.9, 498.9, false, false, 0.00, -39.33, 871.13 },
    { "R4D", 'A', 4, 0x0400, 1532.0, 114.5, 429.3, false, false, 196.01, -305.11, -588.66 },
};

/* THRUST AND SPECIFIC IMPULSE.  Primary 870 lbf (TD0340 RCS training manual;
 * the flight software's own nominal is 877.2 lbf, CGGC01.hal:662) = 3870 N;
 * vernier 24 lbf = 106.8 N.  Vacuum Isp: primary 280 s, vernier 228 s --
 * published nominal values, not from the flight software. */
#define LBF_N            4.4482216152605
#define JET_PRI_N        (870.0 * LBF_N)
#define JET_VER_N        (24.0 * LBF_N)
#define ISP_PRI_S        280.0
#define ISP_VER_S        228.0
#define G0               9.80665
#define IN_M             0.0254
#define VD_PI            3.14159265358979323846

/* =====================================================================
 * MASS PROPERTIES.  An on-orbit Orbiter WITHOUT its RCS propellant, then
 * the three RCS modules' propellant as point masses at their tanks.
 *
 * Dry: 100,000 kg about a centre of gravity at Xo 1100, Yo 0, Zo 375 --
 * typical on-orbit values -- with principal inertias 1.29e6, 9.68e6,
 * 1.01e7 kg m^2 (the textbook on-orbit figures) and no products of inertia.
 * RCS propellant: about 1,460 kg usable per module (forward, left pod,
 * right pod), oxidizer and fuel together, at Xo 375 Zo 400 forward and
 * Xo 1510 Yo -/+105 Zo 465 in the pods.  ALL APPROXIMATE; they set the
 * scale of the response, not its form, and are meant to be replaced by
 * better numbers as they are found.
 * ===================================================================== */
#define DRY_MASS_KG      100000.0
/* YAGPC_VEHDYN_ORBITER_KG: a flight's orbiter at liftoff, kg, payload and
 * full OMS and RCS included (STS-134: 121,826 kg, JSC 37461 / spacefacts);
 * the dry mass is what is left after the propellant modelled below. */
static double dryKg = DRY_MASS_KG;
#define DRY_CG_XO        1100.0
#define DRY_CG_ZO        375.0
#define DRY_IXX          1.29e6
#define DRY_IYY          9.68e6
#define DRY_IZZ          1.01e7
/* THE RCS PROPELLANT LOADED, oxidizer and fuel together, lb, forward / left /
 * right: STS-134 Space Shuttle Mission Report p. 38, "RCS PROPELLANT LOADING",
 * the advertised loads: forward 1,178.5 ox + 728.1 fuel, left 1,525.0 + 961.6,
 * right 1,523.7 + 961.8.  The forward module is not full: the report's gauge
 * calculation reads 70.5 / 69.3 percent for it and 100.6 / 100.7 for the aft
 * pods, so the O3 quantity at liftoff is 70 / 101 / 101, not 100 / 100 / 100.
 * (SCOM 2.23 gives the full load as 1,464 lb ox + 923 lb fuel a module.)  This
 * was 1,460 kg for each: the oxidizer's pounds as kilograms, the fuel left out. */
static const double RCS_LOAD_LB[3] = { 1178.5 + 728.1, 1525.0 + 961.6, 1523.7 + 961.8 };
static const double RCS_GAUGE_PCT0[3] = { 69.9, 100.7, 100.6 };
#define LB_KG            0.45359237
#define RCS_LOAD_KG(k)   (RCS_LOAD_LB[k] * LB_KG)

/* THE OMS PROPELLANT, modules 3 (left pod) and 4 (right): "1% OMS = 130
 * lb/side" (SCOM 2.18), so 13,000 lb = 5,897 kg a pod at 100%, as a point
 * mass at the pod's tanks -- the position ESTIMATED, forward of and level
 * with the engines. */
/* THE OMS LOADED, oxidizer and fuel together, lb, left / right pod: the Mission
 * Report p. 44, "PROPELLANT USAGE DATA", loaded lbm 7,701 + 4,660 and 7,707 +
 * 4,640 -- 95 percent of the gauge's full, which is 12,950 lb a pod (the same
 * page: 267.56 lb of interconnect usage is 2.066 percent; SCOM: 1 percent =
 * 130 lb, 80 ox + 50 fuel).  This was 13,000 lb, full, in each. */
static const double OMS_LOAD_LB[2] = { 7701.0 + 4660.0, 7707.0 + 4640.0 };
#define OMS_GAUGE_FULL_LB 12950.0
#define NMOD             5

static const double TANK_XYZ[NMOD][3] = {  /* inches, Orbiter structural */
    {  375.0,    0.0, 400.0 },
    { 1510.0, -105.0, 465.0 },
    { 1510.0,  105.0, 465.0 },
    { 1400.0,  -88.0, 480.0 },
    { 1400.0,   88.0, 480.0 },
};

/* =====================================================================
 * THE OMS ENGINES.  6,087 lbf (27.08 kN) each, CGGS_OMS_THRUST_NOM; exhaust
 * velocity CGGS_VEX_ORB 10,136.8 ft/s, an Isp of 315.1 s -- both the flight
 * software's own I-loads (DASS G2/G3).  Thrust direction in body axes is
 * (cos P cos Y, sin Y, sin P cos Y) with P = 15.82 deg - pitch gimbal and
 * Y = yaw gimbal + 6.50 deg left, - 6.50 deg right (GHBCMD.hal:253-302): each
 * nozzle canted up and outboard, so that the thrust points down and inboard
 * and passes near the centre of gravity.  The same form and constants are the
 * FSSR's: STS 83-0003-34 (GN&C Part A, On-Orbit/Deorbit Guidance, 2007) sec.
 * 4.1, THRUST_BODY_OMSJ = (COS(OMS_PITCH_BODY) C_YAW, SIN(OMS_YAW_BODYJ),
 * SIN(OMS_PITCH_BODY) C_YAW), with the K-loads PITCH_BIAS 0.276053 rad (15
 * deg 49 min) and YAW_BIAS 0.113446 rad (6.50 deg), its Table 4.1.10-4; and
 * the 1988 NSTS News Reference Manual's "nozzles up 15 degrees 49 [minutes]
 * ... and outboard 6 degrees 30 [minutes]".  THE GIMBAL POINTS -- the pitch
 * axis (the outer gimbal), on each engine's centreline -- are Xo 1518, Yo -88
 * (left) and +88 (right), Zo 492: STS 82-0626's figure "OMS Gimbal Locations
 * and Motions" as reproduced in P. Hattis (Draper Laboratory), "A Review of
 * the Space Shuttle Orbiter Flight Control System", 2005, slide 22 (from
 * CSDL-P-1786, 1983), dimensioned "Xo 1518", "Zo 492" (92 in above Zo 400),
 * "Yo -88", "Yo +88", with the 15.82 and 6.50 deg null cants and the +/-6 deg
 * pitch, +/-7 deg yaw ranges.  (First estimated here from the cants, whose
 * lines cross the dry CG's Zo 375 and the centreline near its Xo 1100; the
 * document gives the same numbers, 2026-10-08.)
 *
 * The gimbals follow the command of whichever actuator controller is
 * powered, at OMS_SLEW_DEG_S -- a rate not found in any document, chosen to
 * keep up with PASS's 2-degree, 24-pass servo check -- and stop at the
 * mechanical limits, +/-7 deg pitch and +/-8 deg yaw (SCOM 2.18-21: +/-6 and
 * +/-7 plus about a degree of snubbing).  Unpowered, they stay where they
 * are.  The engine fires while its valves are commanded open (mdmdev.c
 * decides that from the coils and the ARM switches) and its pod has
 * propellant.  It starts at once, but it does not stop at once: the
 * propellant between the valves and the injector still burns, and the flight
 * software allows for exactly that -- it commands cutoff CGGV_TCO_BIAS =
 * 0.398 s early (GHOORB.hal:238-246, DASS G2) so the tail-off impulse
 * finishes the burn.  The thrust here falls linearly to zero over twice that,
 * an impulse of 0.398 s at full thrust; an engine that stopped dead
 * underburned every maneuver by that much.  The shape is not documented
 * here, only the impulse PASS expects. */
#define OMS_THRUST_N     (6087.0 * LBF_N)
#define OMS_ISP_S        (10136.8 * 0.3048 / G0)
#define OMS_SLEW_DEG_S   5.0
#define OMS_CANT_P       0.276053
#define OMS_CANT_Y       0.113446
#define OMS_TAILOFF_S    (2.0 * 0.398)

static const double OMS_XYZ[2][3] = { { 1518.0, -88.0, 492.0 }, { 1518.0, 88.0, 492.0 } };
static struct {
    bool fire, powered;
    double cmd[2];       /* deg, pitch and yaw, as commanded */
    double pos[2];       /* deg, where the actuators are */
    double onSec;
    double tail;         /* s of tail-off still to come, after the valves close */
} oms[2];


static PhysState st;
static double gmtZero = -1.0;   /* PASS GMT seconds at t = 0; < 0 unknown */
static double unixZero = -1.0;  /* the Unix time at t = 0, the same clock with its year */
/* After a restore, the GMT the restored state belongs to, until the timing
 * unit says what GMT the restored clock's zero is (vehdyn_set_gmt_zero). */
static double restoredGmt = -1.0;

/* THE RECENT PAST: (t, r, v) after every step, so a sensor can report the
 * state at a moment just gone -- a GPS solution's time of validity -- by
 * cubic Hermite interpolation, which at the steps used here (<= 1 s coasting,
 * 5 ms under thrust) is exact to well under a millimetre. */
#define HIST_N 256
static struct { double t, r[3], v[3]; } hist[HIST_N];
static int histHead, histCount;

/* YAGPC_VEHDYN_STATELOG=<seconds>: the truth state every so often, in the
 * flight software's own units and frame -- M50 feet and feet a second, PASS
 * GMT -- to set beside its navigation state (CGNV_R_FILT_LFE and the rest,
 * read from a memory snapshot with tools/pasvar.py). */
static void ascent_log(void);
static void tgt_state_log(void);
static void state_log(void) {
    static double every = -1.0, next = 0.0;
    if (every < 0.0) {
        const char *e = yagpc_getenv("YAGPC_VEHDYN_STATELOG");
        every = (e != NULL) ? atof(e) : 0.0;
    }
    if (every <= 0.0 || st.t < next) return;
    next = (floor(st.t / every) + 1.0) * every;
    double g = (gmtZero >= 0.0) ? gmtZero + st.t : -1.0;
    fprintf(stderr, "vehdyn-state: t=%.3f gmt=%.3f r_ft=%.1f %.1f %.1f v_fts=%.3f %.3f %.3f "
                    "mass_kg=%.1f q=%.6f %.6f %.6f %.6f\n", st.t, g,
            st.r[0] / 0.3048, st.r[1] / 0.3048, st.r[2] / 0.3048,
            st.v[0] / 0.3048, st.v[1] / 0.3048, st.v[2] / 0.3048, st.mass,
            st.q[0], st.q[1], st.q[2], st.q[3]);
    tgt_state_log();
    ascent_log();
    /* in orbit: the osculating apsides -- nmi above the equatorial radius
     * and above the WGS-84 ellipsoid under each -- and the inclination to
     * the equator of date, to set beside a flight's published orbit */
    if (vehdyn_ascent_phase() == 0) {
        const double MU = 3.986004418e14, RE = 6378137.0, F = 1.0 / 298.257223563, NM = 1852.0;
        const double *r = st.r, *v = st.v;
        double rn = sqrt(r[0] * r[0] + r[1] * r[1] + r[2] * r[2]);
        double vv = v[0] * v[0] + v[1] * v[1] + v[2] * v[2], rv = r[0] * v[0] + r[1] * v[1] + r[2] * v[2];
        double h[3] = { r[1] * v[2] - r[2] * v[1], r[2] * v[0] - r[0] * v[2], r[0] * v[1] - r[1] * v[0] };
        double hn = sqrt(h[0] * h[0] + h[1] * h[1] + h[2] * h[2]), e[3], pole[3];
        for (int i = 0; i < 3; i++) e[i] = ((vv - MU / rn) * r[i] - rv * v[i]) / MU;
        double en = sqrt(e[0] * e[0] + e[1] * e[1] + e[2] * e[2]);
        double a = 1.0 / (2.0 / rn - vv / MU), ra = a * (1 + en), rp = a * (1 - en);
        phys_earth_pole(pole);
        double inc = acos((h[0] * pole[0] + h[1] * pole[1] + h[2] * pole[2]) / hn) * 180.0 / VD_PI;
        double sl = en > 1e-9 ? (e[0] * pole[0] + e[1] * pole[1] + e[2] * pole[2]) / en : 0.0;
        double gp = RE * (1.0 - F * sl * sl), ga = RE * (1.0 - F * sl * sl);  /* +/- e: same latitude magnitude */
        double sf[3];                  /* what the accelerometer assemblies feel, g */
        vehdyn_specific_force(sf);
        fprintf(stderr, "vehdyn-orbit: t=%.1f HA %.2f HP %.2f nmi (eq radius) HA %.2f HP %.2f nmi (ellipsoid) "
                        "inc %.3f deg (of date) sf_g=%.5f %.5f %.5f\n", st.t, (ra - RE) / NM, (rp - RE) / NM,
                (ra - ga) / NM, (rp - gp) / NM, inc, sf[0] / 9.80665, sf[1] / 9.80665, sf[2] / 9.80665);
    }
}

static void hist_push(void) {
    histHead = (histHead + 1) % HIST_N;
    hist[histHead].t = st.t;
    memcpy(hist[histHead].r, st.r, sizeof st.r);
    memcpy(hist[histHead].v, st.v, sizeof st.v);
    if (histCount < HIST_N) histCount++;
}
static double prop[5];                 /* kg left: RCS F, L, R; OMS L, R */
static double cgB[3];                  /* current CG, as an offset from the dry CG, body m */
static bool on[VEHDYN_NJETS];
static double onSec[VEHDYN_NJETS];
/* THE 15 ms TAIL-ON/TAIL-OFF TRANSIENT of every RCS firing (JSC-10511 Rev B p. 7-2: "a 15-millisecond tail-on/tail-off transient regardless of cycle
 * duration"; p. 7-7: effective steady-state duration = on time - 0.015 s, so the 80 ms minimum pulse delivers 65 ms).  Modelled as a dead time at
 * the start of each firing: no thrust and no flow until the jet has been commanded on for this long.  YAGPC_VEHDYN_JET_DELAY_MS, default 0 (the
 * old square wave) until the model is verified. */
static double jetAge[VEHDYN_NJETS];    /* s the jet has been commanded on */
static double jetDelayS = -1.0;
static double jet_delay_s(void) {
    if (jetDelayS < 0.0) {
        const char *e = yagpc_getenv("YAGPC_VEHDYN_JET_DELAY_MS");
        jetDelayS = (e != NULL) ? atof(e) / 1000.0 : 0.0;
        if (jetDelayS < 0.0) jetDelayS = 0.0;
    }
    return jetDelayS;
}
static double sensedDv[3];             /* inertial, m/s */
static bool haveTime;
static long fireChanges;

bool vehdyn_enabled(void) {
    static int inited = 0, enabled = 0;
    if (!inited) {
        inited = 1;
        const char *e = yagpc_getenv("YAGPC_VEHDYN");
        enabled = e != NULL && *e != '\0' && strcmp(e, "0") != 0 &&
                  strcasecmp(e, "off") != 0 && strcasecmp(e, "no") != 0 &&
                  strcasecmp(e, "false") != 0;
    }
    return enabled != 0;
}

/* Orbiter structural inches -> body metres relative to the DRY CG:
 * +X forward is -Xo, +Y right is +Yo, +Z down is -Zo. */
static void to_body(double xo, double yo, double zo, double b[3]) {
    b[0] = -(xo - DRY_CG_XO) * IN_M;
    b[1] =  yo * IN_M;
    b[2] = -(zo - DRY_CG_ZO) * IN_M;
}

static void jet_axis(const Jet *j, double u[3]) {
    double m = sqrt(j->fx * j->fx + j->fy * j->fy + j->fz * j->fz);
    u[0] = j->fx / m; u[1] = j->fy / m; u[2] = j->fz / m;
}

/* THE OMS-TO-RCS INTERCONNECT: per aft pod (0 left, 1 right) and manifold
 * group (0 manifolds 1-2, 1 manifolds 3-5), whether its jets draw from the
 * OMS tanks -- set from the valves' positions by mdmdev.c (valvemodel.c). */
static bool aftFromOms[2][2];

void vehdyn_set_aft_rcs_feed(int pod, int group, bool fromOms) {
    if (pod >= 0 && pod <= 1 && group >= 0 && group <= 1) aftFromOms[pod][group] = fromOms;
}

static int jet_module(const Jet *j) {
    if (j->mdm == 'F') return 0;
    int pod = (j->name[0] == 'L') ? 0 : 1;
    int group = (j->name[1] >= '3') ? 1 : 0;
    if (aftFromOms[pod][group])
        /* both OMS pods, tied by the crossfeed line: drawn from the fuller */
        return (prop[3] >= prop[4]) ? 3 : 4;
    return 1 + pod;
}

/* The force on the vehicle, PASS's effective magnitude (N). */
static double jet_thrust(const Jet *j) {
    return sqrt(j->fx * j->fx + j->fy * j->fy + j->fz * j->fz) * LBF_N;
}
/* Propellant flow from the NOMINAL thrust: impingement does not change it. */
static double jet_mdot(const Jet *j) {
    return (j->vernier ? JET_VER_N : JET_PRI_N) / ((j->vernier ? ISP_VER_S : ISP_PRI_S) * G0);
}

static void mass_properties(void);
static void qmat_body(const double q[4], double R[3][3]);
static void dock_reset(void);

/* =====================================================================
 * THE ASCENT: THE STACK ON THE PAD, IN FLIGHT, AND SHEDDING ITS PARTS.
 *
 * YAGPC_VEHDYN_PAD (simulatePASS --pad) starts the vehicle on the launch
 * pad instead of in orbit: the whole stack -- orbiter, external tank full,
 * both solid rocket boosters -- standing on its hold-down posts, fixed to the
 * turning Earth.  Then, as the flight software commands them:
 *
 *   ON THE PAD   held: it goes round with the Earth whatever the main
 *                engines do (their 1.1 Mlbf is less than the stack's weight,
 *                and the posts take the overturning moment); its
 *                accelerometers feel the pad's reaction, about 1 g up.
 *   LIFTOFF      when the master events controllers FIRE SRM IGNITION
 *                (mecmodel.c) -- the same command blows the hold-down nuts.
 *   SRB SEP      when they FIRE SRB SEPARATION: the boosters' mass goes.
 *   ET SEP       when they FIRE ET SEPARATION: the tank goes, and the
 *                orbiter flies on as the on-orbit model above it.
 *
 * Forces: the three SSMEs at the chamber pressure their controllers report
 * (eiumodel.c), less the back pressure on their nozzles, along their null
 * axes deflected by the gimbals PASS commands through the ATVCs (mdmdev.c's
 * decoding, vehdyn_set_tvc); the SRBs on a thrust-time profile from
 * ignition, through their rock/tilt nozzles; gravity (physics.c); and the
 * air, a crude axial-force model on a Mach table.  Mass flows out of the
 * tank and the boosters as they burn, and the mass properties follow.
 *
 * THE NUMBERS ARE IN ONE PLACE, below, each with where it came from, so
 * that better ones replace them.  Several are published round values or
 * estimates, said so.
 * ===================================================================== */

/* -- the pad: the flight software's own nav-base I-loads for latitude and
 * longitude (CGGS_NAVBASE_LAT, _LONG, CGNCOM.hal:208-213; CGNS_NAV_PAD_DATA(1),
 * LC-39A), so that its navigation starts there.  THE HEIGHT IS NOT PASS'S:
 * NAVBASE_ALT_ZERO, "altitude of vehicle navigation base at reference point
 * on pad" (STS 83-0005-34 Table 4.1.1-2, ft above PASS's ellipsoid), is -2.4 ft
 * in the flown load (all three DASS G9 dumps) -- ground level -- while the nav
 * base really stood about 62 m up: 113 ft above the MLP deck (a photograph of
 * Endeavour scaled by its SRB), plus the 47 ft MLP and the 48 ft pad, in the
 * sea-level convention PASS's other site heights use (the SLF 8.3 ft).  The
 * truth stands where the vehicle stood; PASS keeps its flown I-load and so
 * starts with the 62 m altitude error the real one did (ledger: pad nav-base
 * height).  YAGPC_VEHDYN_PAD_ALT (m) overrides; -0.73152 is PASS's own. */
#define PAD_LAT_RAD_DEFAULT 0.49931150
#define PAD_LON_RAD_DEFAULT (-1.4068068)
/* A flight from the OTHER pad (STS-81 stood on LC-39B, 2.6 km from 39A) gives the stack's latitude and longitude in
 * degrees in YAGPC_VEHDYN_PAD_LAT / YAGPC_VEHDYN_PAD_LON, and the same pair as PASS's nav-base I-loads
 * (CGGS_NAVBASE_LAT / _LONG, radians) on its volume (tools/mission_reconfig.py), so that truth and PASS agree.  Unset:
 * LC-39A, PASS's own load, as before. */
static double padLatRad = PAD_LAT_RAD_DEFAULT, padLonRad = PAD_LON_RAD_DEFAULT;
#define PAD_LAT_RAD padLatRad
#define PAD_LON_RAD padLonRad
#define PAD_ALT_M_DEFAULT 62.0
static double padAltM = PAD_ALT_M_DEFAULT;
/* The orbiter's heading on the pad: the azimuth (deg from north, toward
 * east) of body +Z, the belly, which faces the tank.  "-Z body points
 * south" (JSC-14483 Vol 3, STS-1 Ascent OFP, 4.2.1.21): belly north, 0.
 * YAGPC_VEHDYN_PAD_AZ. */
#define PAD_AZ_DEG_DEFAULT 0.0
/* The navigation base, where the IMUs are: Xo 404.5, Yo -0.8, Zo 422.6 --
 * the dry CG less GRW_R_NB_CG (57.959, -0.067, -3.967 ft, GRWIMU.hal:72). */
#define NB_XO 404.5
#define NB_YO (-0.8)
#define NB_ZO 422.6

/* -- the external tank and the boosters.  Frames: Xt = Xo + 741.0,
 * Zt = Zo + 336.5; the ET's axis and both SRBs' at Zo 63.5, the SRBs at
 * Yo -/+250.5 (JSC-08934 Vol 1 Rev E, SODB Table 2-1).  Masses are STS-134's
 * at SRB ignition (Space Shuttle Missions Summary, NASA 20110001406, App. A):
 * ET 1,657,445 lb, SRBs 1,298,824 and 1,299,313 lb.  The ET's split is not
 * given: SLWT inert 58,500 lb (SCOM), so 1,598,945 lb of propellant at SRB
 * ignition, plus the 13,860 lb the main engines burn on the pad here, is
 * 1,612,805 lb loaded -- shared at the engines' mixture ratio of 6.0 with
 * STS-134's 954 lb fuel bias (Missions Summary, STS-134 page) on the LH2.
 * (These were the tank's capacities, LO2 1,387,457 and LH2 234,265 lb, and
 * the pad burn was not drawn: the stack was 23,700 lb heavy at T-0.)
 * Stations (ESTIMATED from the geometry; they reproduce PASS's own
 * second-stage CG table): ET inert Xo 525, LO2 Xo 59, LH2 Xo 869.  SRBs:
 * 1,110 klb propellant (SCOM) and the rest inert, 1,299,069 lb each (the
 * mean of the two), CG Xo 975. */
#define ET_INERT_KG      (fl.etInertLb * 0.45359237)
#define ET_LO2_KG        (fl.etLo2Lb * 0.45359237)
#define ET_LH2_KG        (fl.etLh2Lb * 0.45359237)
#define ET_AXIS_ZO       63.5
#define ET_INERT_XO      525.0
#define ET_LO2_XO        59.0
#define ET_LH2_XO        869.0
#define ET_RADIUS_M      4.2
#define SRB_INERT_KG     (fl.srbInertLb * 0.45359237)
#define SRB_PROP_KG      (1110000.0 * 0.45359237)
#define SRB_YO           250.5
#define SRB_AXIS_ZO      63.5
#define SRB_XO           975.0
/* the nozzle pivot Xt 2410.5 = Xo 1669.5, no cant (SODB Table 6.3.4-1);
 * exit area 16,660 in^2 (STS-1 OFP).  Vacuum Isp 268.4 s, the RSRM's
 * (STS-81 Mission Report, RSRM propulsion performance: predicted 268.4 both
 * motors, actual 268.2 / 269.0); it was SODB Table 6.3.1-1's 266 s, the
 * original SRM's, at which the thrust table below needs 1,112,500 lb per
 * motor against the 1,110,000 loaded, so each booster ran dry near T+120
 * and lost the last ~0.66 Mlbf s of its tail-off (ledger #370).
 * YAGPC_VEHDYN_SRB_ISP sets a flight's. */
#define SRB_NOZ_XO       1669.5
#define SRB_ISP_VAC      (fl.srbIsp)
#define SRB_AE_M2        (16660.0 * IN_M * IN_M)
#define SRB_RADIUS_M     1.85
/* -- the SSMEs: gimbal points (STS-1 OFP; SSV80-1; the tape's own engine
 * vectors CGCS_RME1..3 are these divided by 12) and null directions -- the
 * upper engine pitched 16 deg, the lower two 10 deg and 3.5 deg outboard
 * (SCOM; SSV80-1): thrust forward and toward the tank.  100% = 470,000 lbf
 * vacuum (CGGS_SSME_THRUST_NOM); exit area 6,461 in^2, which gives the
 * sea-level 375,000 lbf.  Isp 452.07 s, STS-134's predicted average at
 * 104.5% (JSC 37461 sec. SSME): the controller holds the thrust, so the
 * flow is the thrust over it, 1,039.7 lb/s at 100% -- PASS's own I-loads
 * (1,032.5 lb/s, 455.2 s) are its nominal model, not the engines. */
static const double ME_XYZ[3][3] = { { 1445.0, 0.0, 443.0 }, { 1468.17, -53.0, 342.64 },
                                     { 1468.17, 53.0, 342.64 } };
static const double ME_CANT_P[3] = { 16.0, 10.0, 10.0 };   /* deg, thrust toward +Z body */
static const double ME_CANT_Y[3] = { 0.0, 3.5, -3.5 };     /* deg, thrust toward +Y body: outboard
                                                               nozzle, inboard thrust */
#define ME_TVAC_N        (470000.0 * LBF_N)
#define ME_ISP_VAC       (fl.isp)
#define ME_AE_M2         (6461.0 * IN_M * IN_M)
#define ME_LIM_P         10.5
#define ME_LIM_Y         8.5
#define SRB_LIM          5.0
#define TVC_RATE_DEG_S   10.0
/* Sign conventions of the gimbal commands (+1 or -1), which the documents
 * found here could not show (their figures did not survive): set by the
 * flight software's own behaviour -- the wrong sign makes its loop diverge
 * within seconds of liftoff.  PITCH, main engines and boosters both: -1.
 * With +1 PASS drove the nozzles to their stops at liftoff while the pitch
 * rate ran away the same way (-0.5, -3, -10, -32 deg/s in four seconds);
 * with -1 it held the stack to 0.2 deg/s and flew the pitch-over.  YAW +1:
 * the roll program and the yaw steering through max-q stay under 1 deg/s.
 * YAGPC_VEHDYN_TVC_SIGNS=mp,my,sp,sy overrides. */
static double tvcSign[4] = { -1, 1, -1, 1 };
static void tvc_signs(void) {          /* read once, whether the pad was set up or restored */
    static bool done = false;
    if (done) return;
    done = true;
    const char *sg = yagpc_getenv("YAGPC_VEHDYN_TVC_SIGNS");
    if (sg != NULL)
        sscanf(sg, "%lf,%lf,%lf,%lf", &tvcSign[0], &tvcSign[1], &tvcSign[2], &tvcSign[3]);
}

/* The SRBs' thrust, each, in vacuum, against time from ignition: the RSRM
 * population nominal at 60 F (burn rate 0.368 in/s at 625 psia), digitized
 * from JSC-19041 SRB Overview Rev F (2003) Figure 4.3-I, with a 0.3 s
 * ignition ramp.  (The earlier table was SODB JSC-08934 Fig 6.3.1-2, the
 * pre-Challenger HPM, whose tail-off is about 3 s longer: it put Pc 50 psia
 * at +123.4 and staging at +129.8, where STS-134's RSRMs reached 50 psia at
 * +120.0/+120.3 and staged at +124.7 -- JSC 37461 Appendix A; PMBT 62 F.)
 * Its integral, 295 Mlbf s, is the 1,110,000 lb of propellant at Isp 266 s
 * to 0.1%, so it is not scaled. */
static const double SRB_T[][2] = {   /* s, Mlbf */
    { 0.0, 0.0 }, { 0.3, 3.132 }, { 1, 3.134 }, { 3, 3.145 }, { 5, 3.199 }, { 7, 3.251 },
    { 10, 3.282 }, { 15, 3.294 }, { 20, 3.312 }, { 21, 3.312 }, { 22, 3.289 }, { 25, 3.125 },
    { 30, 2.925 }, { 35, 2.764 }, { 40, 2.618 }, { 45, 2.507 }, { 48, 2.441 }, { 50, 2.382 },
    { 52, 2.363 }, { 55, 2.382 }, { 60, 2.447 }, { 65, 2.503 }, { 70, 2.553 }, { 75, 2.575 },
    { 77, 2.576 }, { 78, 2.572 }, { 80, 2.524 }, { 85, 2.388 }, { 88, 2.281 }, { 90, 2.207 },
    { 92, 2.183 }, { 95, 2.115 }, { 100, 1.980 }, { 105, 1.803 }, { 108, 1.718 }, { 110, 1.652 },
    { 111, 1.566 }, { 112, 1.435 }, { 113, 1.257 }, { 114, 1.033 }, { 115, 0.824 },
    { 116, 0.660 }, { 117, 0.537 }, { 118, 0.433 }, { 119, 0.350 }, { 120, 0.272 },
    { 121, 0.200 }, { 122, 0.146 }, { 123, 0.103 }, { 124, 0.074 }, { 125, 0.049 },
    { 127, 0.0 } };
#define SRB_SCALE (fl.srbImp)
/* STS-134's motors (RSRM-113, PMBT 62 F) reached 50 psia at T+119.95 and
 * +120.31 (JSC 37461 App. A), 0.9 s ahead of the population nominal: the
 * trace is run 0.74% fast, its thrust 0.74% up, the impulse unchanged. */
#define SRB_TSCALE (fl.pc50 / 121.0)

/* THE FLIGHT: the values above that differ from flight to flight, STS-134's
 * by default, each overridable from the environment so another flight can
 * be flown with the same model (Space Shuttle Missions Summary App. A and
 * the flight's mission report give them):
 *   YAGPC_VEHDYN_ET_LB         ET at SRB ignition, inert and propellant, lb
 *   YAGPC_VEHDYN_FUEL_BIAS_LB  the flight's fuel bias, lb (LH2 beyond MR 6.0)
 *   YAGPC_VEHDYN_SRB_LB        each SRB at SRB ignition, lb
 *   YAGPC_VEHDYN_SRB_PC50_S    the SRMs' 50 psia time after ignition, s
 *   YAGPC_VEHDYN_SSME_ISP      the SSMEs' predicted Isp tag value, s
 *   YAGPC_VEHDYN_ET_INERT_LB   the ET's inert weight, lb (58,500 SLWT; a lightweight tank 66,000)
 * The ET's split assumes the SLWT's 58,500 lb inert and the 13,860 lb the
 * main engines burn on the pad here. */
static struct {
    double etLo2Lb, etLh2Lb, srbInertLb, pc50, isp, etInertLb, srbIsp, srbImp, srbGate[3];
} fl = { 1381587.0, 231218.0, 189069.0, 120.13, 452.07, 58500.0, 268.4, 1.0, { 1.0, 1.0, 1.0 } };
static double interp(const double (*tab)[2], int n, double x);
static void flight_params(void) {
    static bool done = false;
    if (done) return;
    done = true;
    const char *e;
    double etLb = 1657445.0, bias = 954.0;
    if ((e = yagpc_getenv("YAGPC_VEHDYN_ET_LB")) != NULL) etLb = atof(e);
    if ((e = yagpc_getenv("YAGPC_VEHDYN_FUEL_BIAS_LB")) != NULL) bias = atof(e);
    if ((e = yagpc_getenv("YAGPC_VEHDYN_ET_INERT_LB")) != NULL) fl.etInertLb = atof(e);   /* ET inert, lb: the SLWT's 58,500 by default, the LWT's 66,000 (STS-81's ET-83) */
    double loaded = etLb - fl.etInertLb + 13860.0;
    fl.etLh2Lb = (loaded - bias) / 7.0 + bias;
    fl.etLo2Lb = (loaded - bias) * 6.0 / 7.0;
    if ((e = yagpc_getenv("YAGPC_VEHDYN_SRB_LB")) != NULL) fl.srbInertLb = atof(e) - 1110000.0;
    if ((e = yagpc_getenv("YAGPC_VEHDYN_SRB_PC50_S")) != NULL) fl.pc50 = atof(e);
    if ((e = yagpc_getenv("YAGPC_VEHDYN_SSME_ISP")) != NULL) fl.isp = atof(e);
    if ((e = yagpc_getenv("YAGPC_VEHDYN_SRB_ISP")) != NULL && atof(e) > 200.0) fl.srbIsp = atof(e);
    if ((e = yagpc_getenv("YAGPC_VEHDYN_SRB_IAT")) != NULL && atof(e) > 200.0) {
        /* a flight's measured total impulse per motor, Mlbf s (its mission
         * report's "I-AT"): the thrust table scaled to it */
        double imp = 0.0;
        int n = (int)(sizeof SRB_T / sizeof SRB_T[0]);
        for (int i = 1; i < n; i++)
            imp += 0.5 * (SRB_T[i][1] + SRB_T[i - 1][1]) * (SRB_T[i][0] - SRB_T[i - 1][0]);
        fl.srbImp = atof(e) / imp;
        /* AND ITS IMPULSE GATES, if given: the motors' measured impulse at 20
         * and 60 s after ignition (the report's I-20 and I-60) shape the
         * table -- each span scaled to its own share (STS-81's motors gave
         * ~0.75% less than the table in the first 20 s and ~0.9% more in the
         * next 40, which moves thrust from liftoff into the max-q region;
         * ledger #370).  Gates on the flown time base: the table's time
         * axis stretched by SRB_TSCALE as below. */
        const char *e20 = yagpc_getenv("YAGPC_VEHDYN_SRB_I20"), *e60 = yagpc_getenv("YAGPC_VEHDYN_SRB_I60");
        if (e20 != NULL && e60 != NULL && atof(e20) > 10.0 && atof(e60) > atof(e20) && atof(e) > atof(e60)) {
            double I[3] = { 0.0, 0.0, 0.0 }, dt = 0.01, ts = fl.pc50 / 121.0;
            for (double t = 0.0; t < 140.0; t += dt) {
                double f = interp(SRB_T, n, t / ts) / ts * dt;
                I[t < 20.0 ? 0 : t < 60.0 ? 1 : 2] += f;
            }
            fl.srbGate[0] = atof(e20) / I[0];
            fl.srbGate[1] = (atof(e60) - atof(e20)) / I[1];
            fl.srbGate[2] = (atof(e) - atof(e60)) / I[2];
            fl.srbImp = 1.0;
        }
    }
    fprintf(stderr, "vehdyn: flight: ET %.0f lb at SRB ignition (LO2 %.0f, LH2 %.0f loaded), "
                    "SRBs %.0f lb, SRM 50 psia at %.2f s, SSME Isp %.2f s, SRB Isp %.1f s, SRB impulse x %.4f (gates %.4f %.4f %.4f)\n",
            etLb, fl.etLo2Lb, fl.etLh2Lb, fl.srbInertLb + 1110000.0, fl.pc50, fl.isp, fl.srbIsp, fl.srbImp,
            fl.srbGate[0], fl.srbGate[1], fl.srbGate[2]);
}
#define SRB_NT (int)(sizeof SRB_T / sizeof SRB_T[0])

/* The air on the stack, on the orbiter's wing reference area, 2,690 ft^2.
 * From STS-1's ascent OFP (JSC-14483, 78-FM-51 Vol. III, Cycle 3, May
 * 1980), whose aerodynamics are the IA156 wind-tunnel data of the Mated
 * Vehicle ADDB, SD72-SH-0060-2K (sec. 5.2): its nominal ascent plotted
 * against time the forebody axial and normal force coefficients (fig.
 * 6.2-1(ww)), the angle of attack (o), the Mach number (l), the dynamic
 * pressure (k) and the base drag in pounds (yy), here digitized and put on
 * Mach.  The axial force the OFP plots (zz) is CA q S plus that base drag
 * to a few percent, so the base force is an extra term, as here; it is
 * power-on (the plumes lower the base pressure), and its coefficient on
 * the OFP's q is a function of Mach along STS-1's trajectory only.  The
 * thrust convention matches SVDS's: vacuum thrust less p_amb Ae. */
#define ASC_SREF_M2      (2690.0 * 0.09290304)
static const double CA_TAB[][2] = {   /* forebody, (ww) */
    { 0.0, 0.085 }, { 0.3, 0.100 }, { 0.4, 0.111 }, { 0.6, 0.113 }, { 0.74, 0.122 },
    { 0.83, 0.137 }, { 0.89, 0.151 }, { 0.95, 0.171 }, { 0.97, 0.209 }, { 1.03, 0.239 },
    { 1.08, 0.255 }, { 1.15, 0.268 }, { 1.21, 0.286 }, { 1.3, 0.290 }, { 1.7, 0.293 },
    { 2.0, 0.287 }, { 2.2, 0.258 }, { 2.42, 0.252 }, { 2.7, 0.239 }, { 3.0, 0.231 },
    { 3.35, 0.217 }, { 3.6, 0.211 }, { 10.0, 0.211 } };
#define CA_NT (int)(sizeof CA_TAB / sizeof CA_TAB[0])
static const double CAB_TAB[][2] = {  /* base, (yy) / (q S) */
    { 0.0, 0.23 }, { 0.3, 0.23 }, { 0.41, 0.180 }, { 0.53, 0.162 }, { 0.62, 0.153 },
    { 0.74, 0.151 }, { 0.83, 0.161 }, { 0.89, 0.206 }, { 0.95, 0.195 }, { 0.97, 0.168 },
    { 1.03, 0.140 }, { 1.15, 0.118 }, { 1.3, 0.081 }, { 1.43, 0.064 }, { 1.61, 0.040 },
    { 1.86, 0.026 }, { 2.0, 0.021 }, { 2.23, 0.010 }, { 2.42, -0.004 }, { 2.7, -0.013 },
    { 3.0, -0.017 }, { 3.35, -0.025 }, { 3.7, -0.036 }, { 10.0, -0.036 } };
#define CAB_NT (int)(sizeof CAB_TAB / sizeof CAB_TAB[0])
/* THE FLIGHTS' BASE FORCE, which replaces the table above (ledger #370).
 * That table is the wind-tunnel prediction, and the flights refuted it:
 * "Flight base pressures from each component of the launch vehicle were
 * found to be higher than the predicted value obtained from wind tunnel
 * test data ... base axial force, being less than predicted, also
 * contributed to the lofting by an increase in vehicle performance"
 * (NASA CP-2283 Part 1, 1983, "Space Shuttle Launch Vehicle Aerodynamic
 * Uncertainties", p. 61; fig. 17 of "Techniques for Assessment of Ascent
 * Aerodynamic Characteristics", p. 31: the whole vehicle's base axial force
 * peaked near 145,000 lb in STS-1's flight data against the data book's
 * 330,000).  This is that paper's fig. 6, the launch vehicle base axial
 * force coefficient extracted from STS-2's flight (p. 73), digitized
 * against geodetic altitude as it is plotted; the prediction beside it in
 * that figure is the table above (0.21 near 20,000 ft).  With it STS-134
 * flies max-q 730 psf (flown 733.1), the card's altitude and climb rate
 * to T+110 within ~1 kft and 40 ft/s, and a drag loss of 339 ft/s to ET
 * separation.  YAGPC_VEHDYN_BASE=ofp restores the prediction, for
 * comparison only. */
static const double CABF_TAB[][2] = {  /* geodetic altitude ft, STS-2 flight */
    { 0, 0.094 }, { 10000, 0.087 }, { 15000, 0.074 }, { 20000, 0.067 }, { 25000, 0.080 }, { 30000, 0.061 },
    { 35000, 0.039 }, { 40000, 0.022 }, { 45000, 0.006 }, { 50000, -0.006 }, { 60000, -0.024 },
    { 70000, -0.039 }, { 80000, -0.050 }, { 90000, -0.060 }, { 100000, -0.072 }, { 110000, -0.092 },
    { 120000, -0.120 }, { 130000, -0.153 }, { 140000, -0.198 }, { 150000, -0.283 }, { 160000, -0.387 } };
#define CABF_NT (int)(sizeof CABF_TAB / sizeof CABF_TAB[0])
static int baseOfp = -1;           /* YAGPC_VEHDYN_BASE=ofp: the refuted prediction */
/* Normal force, CN = CNA (alpha - ALPHA0), alpha in degrees.  The OFP has
 * one (alpha, CN) pair per Mach number, so slope and zero-lift angle are not
 * separable there except below Mach 0.4, where alpha swept 8 to 1 deg
 * (slope 0.059, zero lift -0.5 to -0.8); above it the slope is assumed,
 * rising into the transonic and falling after, and ALPHA0 is what puts
 * every OFP point on the line.  Supersonic, the OFP's load relief holds the
 * stack at zero normal force, at alpha +2.2 to +2.9 deg.  Through the CG:
 * the OFP plots moments too (xx), but nothing here uses them yet. */
static const double CNA_TAB[][2] = { { 0.0, 0.059 }, { 0.6, 0.059 }, { 1.0, 0.066 }, { 1.3, 0.066 },
                                     { 2.0, 0.055 }, { 3.0, 0.045 }, { 4.0, 0.040 }, { 10.0, 0.040 } };
static const double AL0_TAB[][2] = { { 0.0, -0.8 }, { 0.8, -0.8 }, { 0.95, -0.4 }, { 1.05, 0.2 },
                                     { 1.4, 0.2 }, { 1.8, 0.8 }, { 2.1, 0.9 }, { 2.5, 2.2 },
                                     { 3.0, 2.6 }, { 3.6, 2.95 }, { 10.0, 2.95 } };
static double cnaScale = -1.0;     /* YAGPC_VEHDYN_CNA_SCALE, for calibration */
#define CNA_NT (int)(sizeof CNA_TAB / sizeof CNA_TAB[0])
#define AL0_NT (int)(sizeof AL0_TAB / sizeof AL0_TAB[0])
/* Side force per degree of sideslip, as a fraction of the normal force's:
 * the stack seen from the side is the tank and boosters without the wing.
 * At 1.0 the DAP's lateral load relief (gain KN_NY 55.4 against KM_NZ
 * 29.5, CGCUN1.hal) oscillated with growing amplitude through max-q. */
#define CYB_FRAC 0.4

enum { ASC_NONE = 0, ASC_PAD, ASC_STACK, ASC_ORB_ET };
static int asc = ASC_NONE;
static double etLo2, etLh2, srbProp;
static double srbIgnT = -1.0;
static double tvcCmd[5][2], tvcPos[5][2];
static double padAz = PAD_AZ_DEG_DEFAULT;
static double padR[3];            /* the nav base, Earth-fixed, m */
static double padCbe[3][3];       /* body -> Earth-fixed */
static double sfB[3];             /* the specific force, body, m/s^2, last step */
static double aeroAl, aeroBe, aeroQ; /* angle of attack, sideslip (deg), dynamic pressure (Pa) */
static double aeroFb[3];             /* the air's force, body, N, last step */
/* THE ASCENT'S BUDGET, m/s, integrated while the stack flies: thrust,
 * thrust along the velocity (the rest is steering loss), drag and gravity
 * along the velocity -- to set beside the published figures. */
static double budThrust, budThrustAlong, budDrag, budGrav;
static void budget_report(const char *when) {
    const double F = 0.3048;
    fprintf(stderr, "vehdyn: ascent budget at %s: thrust %.0f ft/s, of it along the velocity %.0f "
                    "(steering loss %.0f); drag loss %.0f; gravity loss %.0f ft/s\n", when,
            budThrust / F, budThrustAlong / F, (budThrust - budThrustAlong) / F, budDrag / F,
            budGrav / F);
}

static double interp(const double (*tab)[2], int n, double x) {
    if (x <= tab[0][0]) return tab[0][1];
    for (int i = 1; i < n; i++)
        if (x <= tab[i][0])
            return tab[i - 1][1] + (tab[i][1] - tab[i - 1][1]) * (x - tab[i - 1][0]) /
                                       (tab[i][0] - tab[i - 1][0]);
    return tab[n - 1][1];
}

int vehdyn_ascent_phase(void) { return asc; }

void vehdyn_set_tvc(const double cmd[5][2]) { memcpy(tvcCmd, cmd, sizeof tvcCmd); }

void vehdyn_specific_force(double out[3]) { memcpy(out, sfB, sizeof sfB); }

/* An SRB thrust, vacuum, N, at time tau from ignition. */
static double srb_thrust_vac(double tau) {
    if (tau < 0.0) return 0.0;
    double g = fl.srbGate[tau < 20.0 ? 0 : tau < 60.0 ? 1 : 2];
    return interp(SRB_T, SRB_NT, tau / SRB_TSCALE) * 1e6 * LBF_N * SRB_SCALE * g / SRB_TSCALE;
}

/* Height above PASS's ellipsoid, m: the EXACT geodetic height (geodetic_h_ft, below), not the first-order formula this used to be
 * (rn - a(1 - f sin^2 lat_geocentric)), which is 62-88 ft low at mid latitudes (87 ft at Zaragoza, 62 ft at KSC, 0 at the equator): the air
 * data and the atmosphere read that much lower than the vehicle really was (ledger #385).  The state is in M50, whose Z is the 1950 pole:
 * latitude is measured from the pole of date (geodetic_h_ft does that). */
static double geodetic_h_ft(const double r[3]);
static double height_m(const double r[3]) { return geodetic_h_ft(r) * 0.3048; }

/* THE ATMOSPHERE'S HEIGHT: the air (pressure, density, wind) is a function of height above MSL, the physical sea level, not above any
 * ellipsoid.  The truth's position is in PASS's frame (Fischer ellipsoid); PASS's own table gives the MSL surface's height above that
 * ellipsoid as DELH (GNCBAR.hal:130: baro altitude = ellipsoid height - CGNV_DELH_MSL_ELLIPSOID_RW).  YAGPC_GEOID_DELH_FT, ft, is that
 * DELH for the run's landing site; unset = 0 (the old behaviour).  One site's value is used along the whole flight: the real geoid
 * varies by tens of metres across the track, which no run here can resolve and which matters only near the runway. */
static double height_msl_m(const double r[3]) {
    static int init = 0;
    static double delh_m = 0.0;
    if (!init) {
        const char *e = yagpc_getenv("YAGPC_GEOID_DELH_FT");
        if (e != NULL) delh_m = atof(e) * 0.3048;
        init = 1;
    }
    return height_m(r) - delh_m;
}
/* Geodetic height above PASS's ellipsoid (GNKGEO's: a 20,925,646.3255 ft,
 * f 1/298.3), feet -- what PASS's altitude, and so the crew's cue cards, use. */
static double geodetic_h_ft(const double r[3]) {
    double p[3];
    phys_earth_pole(p);
    double a = 20925741.4698 * 0.3048, f = 1.0 / 298.3, e2 = f * (2.0 - f);
    double z = r[0] * p[0] + r[1] * p[1] + r[2] * p[2];
    double rr = r[0] * r[0] + r[1] * r[1] + r[2] * r[2], w = sqrt(rr > z * z ? rr - z * z : 0.0);
    double lat = atan2(z, w * (1.0 - e2)), h = 0.0;
    for (int i = 0; i < 4; i++) {
        double sl = sin(lat), N = a / sqrt(1.0 - e2 * sl * sl);
        h = w / cos(lat) - N;
        lat = atan2(z, w * (1.0 - e2 * N / (N + h)));
    }
    return h / 0.3048;
}
/* The vertical speed (m/s, + up) of a velocity relative to the turning Earth, along the GEODETIC normal of PASS's
 * ellipsoid -- the runway's vertical, and what PASS's altitude rate is.  The geocentric radial differs from it by up to
 * 0.19 deg (0.16 deg at KSC), which at a landing's 340 ft/s ground speed on a runway heading 150 deg is 0.8 ft/s of
 * "sink" that is not there (the touchdown and flare logs used the radial until 2026-10-30). */
static double geodetic_up_speed(const double r[3], const double vr[3]) {
    double p[3];
    phys_earth_pole(p);
    double a = 20925741.4698 * 0.3048, b = a * (1.0 - 1.0 / 298.3), k2 = a * a / (b * b) - 1.0;
    double z = r[0] * p[0] + r[1] * p[1] + r[2] * p[2], n[3], nn = 0.0, vu = 0.0;
    for (int i = 0; i < 3; i++) { n[i] = r[i] + k2 * z * p[i]; nn += n[i] * n[i]; }
    nn = sqrt(nn);
    for (int i = 0; i < 3; i++) vu += vr[i] * n[i] / nn;
    return vu;
}
/* THE DAY'S AIR: a radiosonde sounding, YAGPC_VEHDYN_SOUNDING naming its
 * file in the University of Wyoming archive's CSV form (pressure hPa,
 * geopotential height m, temperature and dew point C, mixing ratio g/kg,
 * wind direction deg (from) and speed m/s) -- for STS-134, Cape Canaveral
 * (74794) at 2011-05-16 12Z, an hour before launch.  Below its top it gives
 * the atmosphere (pressure log-linear in height, virtual temperature linear)
 * and the wind; above, the reference atmospheres below and no wind.
 * Heights are made geometric from geopotential (Re 6,356,766 m). */
#define SND_MAX 400
static int sndN = -1;
static double sndZ[SND_MAX], sndLnP[SND_MAX], sndTv[SND_MAX], sndWE[SND_MAX], sndWN[SND_MAX];
/* A SOUNDING IS ONE STATION'S AIR.  It is used within SND_RANGE_M of the station (the file's own longitude and latitude),
 * and nowhere else: the launch day's balloon at Jacksonville is not the air over a TAL site 6,000 km away.  Until
 * 2026-12-02 it was used everywhere, and its wind (3 m/s from 328 deg at the lowest levels) was a crosswind on Ben
 * Guerir's runway 36 in a landing meant to have none: the vehicle crabbed 2 deg left and, once the wheels took hold,
 * rolled out 110-190 ft left of where it touched down.  Outside the range: the reference atmosphere, no wind.
 * 500 km takes in Cape Canaveral from Jacksonville (240 km) and every landing at the launch site. */
#define SND_RANGE_M 500000.0
static double sndStn[3];            /* the station, a unit vector in the Earth-fixed frame */
static int sndStnKnown;
static void sounding_load(void) {
    if (sndN >= 0) return;
    sndN = 0;
    const char *path = yagpc_getenv("YAGPC_VEHDYN_SOUNDING");
    if (path == NULL || !*path) return;
    FILE *fp = fopen(path, "r");
    if (fp == NULL) {
        fprintf(stderr, "vehdyn: sounding %s: cannot open\n", path);
        return;
    }
    char line[512];
    double lastWE = 0.0, lastWN = 0.0;
    while (fgets(line, sizeof line, fp) != NULL && sndN < SND_MAX) {
        /* time,lon,lat,p,z,T,Td,Ti,RH,RHi,w,dir,speed */
        char *f[16];
        int nf = 0;
        for (char *c = line, *s0 = line; nf < 16; c++)
            if (*c == ',' || *c == '\n' || *c == '\0') {
                int end = (*c == '\n' || *c == '\0');
                *c = '\0';
                f[nf++] = s0;
                s0 = c + 1;
                if (end) break;
            }
        if (nf < 13) continue;
        char *e1, *e2, *e3;
        double p = strtod(f[3], &e1), zg = strtod(f[4], &e2), t = strtod(f[5], &e3);
        if (e1 == f[3] || e2 == f[4] || e3 == f[5]) continue;     /* the header, or a gap */
        if (!sndStnKnown) {
            char *ea, *eb;
            double lon = strtod(f[1], &ea) * VD_PI / 180.0, lat = strtod(f[2], &eb) * VD_PI / 180.0;
            if (ea != f[1] && eb != f[2]) {
                sndStn[0] = cos(lat) * cos(lon); sndStn[1] = cos(lat) * sin(lon); sndStn[2] = sin(lat);
                sndStnKnown = 1;
            }
        }
        char *e4;
        double w = strtod(f[10], &e4);
        if (e4 == f[10]) w = 0.0;
        double tv = (t + 273.15) * (1.0 + 0.61 * w / 1000.0);
        char *e5, *e6;
        double dir = strtod(f[11], &e5), spd = strtod(f[12], &e6);
        double we = lastWE, wn = lastWN;
        if (e5 != f[11] && e6 != f[12]) {      /* toward = from + 180 */
            we = -spd * sin(dir * VD_PI / 180.0);
            wn = -spd * cos(dir * VD_PI / 180.0);
            lastWE = we; lastWN = wn;
        }
        double z = 6356766.0 * zg / (6356766.0 - zg);
        if (sndN > 0 && z <= sndZ[sndN - 1]) continue;
        sndZ[sndN] = z; sndLnP[sndN] = log(p * 100.0); sndTv[sndN] = tv;
        sndWE[sndN] = we; sndWN[sndN] = wn;
        sndN++;
    }
    fclose(fp);
    fprintf(stderr, "vehdyn: sounding %s: %d levels to %.0f m\n", path, sndN,
            sndN ? sndZ[sndN - 1] : 0.0);
}
/* Is the vehicle within the sounding's range of its station?  (A file with no position is used everywhere, as before.) */
static int sounding_in_range(void) {
    static double tWas = -1e300;
    static int was = 1;
    if (!sndStnKnown) return 1;
    if (st.t == tWas) return was;
    double M[3][3], rn = sqrt(st.r[0] * st.r[0] + st.r[1] * st.r[1] + st.r[2] * st.r[2]), c = 0.0;
    if (rn <= 0.0) return 1;
    phys_inertial_to_earth(st.t, M);
    for (int i = 0; i < 3; i++)
        c += sndStn[i] * (M[i][0] * st.r[0] + M[i][1] * st.r[1] + M[i][2] * st.r[2]) / rn;
    tWas = st.t;
    was = acos(c > 1.0 ? 1.0 : c < -1.0 ? -1.0 : c) * 6371000.0 <= SND_RANGE_M;
    return was;
}
static int sounding_seg(double h, double *f) {
    sounding_load();
    if (sndN < 2 || h >= sndZ[sndN - 1]) return -1;
    if (!sounding_in_range()) return -1;
    if (h < sndZ[0]) h = sndZ[0];
    int i = 0;
    while (i < sndN - 2 && h > sndZ[i + 1]) i++;
    *f = (h - sndZ[i]) / (sndZ[i + 1] - sndZ[i]);
    return i;
}
static int sounding(double h, double *rho, double *temp) {
    double f;
    int i = sounding_seg(h, &f);
    if (i < 0) return 0;
    double p = exp(sndLnP[i] + f * (sndLnP[i + 1] - sndLnP[i]));
    *temp = sndTv[i] + f * (sndTv[i + 1] - sndTv[i]);
    *rho = p / (287.05 * *temp);
    return 1;
}
/* The wind at height h, m/s toward east and north (zero above the sounding). */
static void sounding_wind(double h, double *we, double *wn) {
    double f;
    int i = sounding_seg(h, &f);
    if (i < 0) { *we = *wn = 0.0; return; }
    *we = sndWE[i] + f * (sndWE[i + 1] - sndWE[i]);
    *wn = sndWN[i] + f * (sndWN[i + 1] - sndWN[i]);
}

/* THE 1963 PATRICK AFB REFERENCE ATMOSPHERE, the one the Shuttle's ascent
 * design used (STS-1 OFP JSC-14483 Vol 3 sec. 5.3; Smith & Weidner, NASA
 * TM X-53139, 1964), as tabulated for SVDS in JSC-08964 (Kirkpatrick,
 * "Cubic spline function interpolation in atmosphere models...", App. A,
 * IOP = 5): pressure (mb) and density (kg/m^3) at 55 of its 123 altitudes,
 * 0-66 km.  Temperature is p / (rho R).  A subtropical column: 3% thinner
 * than the 1976 standard at the ground, 2-7% denser at 10-12 km where
 * max-q is, 12% denser at 14-16 km.  Above 66 km, and with
 * YAGPC_VEHDYN_ATMOS=us1976, the 1976 standard below is used instead. */
static const double PAT_H[] = {
    0, 250, 500, 750, 1000, 1250, 1500, 1750, 2000, 2250, 2500, 2750, 3000, 3500, 4000, 4500,
    5000, 6000, 7000, 8000, 9000, 10000, 11000, 12000, 13000, 14000, 15000, 16000, 17000,
    18000, 19000, 20000, 22000, 24000, 26000, 28000, 30000, 32000, 34000, 36000, 38000, 40000,
    42000, 44000, 46000, 48000, 50000, 52000, 54000, 56000, 58000, 60000, 62000, 64000, 66000 };
static const double PAT_P[] = {      /* mb */
    1017.0147, 988.29373, 960.22651, 932.80664, 906.03418, 879.89596, 854.38573, 829.49430,
    805.21168, 781.52728, 758.43002, 735.90840, 713.95065, 671.67869, 631.51745, 593.37050,
    557.14348, 490.09912, 429.67959, 375.32040, 326.49869, 282.77555, 243.73144, 209.09281,
    178.61068, 151.99026, 128.92856, 109.11841, 92.252642, 78.097365, 66.260092, 56.315652,
    40.899191, 29.918759, 22.038159, 16.327363, 12.146273, 9.0905080, 6.8429914, 5.1807184,
    3.9447995, 3.0209180, 2.3262411, 1.8004513, 1.3994781, 1.0910568, 0.85180215, 0.66393197,
    0.51553130, 0.39852059, 0.30651143, 0.23442082, 0.17818466, 0.13454170, 0.10086976 };
static const double PAT_RHO[] = {    /* kg/m^3 */
    1.1835467, 1.1573534, 1.1312045, 1.1051789, 1.0793462, 1.0537666, 1.0284922, 1.0035670,
    0.97902601, 0.95490, 0.93122447, 0.90800345, 0.88525681, 0.84122243, 0.79915662,
    0.75904647, 0.72084275, 0.64983435, 0.58535153, 0.52651817, 0.47249382, 0.42255460,
    0.37638429, 0.33302120, 0.29232218, 0.25432637, 0.21920326, 0.18717685, 0.15845601,
    0.13239218, 0.11096236, 0.093193799, 0.066193250, 0.047478898, 0.034382489, 0.025119029,
    0.018334060, 0.013457797, 0.0099301028, 0.0073654170, 0.0054934199, 0.0041220200,
    0.0031134715, 0.0023684559, 0.0018151546, 0.0014015768, 0.0010965534, 0.00086526723,
    0.00068253221, 0.00053756684, 0.00042227457, 0.00033048920, 0.00025745233, 0.00019944483,
    0.00015352539 };
#define PAT_N (int)(sizeof PAT_H / sizeof PAT_H[0])
static int patrick(double h, double *rho, double *temp) {
    static int use = -1;
    if (use < 0) {
        const char *e = yagpc_getenv("YAGPC_VEHDYN_ATMOS");
        use = !(e != NULL && strcmp(e, "us1976") == 0);
    }
    if (!use || h >= PAT_H[PAT_N - 1]) return 0;
    if (h < 0.0) h = 0.0;
    int i = 0;
    while (i < PAT_N - 2 && h > PAT_H[i + 1]) i++;
    double f = (h - PAT_H[i]) / (PAT_H[i + 1] - PAT_H[i]);
    double p = exp(log(PAT_P[i]) + f * (log(PAT_P[i + 1]) - log(PAT_P[i]))) * 100.0;
    *rho = exp(log(PAT_RHO[i]) + f * (log(PAT_RHO[i + 1]) - log(PAT_RHO[i])));
    *temp = p / (*rho * 287.05);
    return 1;
}
static int patrick_in_use(void) {
    double r, t;
    return patrick(0.0, &r, &t);       /* the table answers at 0 m exactly when it is in use */
}
/* THE 1976 STANDARD ATMOSPHERE to 86 km, layer by layer: physics.c's
 * single exponential below 25 km is 20-26% thin where max-q happens. */
/* THE PATRICK TABLE ENDS AT 66 KM, where it is 7.5% DENSER than the 1976 standard (1.5353e-4 against 1.4288e-4 kg/m^3,
 * once the standard's heights are geopotential), and above that the standard takes over, so density, and with it q,
 * stepped as a vehicle came down through 66 km (216,535 ft, near Mach 20 on entry: 18% before the height fix below, 7.5%
 * after), and the step kicked the roll loop in every entry (ledger #363).  So
 * above 66 km the standard is scaled by 1 + (r - 1) exp(-(h - 66 km) / 8 km), r the Patrick/standard ratio at 66 km:
 * the two meet at 66 km and the excess fades out by 86 km, where the standard's own top layer ends.  Not applied
 * with YAGPC_VEHDYN_ATMOS=us1976 (no Patrick table there to match) or inside a weather sounding. */
#define ATM_BLEND_SCALE_M 8000.0
static void us1976_standard(double h, double *rho, double *temp);
static int patrick_in_use(void);
static void us1976(double h, double *rho, double *temp) {
    if (sounding(h, rho, temp)) return;
    if (patrick(h, rho, temp)) return;
    us1976_standard(h, rho, temp);
    if (h >= PAT_H[PAT_N - 1] && patrick_in_use()) {
        static double ratio = 0.0;
        if (ratio == 0.0) {
            double rp, tp, rs, ts;
            patrick(PAT_H[PAT_N - 1] - 0.01, &rp, &tp);
            us1976_standard(PAT_H[PAT_N - 1], &rs, &ts);
            ratio = rp / rs;
        }
        *rho *= 1.0 + (ratio - 1.0) * exp(-(h - PAT_H[PAT_N - 1]) / ATM_BLEND_SCALE_M);
    }
}
double vehdyn_air_density(double h_m) {
    double rho, T;
    us1976(h_m, &rho, &T);
    return rho;
}
static void us1976_standard(double h, double *rho, double *temp) {
    static const double HB[] = { 0, 11000, 20000, 32000, 47000, 51000, 71000, 86000 };
    static const double LB[] = { -0.0065, 0.0, 0.001, 0.0028, 0.0, -0.0028, -0.002 };
    static const double PB[] = { 101325.0, 22632.06, 5474.889, 868.0187, 110.9063, 66.93887,
                                 3.956420 };
    static const double TB[] = { 288.15, 216.65, 216.65, 228.65, 270.65, 270.65, 214.65 };
    if (h < 0.0) h = 0.0;
    if (h >= 86000.0) {
        *temp = 186.87;
        *rho = phys_air_density(h);
        return;
    }
    /* THE LAYER BASES ABOVE ARE GEOPOTENTIAL HEIGHTS (the standard's own definition, r0 = 6356.766 km), and h is
     * geometric: the layers were being fed h unconverted, which read every height too low by 0.7 km at 66 km and
     * 1.15 km at 86 km, so density was 12% thin at 66 km and 17% thin at 85 km, and stepped UP 19% at the 86 km
     * hand-off to phys_air_density (ledger #363). */
    h = 6356766.0 * h / (6356766.0 + h);
    int i = 0;
    while (i < 6 && h >= HB[i + 1]) i++;
    double T = TB[i] + LB[i] * (h - HB[i]), P;
    if (LB[i] == 0.0) P = PB[i] * exp(-9.80665 * 0.0289644 * (h - HB[i]) / (8.3144598 * TB[i]));
    else P = PB[i] * pow(TB[i] / T, 9.80665 * 0.0289644 / (8.3144598 * LB[i]));
    *temp = T;
    *rho = P / (287.053 * T);
}

/* An SRB's chamber pressure, psia, for the FA's transducers: 914 psia
 * (the motor's maximum, SCOM 2.16 / SODB) scaled by the thrust, which
 * puts the 50 psia separation cue (GSESRB) in the tail-off, near 123 s.
 * Ambient before ignition; negative once the boosters have gone (no
 * signal -- the words read zero). */
bool vehdyn_et_propellant(double *lo2Kg, double *lh2Kg) {
    if (asc != ASC_PAD && asc != ASC_STACK && asc != ASC_ORB_ET) return false;
    if (lo2Kg) *lo2Kg = etLo2;
    if (lh2Kg) *lh2Kg = etLh2;
    return true;
}

/* The vehicle time of SRB ignition (liftoff), or -1 before it. */
double vehdyn_srb_ignition_t(void) {
    return srbIgnT;
}

double vehdyn_srb_pc_psia(void) {
    if (asc == ASC_PAD || (asc == ASC_STACK && srbIgnT < 0.0)) return 14.7;
    if (asc != ASC_STACK) return -1.0;
    /* Head pressure per pound of thrust falls as the throat erodes: 914
     * psia at the 3.312 Mlbf peak, and "at 50 psia, an SRB may produce
     * approximately 200,000 lbs of thrust" at the end (Booster Console
     * Handbook, SRB separation) -- taken linear in time between. */
    double tau = st.t - srbIgnT, end = 121.0 * SRB_TSCALE;
    double k0 = 914.0 / 3.312e6, k1 = 50.0 / 0.2e6;
    double kk = k0 + (k1 - k0) * (tau > end ? 1.0 : tau < 0.0 ? 0.0 : tau / end);
    double pc = kk * srb_thrust_vac(tau) / LBF_N;
    double h = height_msl_m(st.r), rho, T;
    us1976(h, &rho, &T);
    double pamb = rho * 287.05 * T / 6894.757;
    return pc > pamb ? pc : pamb;
}


/* Rotate unit vector u (body) by a pitch angle (toward +Z) and a yaw angle
 * (toward +Y), degrees -- small-angle composition, then normalised. */
static void deflect(double u[3], double pitchDeg, double yawDeg) {
    double p = pitchDeg * VD_PI / 180.0, y = yawDeg * VD_PI / 180.0;
    double v[3] = { u[0] - p * u[2] - y * u[1], u[1] + y * u[0], u[2] + p * u[0] };
    double n = sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
    for (int i = 0; i < 3; i++) u[i] = v[i] / n;
}

static void add_force(double f[3], double tau[3], const double fk[3], const double pB[3]) {
    double r[3] = { pB[0] - cgB[0], pB[1] - cgB[1], pB[2] - cgB[2] };
    tau[0] += r[1] * fk[2] - r[2] * fk[1];
    tau[1] += r[2] * fk[0] - r[0] * fk[2];
    tau[2] += r[0] * fk[1] - r[1] * fk[0];
    for (int i = 0; i < 3; i++) f[i] += fk[i];
}

/* The velocity relative to the air, inertial, m/s: the air turns with the
 * Earth, and below the sounding's top it moves with the day's wind. */
static void air_velocity(double va[3]) {
    /* about the Earth's pole OF DATE, not M50's z (the B1950 pole, 0.6 deg
     * away: ~1.5 m/s of false wind at the surface) */
    double we[3];
    phys_earth_pole(we);
    for (int i = 0; i < 3; i++) we[i] *= phys_earth_rate();
    va[0] = st.v[0] - (we[1] * st.r[2] - we[2] * st.r[1]);
    va[1] = st.v[1] - (we[2] * st.r[0] - we[0] * st.r[2]);
    va[2] = st.v[2] - (we[0] * st.r[1] - we[1] * st.r[0]);
    double wE, wN, pole[3], rn = sqrt(st.r[0] * st.r[0] + st.r[1] * st.r[1] + st.r[2] * st.r[2]);
    sounding_wind(height_msl_m(st.r), &wE, &wN);
    if (wE == 0.0 && wN == 0.0) return;
    phys_earth_pole(pole);
    double up[3] = { st.r[0] / rn, st.r[1] / rn, st.r[2] / rn };
    double e[3] = { pole[1] * up[2] - pole[2] * up[1], pole[2] * up[0] - pole[0] * up[2],
                    pole[0] * up[1] - pole[1] * up[0] };
    double en = sqrt(e[0] * e[0] + e[1] * e[1] + e[2] * e[2]);
    for (int k = 0; k < 3; k++) e[k] /= en;
    double n[3] = { up[1] * e[2] - up[2] * e[1], up[2] * e[0] - up[0] * e[2],
                    up[0] * e[1] - up[1] * e[0] };
    for (int k = 0; k < 3; k++) va[k] -= wE * e[k] + wN * n[k];
}

/* The ascent's forces and torques (body), and the flows out of the tank and
 * the boosters, kg/s. */
static void ascent_loads(double f[3], double tau[3], double *mdotEt, double *mdotSrb) {
    flight_params();
    *mdotEt = *mdotSrb = 0.0;
    if (asc == ASC_NONE) return;
    tvc_signs();
    double h = height_msl_m(st.r), rho, T;
    us1976(h, &rho, &T);
    double pamb = rho * 287.05 * T;
    /* the main engines, while the tank has propellant */
    if (etLo2 > 0.0 && etLh2 > 0.0)
        for (int e = 0; e < 3; e++) {
            double pc = eiu_pc_percent(e + 1, st.t) / 100.0;
            if (pc <= 0.0) continue;
            double thr = pc * ME_TVAC_N - pamb * ME_AE_M2;
            if (thr < 0.0) thr = 0.0;
            double u[3] = { 1, 0, 0 }, pB[3], fk[3];
            deflect(u, ME_CANT_P[e] + tvcSign[0] * tvcPos[e][0], ME_CANT_Y[e] + tvcSign[1] * tvcPos[e][1]);
            to_body(ME_XYZ[e][0], ME_XYZ[e][1], ME_XYZ[e][2], pB);
            for (int i = 0; i < 3; i++) fk[i] = thr * u[i];
            add_force(f, tau, fk, pB);
            *mdotEt += pc * ME_TVAC_N / (ME_ISP_VAC * G0);
        }
    /* the boosters, once lit and while attached */
    if (asc == ASC_STACK && srbIgnT >= 0.0 && srbProp > 0.0)
        for (int b = 0; b < 2; b++) {
            double tv = srb_thrust_vac(st.t - srbIgnT);
            if (tv <= 0.0) continue;
            double thr = tv - pamb * SRB_AE_M2;
            if (thr < 0.0) thr = 0.0;
            /* rock and tilt act on axes at 45 deg to the body's: pitch and
             * yaw of the nozzle (STS 83-0008 mixing; TD0358A 5-45) */
            double rk = tvcPos[3 + b][0], tl = tvcPos[3 + b][1], pd, yd;
            if (b == 0) { pd = (rk - tl) / sqrt(2.0); yd = -(rk + tl) / sqrt(2.0); }
            else        { pd = (tl - rk) / sqrt(2.0); yd = (tl + rk) / sqrt(2.0); }
            double u[3] = { 1, 0, 0 }, pB[3], fk[3];
            deflect(u, tvcSign[2] * pd, tvcSign[3] * yd);
            to_body(SRB_NOZ_XO, b == 0 ? -SRB_YO : SRB_YO, SRB_AXIS_ZO, pB);
            for (int i = 0; i < 3; i++) fk[i] = thr * u[i];
            add_force(f, tau, fk, pB);
            *mdotSrb += tv / (SRB_ISP_VAC * G0);
        }
    /* the air: axial force against the air-relative velocity */
    aeroFb[0] = aeroFb[1] = aeroFb[2] = 0.0;
    {
        double va[3];
        air_velocity(va);
        double sp = sqrt(va[0] * va[0] + va[1] * va[1] + va[2] * va[2]);
        if (sp > 1.0 && rho > 0.0) {
            double mach = sp / sqrt(1.4 * 287.05 * T);
            if (baseOfp < 0) {
                const char *e = yagpc_getenv("YAGPC_VEHDYN_BASE");
                baseOfp = (e != NULL && strcmp(e, "ofp") == 0);
                if (baseOfp) fprintf(stderr, "vehdyn: base axial force: the OFP's wind-tunnel prediction (YAGPC_VEHDYN_BASE=ofp)\n");
            }
            double cab = baseOfp ? interp(CAB_TAB, CAB_NT, mach) : interp(CABF_TAB, CABF_NT, geodetic_h_ft(st.r));
            double q = 0.5 * rho * sp * sp, D = q * ASC_SREF_M2 * (interp(CA_TAB, CA_NT, mach) + cab);
            double R[3][3], dB[3];
            qmat_body(st.q, R);
            for (int i = 0; i < 3; i++)
                dB[i] = -D * (R[0][i] * va[0] + R[1][i] * va[1] + R[2][i] * va[2]) / sp;
            for (int i = 0; i < 3; i++) f[i] += dB[i];   /* through the CG, here */
            for (int i = 0; i < 3; i++) aeroFb[i] = dB[i];
            /* normal and side force from the angle of attack and sideslip
             * of the air-relative velocity in body axes (limited to 10 deg) */
            double vb[3];
            for (int i = 0; i < 3; i++) vb[i] = R[0][i] * va[0] + R[1][i] * va[1] + R[2][i] * va[2];
            double D2 = 180.0 / VD_PI;
            double al = atan2(vb[2], vb[0]) * D2, be = asin(vb[1] / sp) * D2;
            aeroAl = al; aeroBe = be; aeroQ = q;
            if (al > 10.0) al = 10.0;
            if (al < -10.0) al = -10.0;
            if (be > 10.0) be = 10.0;
            if (be < -10.0) be = -10.0;
            if (cnaScale < 0.0) {
                const char *e = yagpc_getenv("YAGPC_VEHDYN_CNA_SCALE");
                cnaScale = e ? atof(e) : 1.0;
            }
            double qsc = q * ASC_SREF_M2 * interp(CNA_TAB, CNA_NT, mach) * cnaScale;
            double cnal = al - interp(AL0_TAB, AL0_NT, mach);
            f[2] -= qsc * cnal;
            f[1] -= CYB_FRAC * qsc * be;
            aeroFb[2] -= qsc * cnal;
            aeroFb[1] -= CYB_FRAC * qsc * be;
        }
    }
}

/* ---------------------------------------------------------------------
 * THE ORBITER ALONE IN THE AIR: entry, TAEM and approach.
 *
 * Longitudinal aerodynamics from src/entryaero.h, generated by
 * tools/entryaero.py: wind-tunnel SHAPES (OA98, NASA CR-141550, M 5.25
 * and 10.27; LA66, NASA CR-147621, M 0.29) at the LEVEL and TRIM of the
 * STS-1 descent OFP (JSC-14483 Vol. 5, April 1979 ADDB) -- see that file.
 * Body-axis CN and CA through the MRP, X 1076.7 / Z 375.0 in, and CM about
 * it.  Lateral-directional derivatives against Mach (TP-1011 above 1.3, the
 * data book subsonic) and damping against alpha (TP-1634), linear in
 * sideslip, aileron and rudder; the rudder below Mach 1.3 and all damping
 * above it are held from where the sources stop.
 *
 * The aerosurfaces follow PASS's commands (mdmdev, FA AOD) at their rates,
 * inside their travel; the body flap runs while its up or down discrete
 * is set.  Elevon 20 deg/s, SCOM OI-25 2.8 (the ROLL/PITCH lights' drive
 * rate); travel +20/-35, the software limits printed on the F7 surface
 * position indicator (SCOM 2.7); body flap -11.7..+22.5 (same).  The
 * rudder, speedbrake and body flap RATES are PROVISIONAL until TP-1011's
 * actuator model is read.
 * ------------------------------------------------------------------- */
#include "entryaero.h"

#define EA_NM  (int)(sizeof EA_MACH / sizeof EA_MACH[0])
#define EA_NA  (int)(sizeof EA_ALPHA / sizeof EA_ALPHA[0])
#define EA_NE  (int)(sizeof EA_DE / sizeof EA_DE[0])
#define EA_NBF (int)(sizeof EA_DBF / sizeof EA_DBF[0])
#define EA_NSB (int)(sizeof EA_DSB / sizeof EA_DSB[0])
#define EA_CREF_M   (474.8 * IN_M)
#define EA_BREF_M   (936.68 * IN_M)
#define EA_ALT_M    130000.0      /* below this the tables, above the cannonball */

enum { SURF_LIB, SURF_LOB, SURF_RIB, SURF_ROB, SURF_SB, SURF_RUD, SURF_N };
static const double SURF_RATE[SURF_N] = { 20.0, 20.0, 20.0, 20.0, 10.0, 14.0 };
static const double SURF_MIN[SURF_N]  = { -35.0, -35.0, -35.0, -35.0, 0.0, -27.1 };
static const double SURF_MAX[SURF_N]  = { 20.0, 20.0, 20.0, 20.0, 98.6, 27.1 };
#define BF_RATE_DEG_S 1.3
#define BF_MIN (-11.7)
#define BF_MAX 22.5
static double surfCmd[SURF_N], surfPos[SURF_N];
static double bfPos;              /* body flap, deg, + trailing edge down */
static int bfDrive;               /* +1 down, -1 up, 0 stopped */
static bool aeroOn;               /* the tables are in charge (below EA_ALT_M) */
static double eaMach, eaCN, eaCA, eaCM;

void vehdyn_set_aerosurf(const double cmd[6], int bodyFlapDrive) {
    for (int i = 0; i < SURF_N; i++) surfCmd[i] = cmd[i];
    bfDrive = bodyFlapDrive;
}

void vehdyn_aerosurf_pos(double pos[7]) {
    for (int i = 0; i < SURF_N; i++) pos[i] = surfPos[i];
    pos[6] = bfPos;
}

/* THE LANDING GEAR AND THE DRAG CHUTE: hardwired, not the computers'.  The
 * crew's pushbuttons (F6/F8 LANDING GEAR ARM and DN, F2/F4 DRAG CHUTE ARM,
 * DPY, JETT) reach this module as one word from the panel (mdmdev.c, crew
 * type 8); the hardware latches them -- ARM then DN puts the gear down, ARM
 * then DPY puts the chute out -- and PASS learns of the gear only through
 * its uplock, door and weight-on-wheels discretes (mdmdev.c ff_discretes).
 * PASS commands none of this outside remote-control mode (GGAAUT.hal
 * 287-312). */
#define HW_GEAR_ARM   0x8000u
#define HW_GEAR_DN    0x4000u
#define HW_CHUTE_ARM  0x2000u
#define HW_CHUTE_DPY  0x1000u
#define HW_CHUTE_JETT 0x0800u
#define HW_BRAKES_ON  0x0400u  /* the brake pedals, latched on (the crew's 8-10 ft/s^2) */
#define HW_BRAKES_OFF 0x0200u
/* The AIR DATA PROBE switches (panel C3), levels rather than latches: DEPLOY
 * drives a probe out, STOW drives it in, ENABLE leaves it where it is. */
#define HW_ADP_L_DEPLOY 0x0100u
#define HW_ADP_R_DEPLOY 0x0080u
#define HW_ADP_L_STOW   0x0040u
#define HW_ADP_R_STOW   0x0020u
#define PROBE_TRAVEL_S  10.0   /* PROVISIONAL: stowed to deployed */
/* DN to down-and-locked.  The SCOM says "up to 10 seconds" (the upper bound this used to take); flight design's aero model deploys
 * the gear in 4 s (a 1 s door delay and 3 s of travel, JSC-23266 4.5.2, "based on visual timings"), and video analysis of the
 * flights puts it at about 6 s (owner, citing aviation.stackexchange.com 1109, a secondary source).  6 s, between the two. */
#define GEAR_DEPLOY_S 6.0
static bool gearArmed, gearDeploying, chuteArmed, chuteOut, chuteGone;
static double gearPos;         /* 0 stowed .. 1 down and locked */
static double chuteOutT = -1.0;
static int wowMain[2], wowNose; /* weight on the left/right main gear, the nose gear */
/* NOSE WHEEL STEERING: the angle PASS commands (CGCV_DNWC, GCDAER.hal 629-700, limited to +/-CGCS_DNWC_LIM 10 deg), set by the
 * FF MDM model (mdmdev.c) from the command's analog output.  + steers the nose wheel to the RIGHT (the sense of + yaw rate).  It
 * turns the nose gear's rolling direction about the ground normal, so the tyre's side force -- which resists slip ACROSS the
 * wheel -- yaws the Orbiter; before this every wheel rolled along the body's X axis and the rollout was steered by nothing. */
static double nwsDeg = 0.0;
void vehdyn_set_nws(double deg) {
    if (deg > 10.0) deg = 10.0;
    if (deg < -10.0) deg = -10.0;
    nwsDeg = deg;
}
double vehdyn_nws(void) { return nwsDeg; }
static bool brakesOn;
/* THE TOE BRAKES: proportional, left and right (CREW_TYPE_BRK).  Until a pedal moves, the latched BRAKES ON button works as it
 * did (both mains, full); once a toe brake has been pressed the pedals are in use and the button is ignored. */
static double toeL, toeR;
static bool toeUsed;
void vehdyn_set_brakes(double left, double right) {
    if (left < 0.0) left = 0.0;
    if (right < 0.0) right = 0.0;
    if (left > 1.0) left = 1.0;
    if (right > 1.0) right = 1.0;
    if (!toeUsed && (left > 0.0 || right > 0.0)) toeUsed = true;
    toeL = left; toeR = right;
}
/* JETT pressed while ARM was latched but before the chute was out: its relay
 * latches (its lamps light, landing-indicators-findings.md) though there is
 * nothing to release.  Not saved in captures -- the rare case only. */
static bool chuteJettEarly;
static double probePos[2];     /* left, right: 0 stowed .. 1 deployed */
static int probeDrive[2];      /* +1 out, -1 in, 0 held */

void vehdyn_hardwired(unsigned w) {
    for (int sd = 0; sd < 2; sd++) {
        unsigned dep = sd ? HW_ADP_R_DEPLOY : HW_ADP_L_DEPLOY, sto = sd ? HW_ADP_R_STOW : HW_ADP_L_STOW;
        int drv = (w & dep) ? 1 : (w & sto) ? -1 : 0;
        if (drv != probeDrive[sd] && drv != 0)
            fprintf(stderr, "vehdyn: %s air data probe %s at t=%.1f\n", sd ? "right" : "left",
                    drv > 0 ? "DEPLOYING" : "STOWING", st.t);
        probeDrive[sd] = drv;
    }
    if (w & HW_GEAR_ARM) gearArmed = true;
    if ((w & HW_GEAR_DN) && gearArmed && !gearDeploying) {
        gearDeploying = true;
        fprintf(stderr, "vehdyn: landing gear DOWN commanded at t=%.1f\n", st.t);
    }
    if (w & HW_CHUTE_ARM) chuteArmed = true;
    if ((w & HW_CHUTE_DPY) && chuteArmed && !chuteOut && !chuteGone) {
        chuteOut = true;
        chuteOutT = st.t;
        fprintf(stderr, "vehdyn: drag chute DEPLOYED at t=%.1f\n", st.t);
    }
    if ((w & HW_BRAKES_ON) && !brakesOn) {
        brakesOn = true;
        fprintf(stderr, "vehdyn: BRAKES on at t=%.1f\n", st.t);
    }
    if ((w & HW_BRAKES_OFF) && brakesOn) {
        brakesOn = false;
        fprintf(stderr, "vehdyn: brakes off at t=%.1f\n", st.t);
    }
    /* JETT works once ARM is latched (SCOM OI-28 2.14; the ECL's "JETT1,
     * JETT2 lt on"), releasing the chute if it is out. */
    if ((w & HW_CHUTE_JETT) && chuteArmed) {
        if (chuteOut && !chuteGone) {
            chuteGone = true;
            fprintf(stderr, "vehdyn: drag chute JETTISONED at t=%.1f\n", st.t);
        } else if (!chuteOut && !chuteGone) {
            chuteJettEarly = true;
        }
    }
}

/* THE CREW'S LANDING INDICATIONS (landing-indicators-findings.md, from
 * SCOM OI-28 2.14 and the Entry Checklist).  w[0], the relays: the gear's ARM
 * (0x8000, yellow) and DN (0x4000, green) pushbutton lights, which show the
 * command latched, not where the gear is; the drag chute's ARM (0x2000), DPY
 * (0x1000) and JETT (0x0800).  w[1], the gear position talkbacks from the
 * proximity switches, per gear left/nose/right: uplocked 0x8000/0x2000/0x0800,
 * down and locked 0x4000/0x1000/0x0400 -- neither is barberpole, in transit.
 * The three gears move together here (their separate timing is undocumented). */
void vehdyn_landing_status(uint16_t w[2]) {
    w[0] = (uint16_t)((gearArmed ? 0x8000u : 0) | (gearDeploying ? 0x4000u : 0) |
                      (chuteArmed ? 0x2000u : 0) | ((chuteOut || chuteGone) ? 0x1000u : 0) |
                      ((chuteGone || chuteJettEarly) ? 0x0800u : 0));
    unsigned up = gearPos <= 0.0 ? 1u : 0u, dn = gearPos >= 1.0 ? 1u : 0u;
    w[1] = (uint16_t)((up ? 0x8000u | 0x2000u | 0x0800u : 0) | (dn ? 0x4000u | 0x1000u | 0x0400u : 0));
}

void vehdyn_gear(double *pos, int wow[3]) {
    if (pos) *pos = gearPos;
    if (wow) { wow[0] = wowMain[0]; wow[1] = wowMain[1]; wow[2] = wowNose; }
}

void vehdyn_probes(double pos[2]) {
    pos[0] = probePos[0];
    pos[1] = probePos[1];
}

static void gear_slew(double dt) {
    for (int sd = 0; sd < 2; sd++) {
        probePos[sd] += probeDrive[sd] * dt / PROBE_TRAVEL_S;
        if (probePos[sd] > 1.0) probePos[sd] = 1.0;
        if (probePos[sd] < 0.0) probePos[sd] = 0.0;
    }
    if (gearDeploying && gearPos < 1.0) {
        gearPos += dt / GEAR_DEPLOY_S;
        if (gearPos >= 1.0) {
            gearPos = 1.0;
            fprintf(stderr, "vehdyn: landing gear DOWN AND LOCKED at t=%.1f\n", st.t);
        }
    }
}

/* =====================================================================
 * THE GROUND: the gear on the runway, the drag chute.  Sources and
 * confidence in ~/workspace/pass-run/entry/gear-rollout-findings.md.
 *
 * Contact points, gear down (orbiter structural inches):
 *   main  Xo 1157.9, Zo 153.7 -- PASS's own wheel point, 62.784 ft aft of
 *         and 22.405 ft below the navigation base (CGGC13.hal 486-489, used
 *         for "altitude of rear wheels", GHEUPG.hal:505); Yo -/+135, a 22.5 ft
 *         track (ESTIMATED, fits the 63 deg turnover limit)
 *   nose  Xo 410, Yo 0 (ESTIMATED from a sketch), Zo 180 -- chosen to sit the
 *         orbiter about 2 deg nose down on its wheels (the sources say -1 to
 *         -4 deg; PASS needs only theta < 0 for nose-wheel steering)
 * Struts and tyres together are one spring and damper per gear: strokes 16 in
 * main, 22 in nose (SCOM 2.14-3); springs that carry the STS-134 landing
 * weight's static share (204,462 lb, c.g. Xo 1082) in about half the stroke,
 * damped near critically -- no published constants (RP-1056 gives only the
 * form), so these are ENGINEERING ESTIMATES.  Rolling friction 0.025 on
 * concrete; brakes about 8 ft/s^2 on the mains (mu 0.25); tyres' side force
 * proportional to slip velocity up to mu 0.5.  The runway is the local
 * geodetic plane at YAGPC_GROUND_ALT_FT (default 8.3, KSC SLF).
 * Drag chute: reefed (about 90 ft^2 of drag area) for 3.5 s after the mortar,
 * fully open (about 550 ft^2) by 6.3 s (Drag Chute Summary, NTRS
 * 20130010383; the areas are ESTIMATED from STS-134's decelerations), pulling
 * from the base of the fin.
 * ===================================================================== */
#define GEAR_N 3
static const struct { double xo, yo, zo, k, c, stroke; } GEAR[GEAR_N] = {
    { 1157.9, -135.0, 153.7, 11000.0 * LBF_N / IN_M, 20000.0 * LBF_N / 0.3048, 16.0 * IN_M },
    { 1157.9,  135.0, 153.7, 11000.0 * LBF_N / IN_M, 20000.0 * LBF_N / 0.3048, 16.0 * IN_M },
    {  410.0,    0.0, 180.0,  3750.0 * LBF_N / IN_M,  6500.0 * LBF_N / 0.3048, 22.0 * IN_M },
};
#define MU_ROLL  0.025
#define MU_BRAKE 0.25
#define MU_SIDE  0.5
#define SLIP_MS  0.5                   /* slip speed at which the tyre force saturates */
#define CHUTE_REEF_FT2 90.0
#define CHUTE_FULL_FT2 550.0
#define CHUTE_XO 1600.0
#define CHUTE_ZO 550.0
static double groundFt = -1e9;
/* the physical ground under the vehicle: the nearest runway's table height when a runway table is loaded (agrees with the radar altimeter),
 * else the run's single YAGPC_GROUND_ALT_FT plane */
/* A GROUND PROVIDER, registered by landaids.c when it has a runway table (a hook, not a call: the vehicle model must link without the landing aids,
 * as the six unit tests that use vehdyn.c alone do); none registered = the run's single plane. */
static double (*groundProvider)(double dflt) = NULL;
void vehdyn_set_ground_provider(double (*fn)(double dflt)) { groundProvider = fn; }
static double ground_here(void) {
    double d = groundFt < -1e8 ? 8.3 : groundFt;
    return groundProvider ? groundProvider(d) : d;
}
static void ground_forces_body(double f[3], double tau[3]);
static bool bellyWarned;

/* Touchdowns and lift-offs, as the log's record of the landing: ground speed
 * (kt) and sink rate (ft/s) of the c.g. relative to the turning Earth. */
static void wow_log(const int was[3]) {
    static const char *NAME[3] = { "LEFT MAIN", "RIGHT MAIN", "NOSE" };
    const int now[3] = { wowMain[0], wowMain[1], wowNose };
    for (int g = 0; g < 3; g++) {
        if (now[g] == was[g]) continue;
        double p[3], wE = phys_earth_rate(), vr[3], up[3], rn = 0.0, vu = 0.0, vh = 0.0;
        phys_earth_pole(p);
        vr[0] = st.v[0] - wE * (p[1] * st.r[2] - p[2] * st.r[1]);
        vr[1] = st.v[1] - wE * (p[2] * st.r[0] - p[0] * st.r[2]);
        vr[2] = st.v[2] - wE * (p[0] * st.r[1] - p[1] * st.r[0]);
        for (int i = 0; i < 3; i++) rn += st.r[i] * st.r[i];
        rn = sqrt(rn);
        for (int i = 0; i < 3; i++) up[i] = st.r[i] / rn;
        vu = geodetic_up_speed(st.r, vr);
        for (int i = 0; i < 3; i++) vh += (vr[i] - vu * up[i]) * (vr[i] - vu * up[i]);
        fprintf(stderr, "vehdyn: %s gear %s at t=%.2f: ground speed %.1f kt, sink %.1f ft/s\n",
                NAME[g], now[g] ? "TOUCHDOWN" : "lift-off", st.t, sqrt(vh) / 0.514444, -vu / 0.3048);
    }
}

/* THE AIR AS THE PROBES MEET IT: free-stream static pressure (psf), Mach,
 * alpha and beta (deg) and dynamic pressure (psf), relative to the air --
 * entry_aero's own quantities.  False above the tables' altitude. */
bool vehdyn_air_data(double *pPsf, double *mach, double *alphaDeg, double *betaDeg, double *qPsf) {
    double h = height_msl_m(st.r);
    if (h > EA_ALT_M) return false;
    double rho, T, va[3], R[3][3], vb[3];
    us1976(h, &rho, &T);
    air_velocity(va);
    double sp = sqrt(va[0] * va[0] + va[1] * va[1] + va[2] * va[2]);
    if (sp < 1.0) sp = 1.0;
    qmat_body(st.q, R);
    for (int i = 0; i < 3; i++) vb[i] = R[0][i] * va[0] + R[1][i] * va[1] + R[2][i] * va[2];
    const double D2 = 180.0 / VD_PI, PA_PSF = 0.0208854342;
    if (pPsf) *pPsf = rho * 287.05 * T * PA_PSF;
    if (mach) *mach = sp / sqrt(1.4 * 287.05 * T);
    if (alphaDeg) *alphaDeg = atan2(vb[2], vb[0]) * D2;
    if (betaDeg) *betaDeg = asin(vb[1] / sp) * D2;
    if (qPsf) *qPsf = 0.5 * rho * sp * sp * PA_PSF;
    return true;
}

/* For the crew and the log: the lower main wheel's height above the runway
 * (ft; the gear's down position whether or not it is) and the c.g.'s ground
 * speed (kt). */
void vehdyn_ground_state(double *wheelFt, double *gsKt) {
    if (groundFt < -1e8) {
        const char *e = getenv("YAGPC_GROUND_ALT_FT");
        groundFt = (e && *e) ? atof(e) : 8.3;
    }
    double R[3][3], low = 1e30;
    qmat_body(st.q, R);
    for (int g = 0; g < 2; g++) {
        double bb[3], d[3], rp[3];
        to_body(GEAR[g].xo, GEAR[g].yo, GEAR[g].zo, bb);
        for (int i = 0; i < 3; i++) d[i] = bb[i] - cgB[i];
        for (int i = 0; i < 3; i++) rp[i] = st.r[i] + R[i][0] * d[0] + R[i][1] * d[1] + R[i][2] * d[2];
        double h = geodetic_h_ft(rp) - ground_here();
        if (h < low) low = h;
    }
    double p[3], wE = phys_earth_rate(), vr[3], rn = 0.0, vu = 0.0, vv = 0.0;
    phys_earth_pole(p);
    vr[0] = st.v[0] - wE * (p[1] * st.r[2] - p[2] * st.r[1]);
    vr[1] = st.v[1] - wE * (p[2] * st.r[0] - p[0] * st.r[2]);
    vr[2] = st.v[2] - wE * (p[0] * st.r[1] - p[1] * st.r[0]);
    for (int i = 0; i < 3; i++) rn += st.r[i] * st.r[i];
    rn = sqrt(rn);
    for (int i = 0; i < 3; i++) { vu += vr[i] * st.r[i] / rn; vv += vr[i] * vr[i]; }
    if (wheelFt) *wheelFt = low;
    if (gsKt) *gsKt = sqrt(vv > vu * vu ? vv - vu * vu : 0.0) / 0.514444;
}

static void ground_forces(double f[3], double tau[3]) {
    const int was[3] = { wowMain[0], wowMain[1], wowNose };
    ground_forces_body(f, tau);
    wow_log(was);
}

static void ground_forces_body(double f[3], double tau[3]) {
    if (groundFt < -1e8) {
        const char *e = getenv("YAGPC_GROUND_ALT_FT");
        groundFt = (e && *e) ? atof(e) : 8.3;
    }
    wowMain[0] = wowMain[1] = wowNose = 0;
    double h0 = geodetic_h_ft(st.r);
    if (h0 > ground_here() + 200.0 && !chuteOut) return;          /* nowhere near the ground */
    double R[3][3], p[3], wE = phys_earth_rate();
    qmat_body(st.q, R);
    phys_earth_pole(p);
    double a = 20925741.4698 * 0.3048, b = a * (1.0 - 1.0 / 298.3), k2 = a * a / (b * b) - 1.0;
    bool down = gearPos >= 1.0;
    if (!down && h0 < ground_here() + 30.0 && !bellyWarned) {
        fprintf(stderr, "vehdyn: on the ground WITHOUT THE GEAR DOWN at t=%.1f\n", st.t);
        bellyWarned = true;
    }
    for (int g = 0; g < GEAR_N; g++) {
        double bb[3], d[3], wd[3], dI[3], wdI[3], rp[3], vp[3];
        to_body(GEAR[g].xo, GEAR[g].yo, GEAR[g].zo + (down ? 0.0 : 60.0), bb);
        for (int i = 0; i < 3; i++) d[i] = bb[i] - cgB[i];
        wd[0] = st.w[1] * d[2] - st.w[2] * d[1];
        wd[1] = st.w[2] * d[0] - st.w[0] * d[2];
        wd[2] = st.w[0] * d[1] - st.w[1] * d[0];
        for (int i = 0; i < 3; i++) {
            dI[i] = R[i][0] * d[0] + R[i][1] * d[1] + R[i][2] * d[2];
            wdI[i] = R[i][0] * wd[0] + R[i][1] * wd[1] + R[i][2] * wd[2];
        }
        for (int i = 0; i < 3; i++) { rp[i] = st.r[i] + dI[i]; vp[i] = st.v[i] + wdI[i]; }
        double pen = (ground_here() - geodetic_h_ft(rp)) * 0.3048;
        if (pen <= 0.0) continue;
        if (g < 2) wowMain[g] = 1; else wowNose = 1;
        /* the ground's normal (geodetic) and its own velocity, inertial */
        double zp = rp[0] * p[0] + rp[1] * p[1] + rp[2] * p[2], n[3], nn = 0.0;
        for (int i = 0; i < 3; i++) { n[i] = rp[i] + k2 * zp * p[i]; nn += n[i] * n[i]; }
        nn = sqrt(nn);
        for (int i = 0; i < 3; i++) n[i] /= nn;
        double vg[3] = { wE * (p[1] * rp[2] - p[2] * rp[1]), wE * (p[2] * rp[0] - p[0] * rp[2]),
                         wE * (p[0] * rp[1] - p[1] * rp[0]) };
        double vr[3], vn = 0.0;
        for (int i = 0; i < 3; i++) { vr[i] = vp[i] - vg[i]; vn += vr[i] * n[i]; }
        double fn = GEAR[g].k * pen - GEAR[g].c * vn;
        if (pen > GEAR[g].stroke) fn += 20.0 * GEAR[g].k * (pen - GEAR[g].stroke);   /* bottomed */
        if (fn < 0.0) fn = 0.0;
        /* rolling along the body's X axis in the ground plane, slipping across it */
        double xh[3] = { R[0][0], R[1][0], R[2][0] }, xn = 0.0;
        double xd = xh[0] * n[0] + xh[1] * n[1] + xh[2] * n[2];
        for (int i = 0; i < 3; i++) { xh[i] -= xd * n[i]; xn += xh[i] * xh[i]; }
        xn = sqrt(xn);
        for (int i = 0; i < 3; i++) xh[i] /= xn;
        double yh[3] = { n[1] * xh[2] - n[2] * xh[1], n[2] * xh[0] - n[0] * xh[2], n[0] * xh[1] - n[1] * xh[0] };
        if (g == GEAR_N - 1 && nwsDeg != 0.0) {                  /* the nose wheel turned: yh is to the LEFT (n up, xh forward) */
            double d = nwsDeg * VD_PI / 180.0, c = cos(d), sn = sin(d), x2[3], y2[3];
            for (int i = 0; i < 3; i++) { x2[i] = c * xh[i] - sn * yh[i]; y2[i] = c * yh[i] + sn * xh[i]; }
            for (int i = 0; i < 3; i++) { xh[i] = x2[i]; yh[i] = y2[i]; }
        }
        double vl = 0.0, vs = 0.0;
        for (int i = 0; i < 3; i++) { vl += vr[i] * xh[i]; vs += vr[i] * yh[i]; }
        double sat = fabs(vl) < SLIP_MS ? vl / SLIP_MS : (vl > 0 ? 1.0 : -1.0);
        double brk = (g < 2 && down) ? (toeUsed ? (g == 0 ? toeL : toeR) : (brakesOn ? 1.0 : 0.0)) : 0.0;
        double mu = (down ? MU_ROLL : 0.5) + MU_BRAKE * brk;
        double fRoll = -mu * fn * sat;
        double ss = vs / SLIP_MS;
        if (ss > 1.0) ss = 1.0;
        if (ss < -1.0) ss = -1.0;
        double fs = -MU_SIDE * fn * ss;
        double F[3], Fb[3];
        for (int i = 0; i < 3; i++) F[i] = fn * n[i] + fRoll * xh[i] + fs * yh[i];
        {
            static int tr = -1;
            static double next = 0.0;
            if (tr < 0) tr = getenv("YAGPC_GROUND_TRACE") != NULL;
            if (tr && st.t >= next) {
                fprintf(stderr, "ground: t=%.3f gear %d pen %.3f m vn %+.2f fn %.0f fl %.0f fs %.0f vl %+.2f vs %+.2f\n",
                        st.t, g, pen, vn, fn, fRoll, fs, vl, vs);
                if (g == GEAR_N - 1) next = st.t + 0.25;
            }
        }
        for (int i = 0; i < 3; i++) Fb[i] = R[0][i] * F[0] + R[1][i] * F[1] + R[2][i] * F[2];
        for (int i = 0; i < 3; i++) f[i] += Fb[i];
        tau[0] += d[1] * Fb[2] - d[2] * Fb[1];
        tau[1] += d[2] * Fb[0] - d[0] * Fb[2];
        tau[2] += d[0] * Fb[1] - d[1] * Fb[0];
    }
    /* the drag chute */
    if (chuteOut && !chuteGone) {
        double since = st.t - chuteOutT, area;
        if (since < 0.0) since = 0.0;
        if (since < 1.0) area = CHUTE_REEF_FT2 * since;              /* the mortar and the canopy */
        else if (since < 3.5) area = CHUTE_REEF_FT2;
        else if (since < 6.3) area = CHUTE_REEF_FT2 + (CHUTE_FULL_FT2 - CHUTE_REEF_FT2) * (since - 3.5) / 2.8;
        else area = CHUTE_FULL_FT2;
        double va[3], rho, T;
        air_velocity(va);
        us1976(height_msl_m(st.r), &rho, &T);
        double sp = sqrt(va[0] * va[0] + va[1] * va[1] + va[2] * va[2]);
        if (sp > 1.0) {
            double q = 0.5 * rho * sp * sp, F = q * area * 0.092903, Fb[3], bb[3], d[3];
            double vb[3];
            for (int i = 0; i < 3; i++) vb[i] = R[0][i] * va[0] + R[1][i] * va[1] + R[2][i] * va[2];
            for (int i = 0; i < 3; i++) Fb[i] = -F * vb[i] / sp;
            to_body(CHUTE_XO, 0.0, CHUTE_ZO, bb);
            for (int i = 0; i < 3; i++) d[i] = bb[i] - cgB[i];
            for (int i = 0; i < 3; i++) f[i] += Fb[i];
            tau[0] += d[1] * Fb[2] - d[2] * Fb[1];
            tau[1] += d[2] * Fb[0] - d[0] * Fb[2];
            tau[2] += d[0] * Fb[1] - d[1] * Fb[0];
        }
    }
}

static void surf_slew(double dt) {
    for (int i = 0; i < SURF_N; i++) {
        double want = surfCmd[i];
        if (want > SURF_MAX[i]) want = SURF_MAX[i];
        if (want < SURF_MIN[i]) want = SURF_MIN[i];
        double d = want - surfPos[i], mx = SURF_RATE[i] * dt;
        surfPos[i] += (d > mx) ? mx : (d < -mx) ? -mx : d;
    }
    bfPos += bfDrive * BF_RATE_DEG_S * dt;
    if (bfPos > BF_MAX) bfPos = BF_MAX;
    if (bfPos < BF_MIN) bfPos = BF_MIN;
}

/* Index and fraction of v in x[0..n-1], clamped to the ends. */
static int ea_brk(const double *x, int n, double v, double *f) {
    if (v <= x[0]) { *f = 0.0; return 0; }
    if (v >= x[n - 1]) { *f = 1.0; return n - 2; }
    int i = 0;
    while (i < n - 2 && v > x[i + 1]) i++;
    *f = (v - x[i]) / (x[i + 1] - x[i]);
    return i;
}

/* One table at (Mach, alpha, deflection index d with fraction fd). */
#define EA_TAB(T, nd, d, fd, out) do {                                          \
    for (int j_ = 0; j_ < 3; j_++) {                                            \
        double a0_ = T[im][ia][d][j_] + fd * (T[im][ia][(d) + ((nd) > 1)][j_] - T[im][ia][d][j_]); \
        double a1_ = T[im][ia + 1][d][j_] + fd * (T[im][ia + 1][(d) + ((nd) > 1)][j_] - T[im][ia + 1][d][j_]); \
        double b0_ = T[im + 1][ia][d][j_] + fd * (T[im + 1][ia][(d) + ((nd) > 1)][j_] - T[im + 1][ia][d][j_]); \
        double b1_ = T[im + 1][ia + 1][d][j_] + fd * (T[im + 1][ia + 1][(d) + ((nd) > 1)][j_] - T[im + 1][ia + 1][d][j_]); \
        double m0_ = a0_ + fa * (a1_ - a0_), m1_ = b0_ + fa * (b1_ - b0_);     \
        (out)[j_] += m0_ + fm * (m1_ - m0_);                                    \
    } } while (0)

static void ea_coeffs(double mach, double alpha, double de, double dbf, double dsb, double c[3]) {
    static double logM[EA_NM];
    static int ready;
    if (!ready) { for (int i = 0; i < EA_NM; i++) logM[i] = log(EA_MACH[i]); ready = 1; }
    double fm, fa, fe, fb, fs;
    int im = ea_brk(logM, EA_NM, log(mach > 0.05 ? mach : 0.05), &fm);
    int ia = ea_brk(EA_ALPHA, EA_NA, alpha, &fa);
    int ie = ea_brk(EA_DE, EA_NE, de, &fe);
    int ib = ea_brk(EA_DBF, EA_NBF, dbf, &fb);
    int is = ea_brk(EA_DSB, EA_NSB, dsb, &fs);
    c[0] = c[1] = c[2] = 0.0;
    EA_TAB(EA_BASE, 1, 0, 0.0, c);
    EA_TAB(EA_D_ELEVON, EA_NE, ie, fe, c);
    EA_TAB(EA_D_BODYFLAP, EA_NBF, ib, fb, c);
    EA_TAB(EA_D_SPEEDBRAKE, EA_NSB, is, fs, c);
}

void vehdyn_aero_coeffs(double mach, double alpha, double de, double dbf, double dsb, double c[3]) {
    ea_coeffs(mach, alpha, de, dbf, dsb, c);
}

/* The air's force and moment on the orbiter alone, added to f and tau
 * (body, N and N m about the c.g.).  Returns false above EA_ALT_M, where
 * physics.c's drag (the cannonball) stands in. */
static bool entry_aero(double f[3], double tau[3]) {
    double h = height_msl_m(st.r);
    if (h > EA_ALT_M) return false;
    double rho, T;
    us1976(h, &rho, &T);
    double va[3];
    air_velocity(va);
    double sp = sqrt(va[0] * va[0] + va[1] * va[1] + va[2] * va[2]);
    if (sp < 1.0) return true;
    double R[3][3], vb[3];
    qmat_body(st.q, R);
    for (int i = 0; i < 3; i++) vb[i] = R[0][i] * va[0] + R[1][i] * va[1] + R[2][i] * va[2];
    const double D2 = 180.0 / VD_PI;
    double al = atan2(vb[2], vb[0]) * D2, be = asin(vb[1] / sp) * D2;
    double mach = sp / sqrt(1.4 * 287.05 * T), q = 0.5 * rho * sp * sp;
    double de = 0.25 * (surfPos[SURF_LIB] + surfPos[SURF_LOB] + surfPos[SURF_RIB] + surfPos[SURF_ROB]);
    double c[3];
    ea_coeffs(mach, al, de, bfPos, surfPos[SURF_SB], c);
    /* the gear's drag: L/D 4.5 -> ~3.95 at alpha 7 deg, i.e. CD +0.010 (FPH-ALR fig 4-14, read from the figure: LOW
     * confidence); none of the aero tables has it.  Follows the strut travel, so it ramps over the deployment (GEAR_DEPLOY_S). */
    c[1] += 0.010 * gearPos;
    /* GROUND EFFECT, from the flight-modified prediction: NASA TM-81371 (Preliminary Analysis of STS-2 Entry Flight Data) fig 24(c),
     * the increments in lift and drag coefficient against H/B (B = the 78.06 ft span; alpha 8 deg, elevon 0), read from the
     * figure (+-0.005 in dCL, +-0.001 in dCD).  "Powerful aerodynamic ground effects ... grow exponentially as the altitude
     * decreases, and the resulting increase in L/D is approximately 25 percent" (JSC-23266 FPH-ALR appendix B.4).  It replaces a
     * flat +12% lift / -11% drag with a 30 ft e-folding height, which was this file's own assumption: that gave a third of the
     * documented lift gain below 15 ft, and the Orbiter came down short and hard.  H is taken as the wheel height (the c.g.
     * less 16 ft, the wheels' touchdown height), the nearest the data allow: the figure does not define it.  Lift along the
     * wind-axis normal, drag along the flow, as body normal and axial force. */
    {
        static const double hb[] = {0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.8, 1.0};
        static const double dcl[] = {0.150, 0.082, 0.037, 0.021, 0.014, 0.010, 0.003, 0.0};
        static const double dcd[] = {-0.0125, -0.0087, -0.0059, -0.0036, -0.0017, 0.0, 0.0, 0.0};
        double hw = geodetic_h_ft(st.r) - ground_here() - 16.0;
        if (hw < 0.0) hw = 0.0;
        double x = hw / 78.06;
        if (x < 1.0) {
            int i = 0;
            while (i < 6 && x > hb[i + 1]) i++;
            double f = (x - hb[i]) / (hb[i + 1] - hb[i]);
            double dl = dcl[i] + f * (dcl[i + 1] - dcl[i]), dd = dcd[i] + f * (dcd[i + 1] - dcd[i]);
            double r = al / D2;
            c[0] += dl * cos(r) + dd * sin(r);
            c[1] += -dl * sin(r) + dd * cos(r);
        }
    }
    double qs = q * ASC_SREF_M2;
    /* lateral-directional, per degree, at this Mach (log interpolation):
     * aileron (left - right)/2, elevon pairs; rudder + trailing edge left */
    double lat[9], frac;
    {
        static double logL[sizeof EA_LAT_MACH / sizeof EA_LAT_MACH[0]];
        static int ready;
        const int nl = (int)(sizeof EA_LAT_MACH / sizeof EA_LAT_MACH[0]);
        if (!ready) { for (int i = 0; i < nl; i++) logL[i] = log(EA_LAT_MACH[i]); ready = 1; }
        int i = ea_brk(logL, nl, log(mach > 0.05 ? mach : 0.05), &frac);
        for (int k = 0; k < 9; k++) lat[k] = EA_LAT[i][k] + frac * (EA_LAT[i + 1][k] - EA_LAT[i][k]);
    }
    double da = 0.25 * ((surfPos[SURF_LIB] + surfPos[SURF_LOB]) - (surfPos[SURF_RIB] + surfPos[SURF_ROB]));
    double dr = surfPos[SURF_RUD];
    double cy = lat[0] * be + lat[3] * da + lat[6] * dr;
    double cn = lat[1] * be + lat[4] * da + lat[7] * dr;
    double cl = lat[2] * be + lat[5] * da + lat[8] * dr;
    /* damping, per radian, on rate x length / 2V (TP-1634, against alpha) */
    double dmp[5], fd;
    {
        const int nd = (int)(sizeof EA_DAMP_ALPHA / sizeof EA_DAMP_ALPHA[0]);
        int i = ea_brk(EA_DAMP_ALPHA, nd, al, &fd);
        for (int k = 0; k < 5; k++) dmp[k] = EA_DAMP[i][k] + fd * (EA_DAMP[i + 1][k] - EA_DAMP[i][k]);
    }
    double bs = EA_BREF_M / (2.0 * sp), cs = EA_CREF_M / (2.0 * sp);
    double cm = c[2] + dmp[0] * st.w[1] * cs;
    cl += bs * (dmp[1] * st.w[0] + dmp[2] * st.w[2]);
    cn += bs * (dmp[3] * st.w[0] + dmp[4] * st.w[2]);
    double fk[3] = { -c[1] * qs, cy * qs, -c[0] * qs }, pB[3];   /* CA aft, CY right, CN up (-Z) */
    to_body(1076.7, 0.0, 375.0, pB);
    add_force(f, tau, fk, pB);
    tau[0] += cl * qs * EA_BREF_M;                           /* + right wing down */
    tau[1] += cm * qs * EA_CREF_M;                           /* + nose up */
    tau[2] += cn * qs * EA_BREF_M;                           /* + nose right */
    for (int i = 0; i < 3; i++) aeroFb[i] = fk[i];
    aeroAl = al; aeroBe = be; aeroQ = q;
    eaMach = mach; eaCN = c[0]; eaCA = c[1]; eaCM = cm;
    return true;
}

/* The bank angle (deg, + right wing down): the body's up (-Z) about the
 * air-relative velocity, from the local vertical's plane through it --
 * where entry guidance's bank command is measured. */
static double bank_deg(void) {
    double va[3], R[3][3], rn = 0.0, vn = 0.0;
    air_velocity(va);
    qmat_body(st.q, R);                                 /* body -> inertial */
    for (int i = 0; i < 3; i++) { rn += st.r[i] * st.r[i]; vn += va[i] * va[i]; }
    rn = sqrt(rn); vn = sqrt(vn);
    if (vn < 1.0) return 0.0;
    double v[3], u[3], zb[3], uv = 0.0, zv = 0.0;
    for (int i = 0; i < 3; i++) { v[i] = va[i] / vn; u[i] = st.r[i] / rn; zb[i] = -R[i][2]; }
    for (int i = 0; i < 3; i++) { uv += u[i] * v[i]; zv += zb[i] * v[i]; }
    double l0[3], zp[3], rt[3], c = 0.0, s = 0.0;
    for (int i = 0; i < 3; i++) { l0[i] = u[i] - uv * v[i]; zp[i] = zb[i] - zv * v[i]; }
    rt[0] = v[1] * u[2] - v[2] * u[1];                  /* right: forward x up */
    rt[1] = v[2] * u[0] - v[0] * u[2];
    rt[2] = v[0] * u[1] - v[1] * u[0];
    for (int i = 0; i < 3; i++) { c += zp[i] * l0[i]; s += zp[i] * rt[i]; }
    return atan2(s, c) * 180.0 / VD_PI;
}

/* With the state log, every 5 s in the air: Mach, alpha, beta, qbar,
 * the coefficients and the surfaces; then the bank angle and the body
 * rates (deg/s). */
static void entry_log(void) {
    static double last = -1e9;
    double hFt = geodetic_h_ft(st.r) - ground_here();
    /* YAGPC_ENTRY_LOG_S: the spacing above 400 ft (default 5 s).  A crew model that flies the pitch axis from this log
     * needs fresher alpha than 5 s: with 5 s its attitude estimate drifts and the preflare porpoises in some runs. */
    static double every = -1.0;
    if (every < 0.0) {
        const char *e = yagpc_getenv("YAGPC_ENTRY_LOG_S");
        every = (e != NULL && atof(e) >= 0.25) ? atof(e) : 5.0;
    }
    if (!aeroOn || st.t - last < (hFt < 400.0 ? 0.25 : every)) return;   /* the flare and touchdown at 4 Hz */
    last = st.t;
    double r = aeroAl / (180.0 / VD_PI);
    double cl = eaCN * cos(r) - eaCA * sin(r), cd = eaCN * sin(r) + eaCA * cos(r);
    const double D2 = 180.0 / VD_PI;
    fprintf(stderr, "vehdyn-entry: t=%.1f h=%.0f ft M=%.3f alpha=%.2f beta=%.2f q=%.1f psf CL=%.4f "
                    "CD=%.4f L/D=%.3f CM=%+.4f elev=%.2f %.2f %.2f %.2f sb=%.1f rud=%.1f bf=%.2f (drive %+d) "
                    "bank=%.1f p=%.2f q_b=%.2f r=%.2f\n",
            st.t, height_m(st.r) / 0.3048, eaMach, aeroAl, aeroBe, aeroQ / 47.880259, cl, cd,
            cd != 0.0 ? cl / cd : 0.0, eaCM, surfPos[SURF_LIB], surfPos[SURF_LOB], surfPos[SURF_RIB],
            surfPos[SURF_ROB], surfPos[SURF_SB], surfPos[SURF_RUD], bfPos, bfDrive,
            bank_deg(), st.w[0] * D2, st.w[1] * D2, st.w[2] * D2);
    if (hFt < 400.0) {            /* the flare: c.g. height above the runway, its sink, the pitch rate (+ nose up) */
        double p[3], wE = phys_earth_rate(), vr[3], rn = 0.0, vu = 0.0;
        phys_earth_pole(p);
        vr[0] = st.v[0] - wE * (p[1] * st.r[2] - p[2] * st.r[1]);
        vr[1] = st.v[1] - wE * (p[2] * st.r[0] - p[0] * st.r[2]);
        vr[2] = st.v[2] - wE * (p[0] * st.r[1] - p[1] * st.r[0]);
        for (int i = 0; i < 3; i++) rn += st.r[i] * st.r[i];
        rn = sqrt(rn);
        vu = geodetic_up_speed(st.r, vr);
        fprintf(stderr, "vehdyn-flare: t=%.2f hcg=%.1f ft sink=%.2f ft/s pitch_rate=%.2f deg/s\n", st.t, hFt, -vu / 0.3048,
                st.w[1] * (180.0 / VD_PI));
    }
}

/* The gimbals follow their commands at TVC_RATE_DEG_S, inside their limits. */
static void tvc_slew(double dt) {
    for (int a = 0; a < 5; a++)
        for (int x = 0; x < 2; x++) {
            double lim = a < 3 ? (x == 0 ? ME_LIM_P : ME_LIM_Y) : SRB_LIM;
            double want = tvcCmd[a][x];
            if (want > lim) want = lim;
            if (want < -lim) want = -lim;
            double d = want - tvcPos[a][x], mx = TVC_RATE_DEG_S * dt;
            tvcPos[a][x] += (d > mx) ? mx : (d < -mx) ? -mx : d;
        }
}

/* THE PAD: where the stack is at time t, held to the Earth. */
/* With the state log, during the ascent: the body rates (deg/s), local
 * up in body axes, and the gimbal positions (deg) -- to see a TVC loop's
 * sense at a glance. */
static void ascent_log(void) {
    if (asc == ASC_NONE) return;
    double R[3][3], rn = sqrt(st.r[0] * st.r[0] + st.r[1] * st.r[1] + st.r[2] * st.r[2]), up[3];
    qmat_body(st.q, R);                     /* body -> inertial */
    for (int i = 0; i < 3; i++)
        up[i] = (R[0][i] * st.r[0] + R[1][i] * st.r[1] + R[2][i] * st.r[2]) / rn;
    const double D = 180.0 / VD_PI;
    fprintf(stderr, "vehdyn-asc: t=%.2f w=%.2f %.2f %.2f up_b=%.3f %.3f %.3f "
                    "alpha=%.2f beta=%.2f q=%.0f nz=%.3f ny=%.3f nx=%.3f "
                    "me_p=%.2f %.2f %.2f me_y=%.2f %.2f %.2f srb_rt=%.2f %.2f %.2f %.2f "
                    "h_ft=%.0f hdot_fts=%.1f\n",
            st.t, st.w[0] * D, st.w[1] * D, st.w[2] * D, up[0], up[1], up[2],
            aeroAl, aeroBe, aeroQ / 47.880259, -sfB[2] / 9.80665, sfB[1] / 9.80665, sfB[0] / 9.80665,
            tvcPos[0][0], tvcPos[1][0], tvcPos[2][0], tvcPos[0][1], tvcPos[1][1], tvcPos[2][1],
            tvcPos[3][0], tvcPos[3][1], tvcPos[4][0], tvcPos[4][1], geodetic_h_ft(st.r),
            (st.r[0] * st.v[0] + st.r[1] * st.v[1] + st.r[2] * st.v[2]) / rn / 0.3048);
}

static void pad_state(double t) {
    double M[3][3];                                  /* inertial -> Earth-fixed */
    phys_inertial_to_earth(t, M);
    double Rbi[3][3];                                /* body -> inertial = M^T Cbe */
    for (int i = 0; i < 3; i++)
        for (int j = 0; j < 3; j++)
            Rbi[i][j] = M[0][i] * padCbe[0][j] + M[1][i] * padCbe[1][j] + M[2][i] * padCbe[2][j];
    /* the CG: the nav base less the body vector from CG to nav base */
    double nb[3], dEf[3], d[3];
    to_body(NB_XO, NB_YO, NB_ZO, nb);
    for (int i = 0; i < 3; i++) d[i] = nb[i] - cgB[i];
    for (int i = 0; i < 3; i++)
        dEf[i] = padCbe[i][0] * d[0] + padCbe[i][1] * d[1] + padCbe[i][2] * d[2];
    double rEf[3] = { padR[0] - dEf[0], padR[1] - dEf[1], padR[2] - dEf[2] };
    for (int i = 0; i < 3; i++) st.r[i] = M[0][i] * rEf[0] + M[1][i] * rEf[1] + M[2][i] * rEf[2];
    /* turning with the Earth about its pole of date (not M50's z, the B1950
     * pole 0.6 deg away -- which left the stack 1.5 m/s off rest on the pad,
     * found by the Mac portview session from TRU1's positions) */
    double w = phys_earth_rate(), pole[3], wv[3];
    phys_earth_pole(pole);
    for (int i = 0; i < 3; i++) wv[i] = w * pole[i];
    st.v[0] = wv[1] * st.r[2] - wv[2] * st.r[1];
    st.v[1] = wv[2] * st.r[0] - wv[0] * st.r[2];
    st.v[2] = wv[0] * st.r[1] - wv[1] * st.r[0];
    /* the attitude, as a quaternion, and the Earth's rate in body axes */
    double tr = Rbi[0][0] + Rbi[1][1] + Rbi[2][2], q[4];
    if (tr > 0.0) {
        double s4 = sqrt(tr + 1.0) * 2.0;
        q[0] = 0.25 * s4; q[1] = (Rbi[2][1] - Rbi[1][2]) / s4;
        q[2] = (Rbi[0][2] - Rbi[2][0]) / s4; q[3] = (Rbi[1][0] - Rbi[0][1]) / s4;
    } else if (Rbi[0][0] > Rbi[1][1] && Rbi[0][0] > Rbi[2][2]) {
        double s4 = sqrt(1.0 + Rbi[0][0] - Rbi[1][1] - Rbi[2][2]) * 2.0;
        q[0] = (Rbi[2][1] - Rbi[1][2]) / s4; q[1] = 0.25 * s4;
        q[2] = (Rbi[0][1] + Rbi[1][0]) / s4; q[3] = (Rbi[0][2] + Rbi[2][0]) / s4;
    } else if (Rbi[1][1] > Rbi[2][2]) {
        double s4 = sqrt(1.0 + Rbi[1][1] - Rbi[0][0] - Rbi[2][2]) * 2.0;
        q[0] = (Rbi[0][2] - Rbi[2][0]) / s4; q[1] = (Rbi[0][1] + Rbi[1][0]) / s4;
        q[2] = 0.25 * s4; q[3] = (Rbi[1][2] + Rbi[2][1]) / s4;
    } else {
        double s4 = sqrt(1.0 + Rbi[2][2] - Rbi[0][0] - Rbi[1][1]) * 2.0;
        q[0] = (Rbi[1][0] - Rbi[0][1]) / s4; q[1] = (Rbi[0][2] + Rbi[2][0]) / s4;
        q[2] = (Rbi[1][2] + Rbi[2][1]) / s4; q[3] = 0.25 * s4;
    }
    memcpy(st.q, q, sizeof q);
    for (int i = 0; i < 3; i++)                      /* R^T (w pole) */
        st.w[i] = Rbi[0][i] * wv[0] + Rbi[1][i] * wv[1] + Rbi[2][i] * wv[2];
    st.t = t;
}

/* Put the stack on the pad (YAGPC_VEHDYN_PAD), at time t. */
static void pad_init(double t) {
    flight_params();
    const char *az = yagpc_getenv("YAGPC_VEHDYN_PAD_AZ");
    if (az != NULL) padAz = atof(az);
    const char *alt = yagpc_getenv("YAGPC_VEHDYN_PAD_ALT");
    if (alt != NULL) padAltM = atof(alt);
    const char *plat = yagpc_getenv("YAGPC_VEHDYN_PAD_LAT"), *plon = yagpc_getenv("YAGPC_VEHDYN_PAD_LON");
    if (plat != NULL && plon != NULL) {              /* both or neither: half a position is no pad */
        padLatRad = atof(plat) * VD_PI / 180.0;
        padLonRad = atof(plon) * VD_PI / 180.0;
    } else {
        padLatRad = PAD_LAT_RAD_DEFAULT;
        padLonRad = PAD_LON_RAD_DEFAULT;
    }
    /* ON PASS'S OWN ELLIPSOID, as GNKGEO.hal converts the same I-loads: the
     * equatorial radius 20,925,646.3255 ft (CGNS_EARTH_EQU_RADIUS_D) and
     * flattening 1/298.3 -- so that the truth's nav base is exactly above
     * where PASS's navigation starts it (WGS-84 put it 9 ft away). */
    double a = 20925741.4698 * 0.3048, f = 1.0 / 298.3, e2 = f * (2.0 - f);
    double sl = sin(PAD_LAT_RAD), cl = cos(PAD_LAT_RAD), so = sin(PAD_LON_RAD), co = cos(PAD_LON_RAD);
    double N = a / sqrt(1.0 - e2 * sl * sl);
    padR[0] = (N + padAltM) * cl * co;
    padR[1] = (N + padAltM) * cl * so;
    padR[2] = (N * (1.0 - e2) + padAltM) * sl;
    double up[3] = { cl * co, cl * so, sl }, east[3] = { -so, co, 0.0 },
           north[3] = { -sl * co, -sl * so, cl };
    double A = padAz * VD_PI / 180.0, zb[3], yb[3];
    for (int i = 0; i < 3; i++) zb[i] = cos(A) * north[i] + sin(A) * east[i];
    /* body Y = Z x X */
    yb[0] = zb[1] * up[2] - zb[2] * up[1];
    yb[1] = zb[2] * up[0] - zb[0] * up[2];
    yb[2] = zb[0] * up[1] - zb[1] * up[0];
    for (int i = 0; i < 3; i++) { padCbe[i][0] = up[i]; padCbe[i][1] = yb[i]; padCbe[i][2] = zb[i]; }
    asc = ASC_PAD;
    etLo2 = ET_LO2_KG; etLh2 = ET_LH2_KG; srbProp = SRB_PROP_KG;
    srbIgnT = -1.0;
    memset(tvcPos, 0, sizeof tvcPos);
    phys_set_drag(0.0, 0.0, 0.0, 0.0);           /* the stack's air is ascent_loads' */
    mass_properties();
    pad_state(t);
    fprintf(stderr, "vehdyn: the stack is on the pad at %.5f N %.5f E, nav base %.2f m up, belly toward "
                    "%.0f deg; %.0f kg\n", PAD_LAT_RAD * 180 / VD_PI, PAD_LON_RAD * 180 / VD_PI, padAltM,
                    padAz, st.mass);
}

/* The events that change what the vehicle is, as the MECs fire them. */
static void ascent_events(void) {
    if (asc == ASC_PAD) {
        double ig = mec_fired_at(MEC_SRM_IGN);
        if (ig >= 0.0 && st.t >= ig) {
            asc = ASC_STACK;
            srbIgnT = ig;
            fprintf(stderr, "vehdyn: LIFTOFF -- the hold-down posts let go at t=%.3f; the stack %.0f lb, "
                            "the ET's propellant %.0f lb (LO2 %.0f, LH2 %.0f)\n", st.t,
                    st.mass / 0.45359237, (etLo2 + etLh2) / 0.45359237, etLo2 / 0.45359237,
                    etLh2 / 0.45359237);
        }
    } else if (asc == ASC_STACK) {
        double sep = mec_fired_at(MEC_SRB_SEP);
        if (sep >= 0.0 && st.t >= sep) {
            asc = ASC_ORB_ET;
            fprintf(stderr, "vehdyn: SRB SEPARATION at t=%.3f, %.0f kg of booster gone\n", st.t,
                    2.0 * (SRB_INERT_KG + srbProp));
            budget_report("SRB separation");
            srbProp = 0.0;
            mass_properties();
        }
    } else if (asc == ASC_ORB_ET) {
        double sep = mec_fired_at(MEC_ET_SEP);
        if (sep >= 0.0 && st.t >= sep) {
            asc = ASC_NONE;
            fprintf(stderr, "vehdyn: ET SEPARATION at t=%.3f; %.0f kg LO2 and %.0f kg LH2 left in it\n",
                    st.t, etLo2, etLh2);
            budget_report("ET separation");
            phys_set_drag(2.2, 40.0, 220.0, 360.0);
            mass_properties();
        }
    }
}

static void qmat_body(const double q[4], double R[3][3]) {
    double w = q[0], x = q[1], y = q[2], z = q[3];
    R[0][0] = 1 - 2 * (y * y + z * z); R[0][1] = 2 * (x * y - w * z); R[0][2] = 2 * (x * z + w * y);
    R[1][0] = 2 * (x * y + w * z); R[1][1] = 1 - 2 * (x * x + z * z); R[1][2] = 2 * (y * z - w * x);
    R[2][0] = 2 * (x * z - w * y); R[2][1] = 2 * (y * z + w * x); R[2][2] = 1 - 2 * (x * x + y * y);
}

/* Total mass, the CG (as an offset from the dry CG) and the inertia tensor
 * about it, from the dry vehicle and the propellant left: parallel-axis
 * shifts of the dry body and of each module's propellant as a point mass. */
/* WHAT THE ORBITER SHEDS ON THE WAY UP besides the OMS assist and the RCS:
 * the APUs' hydrazine -- monopropellant, so the decomposition gas vented is
 * the whole loss -- 49 lb each over their 18:55-19:19 ascent runs (STS-134
 * Mission Report p. 46), taken from ignition to the 858 s the APUs were shut
 * down (APU-1, 2, 3 at 845, 859, 871 s: 858 is the middle), as the 858/(287+
 * 858) of it falling after SRB ignition (they start at T-287 s; the liftoff
 * weight has the rest gone); and the water spray boilers' PGME/water, 3.6 +
 * 2.8 + 4.2 lb from about 539 s (13:05:27) to the shutdown (p. 47).  The air
 * in the payload bay and cabin, the MPS residual dump and the fuel cells'
 * reactants are real too and not here: no number is printed for them.  Taken
 * off the dry mass, linearly in time, at each mass update. */
#define APU_ASCENT_LB    (3.0 * 49.0 * 858.0 / (287.0 + 858.0))
#define WSB_ASCENT_LB    (3.6 + 2.8 + 4.2)
#define ASCENT_END_S     858.0
#define WSB_START_S      539.0
static double consumables_kg(void) {
    if (srbIgnT < 0.0) return 0.0;
    double tau = st.t - srbIgnT;
    double a = tau <= 0.0 ? 0.0 : tau >= ASCENT_END_S ? 1.0 : tau / ASCENT_END_S;
    double w = tau <= WSB_START_S ? 0.0 : tau >= ASCENT_END_S ? 1.0
             : (tau - WSB_START_S) / (ASCENT_END_S - WSB_START_S);
    return (APU_ASCENT_LB * a + WSB_ASCENT_LB * w) * LB_KG;
}

static void mass_properties(void) {
    flight_params();
    double dry = dryKg - consumables_kg();
    double m = dry, c[3] = { 0, 0, 0 };
    double tank[NMOD][3];
    for (int k = 0; k < NMOD; k++) {
        to_body(TANK_XYZ[k][0], TANK_XYZ[k][1], TANK_XYZ[k][2], tank[k]);
        m += prop[k];
        for (int i = 0; i < 3; i++) c[i] += prop[k] * tank[k][i];
    }
    /* THE STACK'S OTHER PARTS while attached (see the ascent, below) */
    double part[6][4];               /* body x, y, z, kg */
    int np = 0;
    if (asc != ASC_NONE) {
        double b[3];
        to_body(ET_INERT_XO, 0.0, ET_AXIS_ZO, b);
        part[np][0] = b[0]; part[np][1] = b[1]; part[np][2] = b[2]; part[np++][3] = ET_INERT_KG;
        to_body(ET_LO2_XO, 0.0, ET_AXIS_ZO, b);
        part[np][0] = b[0]; part[np][1] = b[1]; part[np][2] = b[2]; part[np++][3] = etLo2;
        to_body(ET_LH2_XO, 0.0, ET_AXIS_ZO, b);
        part[np][0] = b[0]; part[np][1] = b[1]; part[np][2] = b[2]; part[np++][3] = etLh2;
        if (asc == ASC_PAD || asc == ASC_STACK)
            for (int k = 0; k < 2; k++) {
                to_body(SRB_XO, k ? SRB_YO : -SRB_YO, SRB_AXIS_ZO, b);
                part[np][0] = b[0]; part[np][1] = b[1]; part[np][2] = b[2];
                part[np++][3] = SRB_INERT_KG + srbProp;
            }
    }
    for (int k = 0; k < np; k++) {
        m += part[k][3];
        for (int i = 0; i < 3; i++) c[i] += part[k][3] * part[k][i];
    }
    for (int i = 0; i < 3; i++) c[i] /= m;
    double I[3][3] = { { DRY_IXX, 0, 0 }, { 0, DRY_IYY, 0 }, { 0, 0, DRY_IZZ } };
    for (int k = 0; k < np; k++) {
        /* each part: a point mass at its centre plus its own inertia as a
         * cylinder along body X (tank or booster) */
        double p[3] = { part[k][0] - c[0], part[k][1] - c[1], part[k][2] - c[2] };
        double pp = p[0] * p[0] + p[1] * p[1] + p[2] * p[2], mk = part[k][3];
        double rad = (k < 3) ? ET_RADIUS_M : SRB_RADIUS_M, len = (k < 3) ? 15.0 : 45.0;
        double ia = 0.5 * mk * rad * rad, it = mk * (3 * rad * rad + len * len) / 12.0;
        I[0][0] += ia; I[1][1] += it; I[2][2] += it;
        for (int i = 0; i < 3; i++)
            for (int j = 0; j < 3; j++)
                I[i][j] += mk * ((i == j ? pp : 0.0) - p[i] * p[j]);
    }
    /* the dry body, from its own CG (the origin) to the new one */
    double d[3] = { -c[0], -c[1], -c[2] };
    double dd = d[0] * d[0] + d[1] * d[1] + d[2] * d[2];
    for (int i = 0; i < 3; i++)
        for (int j = 0; j < 3; j++)
            I[i][j] += dry * ((i == j ? dd : 0.0) - d[i] * d[j]);
    for (int k = 0; k < NMOD; k++) {
        double p[3] = { tank[k][0] - c[0], tank[k][1] - c[1], tank[k][2] - c[2] };
        double pp = p[0] * p[0] + p[1] * p[1] + p[2] * p[2];
        for (int i = 0; i < 3; i++)
            for (int j = 0; j < 3; j++)
                I[i][j] += prop[k] * ((i == j ? pp : 0.0) - p[i] * p[j]);
    }
    st.mass = m;
    memcpy(st.I, I, sizeof I);
    memcpy(cgB, c, sizeof c);
}

/* An engine's thrust as a fraction of full: 1 burning, falling through the
 * tail-off, 0 with its pod dry. */
static double oms_fraction(int e) {
    if (prop[3 + e] <= 0.0) return 0.0;
    if (oms[e].fire) return 1.0;
    return (oms[e].tail > 0.0) ? oms[e].tail / OMS_TAILOFF_S : 0.0;
}

/* The force and the torque about the current CG of the jets that are on. */
static void jet_loads(double f[3], double tau[3], double *mdot) {
    f[0] = f[1] = f[2] = tau[0] = tau[1] = tau[2] = 0.0;
    for (int m = 0; m < NMOD; m++) mdot[m] = 0.0;
    for (int k = 0; k < VEHDYN_NJETS; k++) {
        if (!on[k]) continue;
        if (jetAge[k] < jet_delay_s()) continue;    /* still in the 15 ms tail-on */
        const Jet *j = &JETS[k];
        int mod = jet_module(j);
        if (prop[mod] <= 0.0) continue;             /* a dry module fires nothing */
        double u[3], p[3], r[3], fk[3], t[3];
        jet_axis(j, u);
        to_body(j->xo, j->yo, j->zo, p);
        for (int i = 0; i < 3; i++) { r[i] = p[i] - cgB[i]; fk[i] = jet_thrust(j) * u[i]; }
        t[0] = r[1] * fk[2] - r[2] * fk[1];
        t[1] = r[2] * fk[0] - r[0] * fk[2];
        t[2] = r[0] * fk[1] - r[1] * fk[0];
        for (int i = 0; i < 3; i++) { f[i] += fk[i]; tau[i] += t[i]; }
        mdot[mod] += jet_mdot(j);
    }
    for (int e = 0; e < 2; e++) {
        double frac = oms_fraction(e);
        if (frac <= 0.0) continue;
        double P = OMS_CANT_P - oms[e].pos[0] * VD_PI / 180.0;
        double Y = oms[e].pos[1] * VD_PI / 180.0 + (e == 0 ? OMS_CANT_Y : -OMS_CANT_Y);
        double u[3] = { cos(P) * cos(Y), sin(Y), sin(P) * cos(Y) }, p[3], r[3], fk[3];
        to_body(OMS_XYZ[e][0], OMS_XYZ[e][1], OMS_XYZ[e][2], p);
        for (int i = 0; i < 3; i++) { r[i] = p[i] - cgB[i]; fk[i] = frac * OMS_THRUST_N * u[i]; }
        tau[0] += r[1] * fk[2] - r[2] * fk[1];
        tau[1] += r[2] * fk[0] - r[0] * fk[2];
        tau[2] += r[0] * fk[1] - r[1] * fk[0];
        for (int i = 0; i < 3; i++) f[i] += fk[i];
        mdot[3 + e] += frac * OMS_THRUST_N / (OMS_ISP_S * G0);
    }
}

/* The actuators, and the tail-off, dt seconds on. */
static void oms_slew(double dt) {
    for (int e = 0; e < 2; e++) {
        oms[e].tail -= dt;
        if (oms[e].tail < 0.0) oms[e].tail = 0.0;
    }
    static const double LIM[2] = { 7.0, 8.0 };
    for (int e = 0; e < 2; e++) {
        if (!oms[e].powered) continue;
        for (int a = 0; a < 2; a++) {
            double want = oms[e].cmd[a];
            if (want > LIM[a]) want = LIM[a];
            if (want < -LIM[a]) want = -LIM[a];
            double d = want - oms[e].pos[a], mx = OMS_SLEW_DEG_S * dt;
            oms[e].pos[a] += (d > mx) ? mx : (d < -mx) ? -mx : d;
        }
    }
}

/* THE ORBITER STARTED OFF ANOTHER VEHICLE, for a run that begins in the
 * middle of a rendezvous instead of flying the two days of phasing to it
 * (RENDEZVOUS_PLAN.md, M1):
 *
 *   YAGPC_VEHDYN_START_REL=NORAD,X,Y,Z,XD,YD,ZD[,UNIX]
 *
 * puts the Orbiter at that state relative to the vehicle NORAD, which must
 * be a "target" line of YAGPC_VEHDYN_TARGETS (see OTHER VEHICLES, below),
 * when the calendar becomes known -- when the timing unit first tells this
 * module what Unix time its clock's zero is.  That is not the run's start
 * time: the timing unit's GMT includes the time the computers sat in HALT
 * while the crew set up the IPL, a minute or two.  So the state is the one
 * at UNIX (Unix time, seconds), when given: the target is carried from its
 * file's epoch to UNIX, the Orbiter placed off it there, and carried from
 * UNIX to the clock's present by gravity alone (the same field; a minute or
 * two of the Orbiter's drag is centimetres).  Without UNIX the state is
 * taken to be the present one.
 *
 * The numbers are PASS's own relative coordinates, so that a state worked
 * out from the rendezvous checklist's target sets goes in as it stands: the
 * target-centred CURVILINEAR LVLH frame of orbit targeting, GWJ_ORB_TGT_
 * REL_COMP (GWJORB.hal), metres and metres a second.  X is the arc along the
 * target's orbit (+ ahead), Y is along -(r x v), the negative orbit normal
 * (+ to the right of the track; NOTE: the opposite of the "near" lines'
 * +y), Z is the height below the target's radius (+ down); the rates are
 * those seen in the rotating frame.  The SPEC 34 offsets (kft, the
 * checklist's DX DY DZ) are in this frame (GWRORB.hal: COMPUTE T1 hands
 * GWJ the T2 offset to turn into an aim point).
 *
 * The attitude is the LVLH one -- body +X along the track, +Z down
 * (+XVV -ZLV: the payload bay to zenith), turning at the orbital rate so it
 * stays there -- unless YAGPC_VEHDYN_ATT gives another, with
 * YAGPC_VEHDYN_RATE's rates.  A restored capture is never moved: the vehicle
 * is where it was. */
static struct {
    bool pending;
    int norad;
    double rel[6];
    double unix;              /* when rel holds; < 0 the moment of placing */
    bool keepAtt;             /* YAGPC_VEHDYN_ATT given: leave the attitude be */
} startRel;

/* Depletion before a resumed mission segment, after liftoff dry mass is fixed. */
static void propellant_used(const char *name, int first, int count) {
    const char *text = yagpc_getenv(name);
    if (!text || !*text) return;
    double used[3];
    for (int k = 0; k < count; k++) {
        char *end;
        used[k] = strtod(text, &end);
        if (end == text || !isfinite(used[k]) || used[k] < 0.0 ||
            used[k] * LB_KG > prop[first + k]) goto invalid;
        while (*end == ' ' || *end == '\t') end++;
        if (k + 1 < count) {
            if (*end != ',') goto invalid;
            text = end + 1;
        } else if (*end != '\0') goto invalid;
    }
    for (int k = 0; k < count; k++) prop[first + k] -= used[k] * LB_KG;
    return;
invalid:
    fprintf(stderr, "vehdyn: invalid %s; propellant unchanged\n", name);
}

void vehdyn_reset(double t) {
    flight_params();
    memset(&st, 0, sizeof st);
    dock_reset();
    for (int k = 0; k < 3; k++) prop[k] = RCS_LOAD_KG(k);
    prop[3] = OMS_LOAD_LB[0] * LB_KG;
    prop[4] = OMS_LOAD_LB[1] * LB_KG;
    {
        const char *e = yagpc_getenv("YAGPC_VEHDYN_ORBITER_KG");
        double kg = e ? atof(e) : 0.0, p = 0.0;
        for (int k = 0; k < NMOD; k++) p += prop[k];
        dryKg = (kg > p + 50000.0) ? kg - p : DRY_MASS_KG;
        if (kg > 0.0)
            fprintf(stderr, "vehdyn: the orbiter %.0f kg at liftoff (dry %.0f + propellant %.0f)\n",
                    dryKg + p, dryKg, p);
    }
    propellant_used("YAGPC_VEHDYN_OMS_USED_LB", 3, 2);
    propellant_used("YAGPC_VEHDYN_RCS_USED_LB", 0, 3);
    memset(oms, 0, sizeof oms);
    memset(on, 0, sizeof on);
    memset(onSec, 0, sizeof onSec);
    memset(sensedDv, 0, sizeof sensedDv);
    mass_properties();
    phys_init_circular(&st, 6378137.0, 400e3, 51.6 * VD_PI / 180.0, 0.0, 0.0, t);
    /* YAGPC_VEHDYN_ORBIT: the starting orbit, instead of 400 km circular at
     * 51.6 deg from the ascending node.  Four numbers, a circular orbit:
     * altitude (km), inclination, node and argument of latitude (deg); six,
     * any orbit: apogee and perigee altitudes (km), inclination, node,
     * argument of perigee and true anomaly (deg).  Altitudes above the
     * equatorial radius; the node in M50. */
    {
        const char *e = yagpc_getenv("YAGPC_VEHDYN_ORBIT");
        double x[6];
        int n = (e != NULL) ? sscanf(e, "%lf,%lf,%lf,%lf,%lf,%lf",
                                     &x[0], &x[1], &x[2], &x[3], &x[4], &x[5]) : 0;
        const double D = VD_PI / 180.0;
        if (n == 4)
            phys_init_circular(&st, 6378137.0, x[0] * 1e3, x[1] * D, x[2] * D, x[3] * D, t);
        else if (n == 6)
            phys_init_elements(&st, 6378137.0, x[0] * 1e3, x[1] * 1e3, x[2] * D,
                               x[3] * D, x[4] * D, x[5] * D, t);
        else if (e != NULL)
            fprintf(stderr, "vehdyn: YAGPC_VEHDYN_ORBIT wants 4 or 6 numbers, got \"%s\"\n", e);
    }
    /* YAGPC_VEHDYN_ATT=roll,pitch,yaw (degrees): the starting attitude, as a
     * yaw-pitch-roll sequence from M50; and YAGPC_VEHDYN_RATE=p,q,r (deg/s)
     * the starting body rates.  For tests: see that the IMU and the flight
     * software follow a vehicle that is not at the identity, or is turning. */
    {
        const char *e = yagpc_getenv("YAGPC_VEHDYN_ATT");
        double r = 0, p = 0, y = 0;
        if (e != NULL && sscanf(e, "%lf,%lf,%lf", &r, &p, &y) >= 1) {
            double cr = cos(r * VD_PI / 360), sr = sin(r * VD_PI / 360),
                   cp = cos(p * VD_PI / 360), sp = sin(p * VD_PI / 360),
                   cy = cos(y * VD_PI / 360), sy = sin(y * VD_PI / 360);
            /* q = qz(yaw) * qy(pitch) * qx(roll) */
            st.q[0] = cy * cp * cr + sy * sp * sr;
            st.q[1] = cy * cp * sr - sy * sp * cr;
            st.q[2] = cy * sp * cr + sy * cp * sr;
            st.q[3] = sy * cp * cr - cy * sp * sr;
        }
        const char *w = yagpc_getenv("YAGPC_VEHDYN_RATE");
        double a = 0, b = 0, c = 0;
        if (w != NULL && sscanf(w, "%lf,%lf,%lf", &a, &b, &c) >= 1) {
            st.w[0] = a * VD_PI / 180; st.w[1] = b * VD_PI / 180; st.w[2] = c * VD_PI / 180;
        }
        startRel.keepAtt = (e != NULL);
    }
    {
        const char *e = yagpc_getenv("YAGPC_VEHDYN_START_REL");
        double x[8];
        startRel.pending = false;
        if (e != NULL && *e != '\0') {
            int n = sscanf(e, "%lf,%lf,%lf,%lf,%lf,%lf,%lf,%lf",
                           &x[0], &x[1], &x[2], &x[3], &x[4], &x[5], &x[6], &x[7]);
            if (n == 7 || n == 8) {
                startRel.pending = true;
                startRel.norad = (int)x[0];
                memcpy(startRel.rel, &x[1], sizeof startRel.rel);
                startRel.unix = (n == 8) ? x[7] : -1.0;
            } else
                fprintf(stderr, "vehdyn: YAGPC_VEHDYN_START_REL wants NORAD, 6 numbers and "
                                "optionally a Unix time, got \"%s\"\n", e);
        }
    }
    asc = ASC_NONE;
    phys_set_drag(2.2, 40.0, 220.0, 360.0);
    {
        const char *pad = yagpc_getenv("YAGPC_VEHDYN_PAD");
        if (pad != NULL && *pad != '\0' && strcmp(pad, "0") != 0) pad_init(t);
    }
    haveTime = true;
    fireChanges = 0;
    histCount = 0;
    hist_push();
}

/* Advance in steps no longer than STEP_S, re-deriving the loads and the mass
 * properties at each, so propellant use changes the vehicle as it goes. */
#define STEP_S 0.005

/* =====================================================================
 * OTHER VEHICLES: the ISS, and whatever else the Shuttle met (portview
 * draws them; TGT1, mdmdev.c).  Each is a point mass moved by the same
 * gravity as the Orbiter and by its own drag (a ballistic coefficient,
 * kg/m^2, in an atmosphere turning with the Earth) -- not SGP4 playback, so
 * the one physics governs both and their relative motion is the real one.
 * Integrated in 10 s RK4 steps; caught up to the Orbiter's clock at each
 * vehdyn_advance.  None flies unless YAGPC_VEHDYN_TARGETS names a file:
 *
 *   # NORAD  UNIX_EPOCH  X Y Z  VX VY VZ   (J2000, m, m/s; tools/tle_target.py)
 *   target 25544 1305721177.6 -1234567.8 ... lvlh bc 130
 *   # or placed off the Orbiter when the clock is first known: LVLH metres,
 *   # +x ahead along the velocity, +y left of track (the orbit normal),
 *   # +z down; an offset along x only is co-orbiting, others drift
 *   near 25544 -300 0 0 lvlh
 *
 * then "lvlh" (body +X along the velocity, +Z nadir: the ISS's +XVV
 * attitude) or "inertial W X Y Z" (body -> M50, held), and optionally
 * "bc KG_PER_M2" (default 130, the ISS's; 0 for no drag) and "port X Y Z
 * [AX AY AZ UX UY UZ]", a docking port the Orbiter's ODS can capture (see
 * THE DOCKING below): its face's centre in the vehicle's body (m), the axis
 * out of it (default +X) and where the Orbiter's +X points when mated
 * (default -Z).  PMA-2 on Node 2, May 2011: "port 15.655 0 5.562", the face of
 * the PMA-2 in portview's ISS model, which is what MON1 shows the crew.  A target's state
 * is kept as an epoch in Unix time and an M50 state then, so a snapshot
 * (vehdyn_targets_save) restores it at any later clock by propagating, the
 * halt gap included. */
#define TGT_MAX 8
#define TGT_STEP_S 10.0
#define TGT_EPOCH_SPAN_S (30.0 * 86400.0)   /* a "target" state at most this far from the run's date */
static struct Tgt {
    int norad;
    bool rel;                 /* "near": not placed yet */
    double off[3];            /* its LVLH offset, until placed */
    bool lvlh;
    double q[4];              /* inertial attitude, body -> M50 */
    double bc;                /* kg/m^2; 0 none */
    double epoch;             /* Unix s of r, v; < 0 until known */
    double r[3], v[3];        /* M50 at epoch */
    double t;                 /* the vehicle clock r, v are at, once placed */
    bool placed;
    /* its docking port ("port", below): the face's centre, the axis out of
     * it and the direction the Orbiter's +X points when mated, in its body
     * (m; units) */
    bool port;
    double portB[3], portAx[3], portUp[3];
} tgt[TGT_MAX];
static int tgtN = -1;         /* -1: the file not read yet */
/* The first target's own state (M50, ft) at ITS clock, beside "vehdyn-state": the exact relative state needs no re-propagation of the
 * target (which an outside tool gets wrong -- phys_gravity is the full harmonic field of date, not J2 about the frame's z). */
static void tgt_state_log(void) {
    if (tgtN > 0 && tgt[0].placed)
        fprintf(stderr, "vehdyn-tgt: t=%.3f r_ft=%.1f %.1f %.1f v_fts=%.3f %.3f %.3f\n", tgt[0].t,
                tgt[0].r[0] / 0.3048, tgt[0].r[1] / 0.3048, tgt[0].r[2] / 0.3048,
                tgt[0].v[0] / 0.3048, tgt[0].v[1] / 0.3048, tgt[0].v[2] / 0.3048);
}

static const double J2000_TO_M50[3][3] = {        /* as startrk.c */
    {  0.9999256782,  0.0111820610,  0.0048579479 },
    { -0.0111820611,  0.9999374784, -0.0000271474 },
    { -0.0048579477, -0.0000271765,  0.9999881997 },
};

/* A number from the targets file, or false (and a message) if it is not one. */
static bool tgt_num(const char *path, int lineNo, const char *tok, double *x) {
    char *end;
    errno = 0;
    *x = strtod(tok, &end);
    if (end == tok || *end != '\0' || errno != 0 || !isfinite(*x)) {
        fprintf(stderr, "vehdyn: %s:%d: \"%s\" is not a number; line skipped\n", path, lineNo, tok);
        return false;
    }
    return true;
}

/* The targets file's vehicles into out[], at most max; how many, or -1 if
 * there is no file. */
static int targets_parse(struct Tgt *out, int max) {
    int cnt = 0;
    const char *path = yagpc_getenv("YAGPC_VEHDYN_TARGETS");
    if (path == NULL || *path == '\0') return -1;
    FILE *f = fopen(path, "r");
    if (f == NULL) { fprintf(stderr, "vehdyn: cannot read targets file %s\n", path); return -1; }
    char line[512];
    int lineNo = 0;
    while (fgets(line, sizeof line, f) != NULL && cnt < max) {
        lineNo++;
        char *tok[24];
        int nt = 0;
        for (char *p = strtok(line, " \t\r\n"); p != NULL && nt < 24; p = strtok(NULL, " \t\r\n")) {
            if (*p == '#') break;
            tok[nt++] = p;
        }
        if (nt == 0) continue;
        struct Tgt g;
        memset(&g, 0, sizeof g);
        g.lvlh = true; g.q[0] = 1.0; g.bc = 130.0; g.epoch = -1.0;
        int k;
        if (strcmp(tok[0], "target") == 0 && nt >= 9) {
            double id, rj[3], vj[3];
            bool ok = tgt_num(path, lineNo, tok[1], &id) && tgt_num(path, lineNo, tok[2], &g.epoch);
            for (int i = 0; ok && i < 3; i++)
                ok = tgt_num(path, lineNo, tok[3 + i], &rj[i]) && tgt_num(path, lineNo, tok[6 + i], &vj[i]);
            if (!ok) continue;
            g.norad = (int)id;
            double rn = sqrt(rj[0] * rj[0] + rj[1] * rj[1] + rj[2] * rj[2]);
            if (rn < 6.3e6 || rn > 1e8 || g.epoch <= 0.0) {
                fprintf(stderr, "vehdyn: %s:%d: vehicle %d at |r| %.0f m, epoch %.0f: not an orbit "
                                "(r is metres, J2000; epoch Unix seconds); line skipped\n",
                        path, lineNo, g.norad, rn, g.epoch);
                continue;
            }
            for (int i = 0; i < 3; i++) {
                g.r[i] = J2000_TO_M50[i][0] * rj[0] + J2000_TO_M50[i][1] * rj[1] + J2000_TO_M50[i][2] * rj[2];
                g.v[i] = J2000_TO_M50[i][0] * vj[0] + J2000_TO_M50[i][1] * vj[1] + J2000_TO_M50[i][2] * vj[2];
            }
            k = 9;
        } else if (strcmp(tok[0], "near") == 0 && nt >= 5) {
            double id;
            bool ok = tgt_num(path, lineNo, tok[1], &id);
            for (int i = 0; ok && i < 3; i++) ok = tgt_num(path, lineNo, tok[2 + i], &g.off[i]);
            if (!ok) continue;
            g.norad = (int)id;
            g.rel = true;
            k = 5;
        } else {
            fprintf(stderr, "vehdyn: %s:%d: not a target line\n", path, lineNo);
            continue;
        }
        while (k < nt) {
            if (strcmp(tok[k], "lvlh") == 0) { g.lvlh = true; k++; }
            else if (strcmp(tok[k], "inertial") == 0 && k + 4 < nt) {
                g.lvlh = false;
                double n = 0.0;
                for (int i = 0; i < 4; i++) {
                    if (!tgt_num(path, lineNo, tok[k + 1 + i], &g.q[i])) g.q[i] = (i == 0);
                    n += g.q[i] * g.q[i];
                }
                n = sqrt(n);
                for (int i = 0; i < 4; i++) g.q[i] = n > 0.0 ? g.q[i] / n : (i == 0);
                k += 5;
            } else if (strcmp(tok[k], "bc") == 0 && k + 1 < nt) {
                double bc;
                if (tgt_num(path, lineNo, tok[k + 1], &bc) && bc >= 0.0) g.bc = bc;
                k += 2;
            } else if (strcmp(tok[k], "port") == 0 && k + 3 < nt) {
                double x[9] = { 0, 0, 0, 1, 0, 0, 0, 0, -1 };
                int m = (k + 9 < nt && isfinite(strtod(tok[k + 4], NULL))
                         && strspn(tok[k + 4], "+-.0123456789eE") == strlen(tok[k + 4])) ? 9 : 3;
                bool ok = true;
                for (int i = 0; ok && i < m; i++) ok = tgt_num(path, lineNo, tok[k + 1 + i], &x[i]);
                k += 1 + m;
                if (!ok) continue;
                double na = sqrt(x[3] * x[3] + x[4] * x[4] + x[5] * x[5]);
                double nu = sqrt(x[6] * x[6] + x[7] * x[7] + x[8] * x[8]);
                if (na <= 0.0 || nu <= 0.0) {
                    fprintf(stderr, "vehdyn: %s:%d: a port's axis and up must not be zero; no port\n",
                            path, lineNo);
                    continue;
                }
                g.port = true;
                for (int i = 0; i < 3; i++) {
                    g.portB[i] = x[i]; g.portAx[i] = x[3 + i] / na; g.portUp[i] = x[6 + i] / nu;
                }
            }
            else { fprintf(stderr, "vehdyn: %s:%d: what is %s?\n", path, lineNo, tok[k]); k++; }
        }
        out[cnt++] = g;
    }
    fclose(f);
    return cnt;
}

static void targets_read(void) {
    tgtN = targets_parse(tgt, TGT_MAX);
    if (tgtN < 0) { tgtN = 0; return; }
    fprintf(stderr, "vehdyn: %d other vehicle%s from %s\n", tgtN, tgtN == 1 ? "" : "s",
            yagpc_getenv("YAGPC_VEHDYN_TARGETS"));
}

/* Gravity plus the target's own drag, at clock t. */
static void tgt_accel(const struct Tgt *g, double t, const double r[3], const double v[3], double a[3]) {
    phys_gravity(t, r, a);
    if (g->bc <= 0.0) return;
    double p[3], w = phys_earth_rate(), vr[3];
    phys_earth_pole(p);
    double wv[3] = { w * p[0], w * p[1], w * p[2] };
    vr[0] = v[0] - (wv[1] * r[2] - wv[2] * r[1]);
    vr[1] = v[1] - (wv[2] * r[0] - wv[0] * r[2]);
    vr[2] = v[2] - (wv[0] * r[1] - wv[1] * r[0]);
    double rn = sqrt(r[0] * r[0] + r[1] * r[1] + r[2] * r[2]);
    double sl = (r[0] * p[0] + r[1] * p[1] + r[2] * p[2]) / rn;    /* sin of the latitude */
    double h = rn - 6378137.0 * (1.0 - sl * sl / 298.257223563);    /* over the ellipsoid, nearly */
    double vn = sqrt(vr[0] * vr[0] + vr[1] * vr[1] + vr[2] * vr[2]);
    double k = 0.5 * phys_air_density(h) * vn / g->bc;
    for (int i = 0; i < 3; i++) a[i] -= k * vr[i];
}

/* Carry r, v from clock t0 to t1 (either way) in RK4 steps. */
static void tgt_propagate(const struct Tgt *g, double t0, double t1, double r[3], double v[3]) {
    double t = t0;
    while (fabs(t1 - t) > 1e-9) {
        double h = t1 - t;
        if (h > TGT_STEP_S) h = TGT_STEP_S;
        if (h < -TGT_STEP_S) h = -TGT_STEP_S;
        double k1r[3], k1v[3], k2r[3], k2v[3], k3r[3], k3v[3], k4r[3], k4v[3], rr[3], vv[3];
        memcpy(k1r, v, sizeof k1r);
        tgt_accel(g, t, r, v, k1v);
        for (int i = 0; i < 3; i++) { rr[i] = r[i] + 0.5 * h * k1r[i]; vv[i] = v[i] + 0.5 * h * k1v[i]; }
        memcpy(k2r, vv, sizeof k2r);
        tgt_accel(g, t + 0.5 * h, rr, vv, k2v);
        for (int i = 0; i < 3; i++) { rr[i] = r[i] + 0.5 * h * k2r[i]; vv[i] = v[i] + 0.5 * h * k2v[i]; }
        memcpy(k3r, vv, sizeof k3r);
        tgt_accel(g, t + 0.5 * h, rr, vv, k3v);
        for (int i = 0; i < 3; i++) { rr[i] = r[i] + h * k3r[i]; vv[i] = v[i] + h * k3v[i]; }
        memcpy(k4r, vv, sizeof k4r);
        tgt_accel(g, t + h, rr, vv, k4v);
        for (int i = 0; i < 3; i++) {
            r[i] += h / 6.0 * (k1r[i] + 2 * k2r[i] + 2 * k3r[i] + k4r[i]);
            v[i] += h / 6.0 * (k1v[i] + 2 * k2v[i] + 2 * k3v[i] + k4v[i]);
        }
        t += h;
    }
}

/* The Orbiter's LVLH axes: x ahead, y left (the orbit normal), z down. */
static void lvlh_axes(const double r[3], const double v[3], double x[3], double y[3], double z[3]) {
    double rn = sqrt(r[0] * r[0] + r[1] * r[1] + r[2] * r[2]);
    for (int i = 0; i < 3; i++) z[i] = -r[i] / rn;
    double h[3] = { r[1] * v[2] - r[2] * v[1], r[2] * v[0] - r[0] * v[2], r[0] * v[1] - r[1] * v[0] };
    double hn = sqrt(h[0] * h[0] + h[1] * h[1] + h[2] * h[2]);
    for (int i = 0; i < 3; i++) y[i] = h[i] / hn;
    x[0] = y[1] * -z[2] - y[2] * -z[1];             /* normal x radial: ahead */
    x[1] = y[2] * -z[0] - y[0] * -z[2];
    x[2] = y[0] * -z[1] - y[1] * -z[0];
}

/* Body -> M50 quaternion (w x y z) from the matrix whose columns are the
 * body axes in M50. */
static void mat_quat(const double R[3][3], double q[4]) {
    double tr = R[0][0] + R[1][1] + R[2][2];
    if (tr > 0.0) {
        double s4 = sqrt(tr + 1.0) * 2.0;
        q[0] = 0.25 * s4; q[1] = (R[2][1] - R[1][2]) / s4;
        q[2] = (R[0][2] - R[2][0]) / s4; q[3] = (R[1][0] - R[0][1]) / s4;
    } else if (R[0][0] > R[1][1] && R[0][0] > R[2][2]) {
        double s4 = sqrt(1.0 + R[0][0] - R[1][1] - R[2][2]) * 2.0;
        q[0] = (R[2][1] - R[1][2]) / s4; q[1] = 0.25 * s4;
        q[2] = (R[0][1] + R[1][0]) / s4; q[3] = (R[0][2] + R[2][0]) / s4;
    } else if (R[1][1] > R[2][2]) {
        double s4 = sqrt(1.0 + R[1][1] - R[0][0] - R[2][2]) * 2.0;
        q[0] = (R[0][2] - R[2][0]) / s4; q[1] = (R[0][1] + R[1][0]) / s4;
        q[2] = 0.25 * s4; q[3] = (R[1][2] + R[2][1]) / s4;
    } else {
        double s4 = sqrt(1.0 + R[2][2] - R[0][0] - R[1][1]) * 2.0;
        q[0] = (R[1][0] - R[0][1]) / s4; q[1] = (R[0][2] + R[2][0]) / s4;
        q[2] = (R[1][2] + R[2][1]) / s4; q[3] = 0.25 * s4;
    }
}

/* Bring a vehicle to the Orbiter's clock: from its epoch the first time
 * (placing it), forward after that. */
static void tgt_catch_up(struct Tgt *g, double unix) {
    if (!g->placed) {
        tgt_propagate(g, st.t + (g->epoch - unix), st.t, g->r, g->v);
        g->t = st.t;
        g->placed = true;
        fprintf(stderr, "vehdyn: vehicle %d placed (%.0f s from its epoch)\n", g->norad, unix - g->epoch);
        return;
    }
    if (st.t > g->t) {
        tgt_propagate(g, g->t, st.t, g->r, g->v);
        g->t = st.t;
    }
}

/* ORBIT TARGETING'S LVLH FRAME of a vehicle at r, v, as GWJ_ORB_TGT_REL_COMP
 * builds it (GWJORB.hal steps 10-30): the rows of L are its axes in M50 --
 * X = unit(r x (v x r)) along the track, Y = (v x r)/|v x r| the negative
 * orbit normal, Z = -r/|r| down -- and the result is its angular rate,
 * |v x r| / |r|^2, about -Y. */
static double gwj_frame(const double r[3], const double v[3], double L[3][3]) {
    double rn = sqrt(r[0] * r[0] + r[1] * r[1] + r[2] * r[2]);
    double vr[3] = { v[1] * r[2] - v[2] * r[1], v[2] * r[0] - v[0] * r[2], v[0] * r[1] - v[1] * r[0] };
    double hn = sqrt(vr[0] * vr[0] + vr[1] * vr[1] + vr[2] * vr[2]);
    double a[3] = { r[1] * vr[2] - r[2] * vr[1], r[2] * vr[0] - r[0] * vr[2], r[0] * vr[1] - r[1] * vr[0] };
    double an = sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]);
    for (int i = 0; i < 3; i++) {
        L[0][i] = a[i] / an;
        L[1][i] = vr[i] / hn;
        L[2][i] = -r[i] / rn;
    }
    return hn / (rn * rn);
}

/* YAGPC_VEHDYN_START_REL (see vehdyn_reset): the Orbiter off its target.
 * The target-centred curvilinear state is turned into M50 exactly as
 * GWJ_ORB_TGT_REL_COMP does it with INER_TO_LVC off (GWJORB.hal steps
 * 90-120): the arc X is an angle THETA = X / |rt| about the target's orbit
 * normal at the radius |rt| - Z, Y is added as it is, and the rotating
 * frame's rates become inertial by adding OMEGA x r, OMEGA = (0, -w, 0). */
static void start_rel_place(double unix) {
    startRel.pending = false;
    struct Tgt *g = NULL;
    for (int k = 0; k < tgtN; k++)
        if (tgt[k].norad == startRel.norad && !tgt[k].rel) { g = &tgt[k]; break; }
    if (g == NULL) {
        fprintf(stderr, "vehdyn: YAGPC_VEHDYN_START_REL: no \"target\" line for vehicle %d; "
                        "the orbiter stays where it was\n", startRel.norad);
        return;
    }
    tgt_catch_up(g, unix);
    /* the target where it was at the state's time, if that is not now */
    double dt = (startRel.unix > 0.0) ? startRel.unix - unix : 0.0;
    double tr[3], tv[3];
    memcpy(tr, g->r, sizeof tr);
    memcpy(tv, g->v, sizeof tv);
    if (dt != 0.0) tgt_propagate(g, st.t, st.t + dt, tr, tv);
    double L[3][3], w = gwj_frame(tr, tv, L);
    double rt = sqrt(tr[0] * tr[0] + tr[1] * tr[1] + tr[2] * tr[2]);
    const double *x = startRel.rel;          /* X Y Z, XD YD ZD */
    double th = x[0] / rt, thd = x[3] / rt, zcon = rt - x[2];
    double rl[3], vl[3];
    rl[0] = sin(th) * zcon;
    vl[0] = cos(th) * zcon * thd - x[5] * sin(th);
    rl[2] = rt - cos(th) * zcon;
    vl[2] = cos(th) * x[5] + rl[0] * thd;
    rl[1] = x[1];
    vl[1] = x[4];
    vl[0] += -w * rl[2];                     /* + OMEGA x r, OMEGA = (0, -w, 0) */
    vl[2] += w * rl[0];
    for (int i = 0; i < 3; i++) {
        st.r[i] = tr[i] + L[0][i] * rl[0] + L[1][i] * rl[1] + L[2][i] * rl[2];
        st.v[i] = tv[i] + L[0][i] * vl[0] + L[1][i] * vl[1] + L[2][i] * vl[2];
    }
    if (dt != 0.0) {
        struct Tgt o;                        /* the Orbiter, coasting, no drag */
        memset(&o, 0, sizeof o);
        tgt_propagate(&o, st.t + dt, st.t, st.r, st.v);
    }
    if (!startRel.keepAtt) {
        /* +XVV -ZLV in the Orbiter's own LVLH, held at the orbital rate */
        double Lo[3][3], R[3][3], wo = gwj_frame(st.r, st.v, Lo);
        for (int i = 0; i < 3; i++) for (int j = 0; j < 3; j++) R[i][j] = Lo[j][i];
        mat_quat(R, st.q);
        st.w[0] = 0.0; st.w[1] = -wo; st.w[2] = 0.0;
    }
    histCount = 0;
    hist_push();
    double d[3] = { st.r[0] - g->r[0], st.r[1] - g->r[1], st.r[2] - g->r[2] };
    const double FT = 0.3048;
    double gmt = vehdyn_gmt(st.t) + dt, sod = fmod(gmt, 86400.0);
    fprintf(stderr, "vehdyn: the orbiter placed off vehicle %d: at GMT %03d/%02d:%02d:%06.3f "
                    "X %.1f Y %.1f Z %.1f ft, XD %.3f YD %.3f ZD %.3f ft/s (curvilinear LVLH); "
                    "coasted %.3f s to the present, range %.1f ft\n",
            g->norad, (int)(gmt / 86400.0), (int)(sod / 3600.0), (int)fmod(sod / 60.0, 60.0),
            fmod(sod, 60.0), x[0] / FT, x[1] / FT, x[2] / FT, x[3] / FT, x[4] / FT, x[5] / FT,
            -dt, sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]) / FT);
}

static void targets_advance(void) {
    if (tgtN < 0) targets_read();
    double unix = vehdyn_unix(st.t);
    if (tgtN == 0 && startRel.pending) {
        startRel.pending = false;
        fprintf(stderr, "vehdyn: YAGPC_VEHDYN_START_REL is set but YAGPC_VEHDYN_TARGETS names no "
                        "vehicles; the orbiter stays where it was\n");
    }
    if (tgtN == 0 || unix < 0.0) return;            /* nothing, or no calendar yet */
    /* A "target" epoch far from the run's own date would have to be coasted
     * through millions of steps (from 1970, if it were 0): not this one. */
    for (int k = 0; k < tgtN; k++) {
        struct Tgt *g = &tgt[k];
        if (g->rel || g->placed || g->epoch < 0.0 || fabs(g->epoch - unix) <= TGT_EPOCH_SPAN_S) continue;
        fprintf(stderr, "vehdyn: vehicle %d's state is %.1f days from the run's date; "
                        "it is dropped (make its state nearer the date: tools/tle_target.py)\n",
                g->norad, (g->epoch - unix) / 86400.0);
        memmove(&tgt[k], &tgt[k + 1], (size_t)(tgtN - k - 1) * sizeof tgt[0]);
        tgtN--;
        k--;
    }
    if (tgtN == 0) return;
    /* the Orbiter first, so that a "near" vehicle is placed off where it is */
    if (startRel.pending) start_rel_place(unix);
    for (int k = 0; k < tgtN; k++) {
        struct Tgt *g = &tgt[k];
        if (g->rel) {
            /* Off the Orbiter: along the track by turning its state about
             * the orbit normal (co-orbiting), the rest added as they are. */
            double x[3], y[3], z[3];
            lvlh_axes(st.r, st.v, x, y, z);
            double ru = -(st.r[0] * z[0] + st.r[1] * z[1] + st.r[2] * z[2]);     /* |r| */
            double vu = -(st.v[0] * z[0] + st.v[1] * z[1] + st.v[2] * z[2]);     /* radial */
            double va = st.v[0] * x[0] + st.v[1] * x[1] + st.v[2] * x[2];        /* along */
            double th = g->off[0] / ru, c = cos(th), s = sin(th);
            for (int i = 0; i < 3; i++) {
                double u = c * -z[i] + s * x[i], a = c * x[i] - s * -z[i];       /* turned by th */
                g->r[i] = ru * u + g->off[1] * y[i] + g->off[2] * z[i];
                g->v[i] = vu * u + va * a;
            }
            g->epoch = unix;
            g->rel = false;
        }
        /* From its epoch to now, on the Orbiter's clock; then onward. */
        tgt_catch_up(g, unix);
    }
}

int vehdyn_target_count(void) {
    if (tgtN < 0) targets_read();
    return tgtN;
}

bool vehdyn_target(int k, int *norad, double r[3], double v[3], double q[4]) {
    if (k < 0 || k >= tgtN || !tgt[k].placed) return false;
    const struct Tgt *g = &tgt[k];
    *norad = g->norad;
    memcpy(r, g->r, sizeof g->r);
    memcpy(v, g->v, sizeof g->v);
    if (!g->lvlh) { memcpy(q, g->q, sizeof g->q); return true; }
    /* +XVV, Z nadir: body x, y, z are LVLH's x, -y (to the right), z. */
    double x[3], y[3], z[3], R[3][3];
    lvlh_axes(r, v, x, y, z);
    for (int i = 0; i < 3; i++) { R[i][0] = x[i]; R[i][1] = -y[i]; R[i][2] = z[i]; }
    mat_quat(R, q);
    return true;
}

/* A snapshot: each vehicle's id, attitude, drag, and its state with the
 * Unix time it is at -- restored as an epoch, so whatever clock the
 * restored run starts at, it is propagated there.  ALL OR NONE: the
 * vehicles are saved only when every one is placed, so that their order --
 * the index startrk's lock and kuradar's target 0 keep -- survives the
 * capture; before then (no calendar yet) none are, and the restored run
 * reads YAGPC_VEHDYN_TARGETS afresh. */
#define TGT_SAVED 14          /* doubles a vehicle: id, lvlh, q, bc, epoch, r, v */
#define TGT_SAVED2 24         /* ... and the port: flag, face, axis, up */
#define TGT_SAVE_MARK2 (-2.0) /* first word of the second format (an id is never negative) */
int vehdyn_targets_save(double *b, int max) {
    int n = 0;
#define PUT(x) do { if (n < max) b[n] = (double)(x); n++; } while (0)
    double unix = vehdyn_unix(st.t);
    if (unix < 0.0) return 0;
    if (tgtN <= 0) return 0;
    for (int k = 0; k < tgtN; k++)
        if (!tgt[k].placed) return 0;
    PUT(TGT_SAVE_MARK2);
    for (int k = 0; k < tgtN; k++) {
        const struct Tgt *g = &tgt[k];
        PUT(g->norad); PUT(g->lvlh ? 1 : 0);
        for (int i = 0; i < 4; i++) PUT(g->q[i]);
        PUT(g->bc); PUT(unix + (g->t - st.t));
        for (int i = 0; i < 3; i++) PUT(g->r[i]);
        for (int i = 0; i < 3; i++) PUT(g->v[i]);
        PUT(g->port ? 1 : 0);
        for (int i = 0; i < 3; i++) PUT(g->portB[i]);
        for (int i = 0; i < 3; i++) PUT(g->portAx[i]);
        for (int i = 0; i < 3; i++) PUT(g->portUp[i]);
    }
#undef PUT
    return n;
}

void vehdyn_targets_load(const double *b, int n) {
    if (n < TGT_SAVED) return;                /* none captured: the file's, if any */
    int i0 = 0, each = TGT_SAVED;             /* the first format: no ports */
    if (b[0] == TGT_SAVE_MARK2) { i0 = 1; each = TGT_SAVED2; }
    if (n - i0 < each) return;
    tgtN = 0;
    for (int i = i0; i + each <= n && tgtN < TGT_MAX; i += each) {
        struct Tgt *g = &tgt[tgtN++];
        memset(g, 0, sizeof *g);
        g->norad = (int)b[i]; g->lvlh = b[i + 1] != 0.0;
        for (int k = 0; k < 4; k++) g->q[k] = b[i + 2 + k];
        g->bc = b[i + 6]; g->epoch = b[i + 7];
        for (int k = 0; k < 3; k++) { g->r[k] = b[i + 8 + k]; g->v[k] = b[i + 11 + k]; }
        if (each == TGT_SAVED2) {
            g->port = b[i + 14] != 0.0;
            for (int k = 0; k < 3; k++) {
                g->portB[k] = b[i + 15 + k]; g->portAx[k] = b[i + 18 + k]; g->portUp[k] = b[i + 21 + k];
            }
        }
    }
    /* The state is the capture's, but the port is a fact about the vehicle,
     * so the targets file's wins, matched by id: a capture from before ports
     * existed gets one, and one taken before the port was corrected (PMA-2
     * moved onto the ISS model's own, 2026-10-09) gets the correction.  The
     * saved port serves only when the file gives none. */
    struct Tgt file[TGT_MAX];
    int nf = targets_parse(file, TGT_MAX);
    for (int k = 0; k < tgtN; k++) {
        for (int j = 0; j < nf; j++)
            if (file[j].norad == tgt[k].norad && file[j].port) {
                bool same = tgt[k].port
                    && !memcmp(tgt[k].portB, file[j].portB, sizeof file[j].portB)
                    && !memcmp(tgt[k].portAx, file[j].portAx, sizeof file[j].portAx)
                    && !memcmp(tgt[k].portUp, file[j].portUp, sizeof file[j].portUp);
                if (!same)
                    fprintf(stderr, "vehdyn: vehicle %d's docking port from the targets file%s\n",
                            tgt[k].norad, tgt[k].port ? ", not the capture's" : "");
                tgt[k].port = true;
                memcpy(tgt[k].portB, file[j].portB, sizeof file[j].portB);
                memcpy(tgt[k].portAx, file[j].portAx, sizeof file[j].portAx);
                memcpy(tgt[k].portUp, file[j].portUp, sizeof file[j].portUp);
                break;
            }
    }
}

/* =====================================================================
 * THE DOCKING: the Orbiter's ODS ring meeting a vehicle's "port".
 *
 * The ring (the APDS's) is on the ODS axis at Xo 649, Yo 0; its face is at
 * Zo 475.75 ready to dock and Zo 460.00 retracted and hard-mated, and it
 * looks out of the bay along body -Z (Shuttle Systems Handbook / SCOM;
 * ~/workspace/pass-run/rndz/docking-geometry-findings.md section 1).
 * CONTACT is the ring's face reaching the port's face plane within reach of
 * the port (CATCH_M of its axis).  At contact the conditions are judged
 * against the documented envelope (section 3 of the findings):
 *
 *   closing rate   <= 0.20 ft/s: the ODS hardware requirement (MR-112 p10;
 *                  qualified at 0.4).  The specification's 0.13 is what the
 *                  crew must fly, and is reported, not enforced: STS-112
 *                  closed at 0.19 and captured.
 *   lateral        <= 4.2 in: "Current docking mechanism requirements
 *                  specify a maximum 4.2 inches of lateral misalignment"
 *                  (GPO p138).
 *   angular        <= ANG_LIM_DEG per axis.  NOT DOCUMENTED: no document in
 *                  the mirror gives the mechanism's angular limit; the
 *                  crew's own criterion is 1.0 deg at 30 ft (CC 9-8), which
 *                  is a piloting rule, not the hardware's reach.  4 deg is
 *                  this model's choice.
 *
 * INSIDE IT, CAPTURE -- if the APDS is ready: powered, its capture latches
 * cocked, its hooks open and its ring at the initial position (THE APDS,
 * below).  From then on the Orbiter moves with the vehicle -- placed off it
 * each step, its rates the vehicle's -- and its pose is the APDS's: the
 * misalignment it captured with damps out once the dampers come on, and the
 * ring's own travel, which the crew commands from panel A7L, draws it in to
 * the hard-mated pose -- the ring at Zo 460 on the port's face, the axes
 * aligned and the Orbiter's +X along the port's "up".  The stack's motion is the
 * vehicle's own -- its mass is not known here, so the Orbiter's momentum at
 * capture (0.1 ft/s against some 400 t) is not shared with it, and jets
 * fired while docked move nothing (the checklist has the DAP in free drift).
 * Post-contact thrusting is not modelled either.
 *
 * OUTSIDE IT, NO CAPTURE: the ring's closing along the axis stops there --
 * the contact absorbs it, nothing passes through -- and the Orbiter is free
 * to back away (the FAILED CAPTURE block of CC 9-8).  Bounce is not
 * modelled.  Every contact, capture and mate is logged. */
#define ODS_XO          649.0
#define ODS_ZO_READY    475.75
#define ODS_ZO_MATED    460.0
#define CATCH_M         0.50      /* the face's reach about the axis: the ring's own radius, about */
#define DOCK_NEAR_M     5.0       /* nearer than this, contact is looked for */
#define CLOSE_MAX_FPS   0.20
#define CLOSE_SPEC_FPS  0.13
#define LAT_MAX_IN      4.2
#define ANG_LIM_DEG     4.0
enum { DOCK_FREE, DOCK_CAPTURED };
static struct {
    int state;
    int k;                        /* the vehicle */
    double t0;                    /* the clock at capture */
    double pCap[3], qCap[4];      /* the Orbiter's CG and attitude in the vehicle's body, captured */
    double qHm[4];                /* the aligned attitude in the vehicle's body (the hard mate's) */
    bool touching;                /* in an uncaptured contact: logged once */
    bool mated;                   /* hard mate reached: logged once */
    double pPrev[3], qPrev[4];    /* the pose in the vehicle's body at tPrev, for its rate */
    double tPrev;                 /* < 0: none yet */
    int contacts;                 /* contacts made, captured or not, since the reset or restore */
    bool away;                    /* let go of the vehicle: no contact is looked for until 2 x DOCK_NEAR_M out */
} dock;

/* A vehicle's body axes (columns, in M50) and its rate (rad/s, M50) at r, v. */
static void tgt_frame(const struct Tgt *g, const double r[3], const double v[3],
                      double R[3][3], double w[3]) {
    if (g->lvlh) {
        double x[3], y[3], z[3];
        lvlh_axes(r, v, x, y, z);
        for (int i = 0; i < 3; i++) { R[i][0] = x[i]; R[i][1] = -y[i]; R[i][2] = z[i]; }
        double rr = r[0] * r[0] + r[1] * r[1] + r[2] * r[2];
        double h[3] = { r[1] * v[2] - r[2] * v[1], r[2] * v[0] - r[0] * v[2], r[0] * v[1] - r[1] * v[0] };
        for (int i = 0; i < 3; i++) w[i] = h[i] / rr;
    } else {
        qmat_body(g->q, R);
        w[0] = w[1] = w[2] = 0.0;
    }
}

static void mv(const double R[3][3], const double a[3], double o[3]) {
    for (int i = 0; i < 3; i++) o[i] = R[i][0] * a[0] + R[i][1] * a[1] + R[i][2] * a[2];
}

static void mtv(const double R[3][3], const double a[3], double o[3]) {
    for (int i = 0; i < 3; i++) o[i] = R[0][i] * a[0] + R[1][i] * a[1] + R[2][i] * a[2];
}

static void cross3(const double a[3], const double b[3], double o[3]) {
    o[0] = a[1] * b[2] - a[2] * b[1];
    o[1] = a[2] * b[0] - a[0] * b[2];
    o[2] = a[0] * b[1] - a[1] * b[0];
}

/* The vehicle k's state now (the Orbiter's clock), without moving it. */
static void tgt_now(const struct Tgt *g, double r[3], double v[3]) {
    memcpy(r, g->r, sizeof g->r);
    memcpy(v, g->v, sizeof g->v);
    if (st.t != g->t) tgt_propagate(g, g->t, st.t, r, v);
}

/* The ring's face at Zo zo, from the CG, in body metres. */
static void ring_body(double zo, double b[3]) {
    to_body(ODS_XO, 0.0, zo, b);
    for (int i = 0; i < 3; i++) b[i] -= cgB[i];
}

/* Misalignment (deg) of the Orbiter against the port: pitch and yaw of the
 * port's axis in the Orbiter's body from body +Z, roll of the port's "up"
 * from body +X -- the centerline camera's reading (rndz_instruments.py). */
static void dock_angles(const double Ro[3][3], const double a[3], const double u[3], double ang[3]) {
    double ab[3], ub[3];
    mtv(Ro, a, ab);
    mtv(Ro, u, ub);
    ang[0] = atan2(ab[0], ab[2]) * 57.29578;
    ang[1] = atan2(ab[1], ab[2]) * 57.29578;
    ang[2] = atan2(-ub[1], ub[0]) * 57.29578;
}

static void quat_nlerp(const double a[4], const double b[4], double f, double o[4]) {
    double d = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3], sg = d < 0.0 ? -1.0 : 1.0, n = 0.0;
    for (int i = 0; i < 4; i++) { o[i] = (1.0 - f) * a[i] + f * sg * b[i]; n += o[i] * o[i]; }
    n = sqrt(n);
    for (int i = 0; i < 4; i++) o[i] /= n;
}

/* ---------------------------------------------------------------------
 * THE APDS: the docking mechanism, and its control panel A7L.
 *
 * The Russian-built Androgynous Peripheral Docking System, run from panel
 * A7L at the aft flight deck (SCOM p678-684; APAS Reference Guide USA008876
 * p14-23; the STS-134 docking cue cards, RNDZ p306-310, CC 9-8/9-11/9-12;
 * ~/workspace/pass-run/rndz/apds-cctv-aft-findings.md).  It is not on a GPC
 * bus: A7L's switches and pushbuttons reach the mechanism's own control unit,
 * so here they arrive straight from the panel (vehdyn_apds_panel) and its 18
 * status lights go straight back (vehdyn_apds_lights).
 *
 * WHAT IS MODELLED.  POWER ON / POWER OFF.  APDS CIRC PROT OFF, which
 * enables one protected command (RING OUT, OPEN HOOKS, OPEN LATCHES) and is
 * used up by it.  The ring's travel on its drive: RING IN / RING OUT at the
 * rate the card times (initial position to READY TO HOOK in 3:15), stopped by
 * POWER ON or POWER OFF, at its limits, and 20 s after the hooks start.  At
 * contact INITIAL CONTACT lights, and a second later -- the capture latches
 * closing -- CAPTURE, if the APDS was ready: powered, latches cocked, hooks
 * open, ring at the initial position.  Dampers on 5 s after capture until
 * POWER ON (or POWER OFF, or their 5-minute limit); while they are on the
 * captured misalignment damps out (time constant 15 s, "motion damped by
 * about 60 s"), and RING ALIGNED lights again when it has.  READY TO HOOK at
 * the end of the RING IN travel; the hooks then close by themselves (or on
 * CLOSE HOOKS): INTERF SEALED at 1:30, HOOKS 1/2 CLOSED at 2:20 -- the hard
 * mate, the ring drawn in to Zo 460.  OPEN LATCHES (5 s), FIXER OFF, LAMP
 * TEST.  A pushbutton acts when it has been held a second ("two fingers for
 * two seconds", SCOM p684).
 *
 * UNDOCKING (OPEN HOOKS, or the UNDOCKING pushbutton -- both protected by
 * APDS CIRC PROT OFF, which either uses up): the hooks open on their own
 * drive in 2:07 (the STS-134 Mission Report's total drive time, FD15);
 * HOOKS 1/2 CLOSED go out when they have moved 8 % and INTERF SEALED and
 * READY TO HOOK at once, HOOKS 1/2 OPEN and UNDOCK COMPLETE light at the end,
 * and there the stack lets go: the Orbiter keeps the pose and the rates it
 * had (relative velocity zero unless YAGPC_VEHDYN_UNDOCK_FPS gives a push
 * along the port's axis -- the flight's push is the crew's +Z pulses) and flies
 * free.  The ring stays where it was; the APDS cannot capture again (latches
 * open, ring not initial), and contact is not looked for until the Orbiter is
 * 10 m from the port.  The ISS stays LVLH: its control moment gyros take it
 * back after the Orbiter lets go of it.
 *
 * NOT MODELLED: the pyros and their commands (logged), the heater
 * and DCU switches beyond their positions, the ring's load-relief travel
 * after the hooks close (the stack is rigid then; the ring's own position
 * still drives its lights), and the forces the ring transmits.
 *
 * A VEHICLE THAT HAS NEVER HEARD FROM A7L is in the docking-prep state the
 * crew left it in before the approach (RNDZ p255: CONTROL PANEL POWER and
 * APDS POWER on, POWER ON pressed, the ring at its initial position): the
 * captures this model meets were all made before it existed. */
#define APDS_ZO_FORWARD   480.0
#define APDS_ZO_INITIAL   ODS_ZO_READY
#define APDS_ZO_HOOK      461.0       /* READY TO HOOK: the faces about an inch apart (PETAL POS BASE ~7 %) */
#define APDS_ZO_FINAL     ODS_ZO_MATED
#define APDS_RING_IPS     ((APDS_ZO_INITIAL - APDS_ZO_HOOK) / 195.0)    /* RING IN to READY TO HOOK in 3:15 */
#define APDS_PB_HOLD_S    1.0
#define APDS_HOOK_S       140.0
#define APDS_SEAL_S       90.0
#define APDS_UNHOOK_S     127.0       /* the hooks' drive open: "approximately 2 min and 7 sec" (STS-134 MR, FD15) */
#define APDS_UNHOOK_REL_S 10.0        /* HOOKS CLOSED out at < 92 % travel: 8 % of the drive */
#define APDS_DAMP_DELAY_S 5.0
#define APDS_DAMP_MAX_S   300.0
#define APDS_ALIGN_TAU_S  15.0
/* A7L's switches (vehdyn_apds_panel's first word) */
#define APDS_SW_CPP       0xE000u     /* CONTROL PANEL POWER A B C */
#define APDS_SW_DS_A      0x0200u     /* APDS POWER A DS, B DS, C DS */
#define APDS_SW_DS_B      0x0100u
#define APDS_SW_DS_C      0x0080u
#define APDS_SW_DS        0x0380u
#define APDS_SW_PYRO_A    0x0040u
#define APDS_SW_PYRO_B    0x0020u
#define APDS_SW_PYRO_C    0x0010u
/* its pushbuttons (the second word) */
#define APDS_PB_LAMP_TEST     0x8000u
#define APDS_PB_POWER_ON      0x4000u
#define APDS_PB_POWER_OFF     0x2000u
#define APDS_PB_RING_OUT      0x1000u
#define APDS_PB_RING_IN       0x0800u
#define APDS_PB_CIRC_PROT_OFF 0x0400u
#define APDS_PB_CLOSE_HOOKS   0x0200u
#define APDS_PB_CLOSE_LATCHES 0x0100u
#define APDS_PB_FIXER_OFF     0x0080u
#define APDS_PB_OPEN_HOOKS    0x0040u
#define APDS_PB_OPEN_LATCHES  0x0020u
#define APDS_PB_UNDOCKING     0x0010u
#define APDS_PB_PYRO_PROT_OFF 0x0008u
#define APDS_PB_PYRO_PROT_ON  0x0004u
#define APDS_PB_ACT_HOOKS     0x0002u
#define APDS_PB_PAS_HOOKS     0x0001u
static const char *const APDS_PB_NAME[16] = {
    "PAS HOOKS FIRING", "ACT HOOKS FIRING", "PYRO CIRC PROT ON", "PYRO CIRC PROT OFF", "UNDOCKING",
    "OPEN LATCHES", "OPEN HOOKS", "FIXER OFF", "CLOSE LATCHES", "CLOSE HOOKS", "APDS CIRC PROT OFF",
    "RING IN", "RING OUT", "POWER OFF", "POWER ON", "LAMP TEST" };
enum { HOOKS_OPEN, HOOKS_CLOSING, HOOKS_CLOSED, HOOKS_OPENING };
static struct {
    uint16_t sw;                  /* the switches as last heard (or the prep state) */
    uint16_t pbDown;              /* pushbuttons held now */
    double pbT[16];               /* when each was pressed; < 0 not held or already acted */
    bool on;                      /* POWER ON */
    bool circProtOff;             /* one protected command enabled */
    bool pyroProtOff;
    double ring;                  /* the ring face, Zo inches */
    int drive;                    /* -1 in, +1 out, 0 stopped */
    double driveStopT;            /* stop the drive then (< 0 none) */
    bool fixersOff;
    bool dampers;
    double dampT0;                /* when the dampers came on */
    double latchT;                /* OPEN LATCHES started (< 0 none) */
    bool latchesOpen;
    int hooks;
    double hookT0;
    double contactT;              /* INITIAL CONTACT lit since (< 0 not lit) */
    double captureT;              /* the CAPTURE light comes on then (< 0 none) */
    double alpha;                 /* how far the captured misalignment has damped out, 0..1 */
    bool undockComplete;          /* the hooks have opened under a docked Orbiter: UNDOCK COMPLETE */
} apds;

static void apds_prep(void) {
    memset(&apds, 0, sizeof apds);
    apds.sw = APDS_SW_CPP | APDS_SW_DS | 0x1C00u;      /* + HEATERS/DCU H1 H2 H3 */
    apds.on = true;
    apds.ring = APDS_ZO_INITIAL;
    apds.driveStopT = apds.latchT = apds.contactT = apds.captureT = -1.0;
    for (int i = 0; i < 16; i++) apds.pbT[i] = -1.0;
}

static bool apds_panel_powered(void) { return (apds.sw & APDS_SW_CPP) != 0; }
static void undock_release(void);

/* Is the APDS ready to capture at a contact now? */
static bool apds_ready(const char **why) {
    if (!apds.on || !(apds.sw & APDS_SW_DS)) { *why = "APDS not powered (POWER ON)"; return false; }
    if (apds.latchesOpen || apds.latchT >= 0.0) { *why = "capture latches open"; return false; }
    if (apds.hooks != HOOKS_OPEN) { *why = "hooks not open"; return false; }
    if (fabs(apds.ring - APDS_ZO_INITIAL) > 0.5) { *why = "ring not at its initial position"; return false; }
    *why = "";
    return true;
}

static void apds_command(int bit, double t) {
    uint16_t m = (uint16_t)(1u << bit);
    bool powered = apds_panel_powered() && (apds.sw & APDS_SW_DS);
    const char *note = "";
    switch (m) {
    case APDS_PB_POWER_ON:
        if (!powered) { note = " -- no power (CONTROL PANEL / APDS POWER switches)"; break; }
        apds.on = true; apds.drive = 0; apds.driveStopT = -1.0;
        if (apds.dampers) note = " -- dampers off";
        apds.dampers = false;
        break;
    case APDS_PB_POWER_OFF:
        apds.on = false; apds.drive = 0; apds.driveStopT = -1.0;
        apds.dampers = false; apds.fixersOff = false; apds.circProtOff = false;
        break;
    case APDS_PB_CIRC_PROT_OFF:
        if (apds.on) apds.circProtOff = true; else note = " -- APDS off";
        break;
    case APDS_PB_RING_IN:
        if (apds.on) { apds.drive = -1; apds.driveStopT = -1.0; } else note = " -- APDS off";
        break;
    case APDS_PB_RING_OUT:
        if (!apds.on) note = " -- APDS off";
        else if (!apds.circProtOff) note = " -- protected (APDS CIRC PROT OFF first)";
        else { apds.drive = +1; apds.driveStopT = -1.0; apds.circProtOff = false; }
        break;
    case APDS_PB_CLOSE_HOOKS:
        if (apds.on && apds.hooks == HOOKS_OPEN) { apds.hooks = HOOKS_CLOSING; apds.hookT0 = t; apds.undockComplete = false; }
        break;
    case APDS_PB_OPEN_HOOKS:
    case APDS_PB_UNDOCKING:
        if (!apds.on) note = " -- APDS off";
        else if (!apds.circProtOff) note = " -- protected (APDS CIRC PROT OFF first)";
        else {
            apds.circProtOff = false;
            if (apds.hooks == HOOKS_OPEN || apds.hooks == HOOKS_OPENING) note = " -- the hooks are already open(ing)";
            else {
                apds.hooks = HOOKS_OPENING; apds.hookT0 = t; apds.undockComplete = false;
                note = " -- the hooks opening (2:07)";
            }
        }
        break;
    case APDS_PB_OPEN_LATCHES:
        if (!apds.on) note = " -- APDS off";
        else if (!apds.circProtOff) note = " -- protected (APDS CIRC PROT OFF first)";
        else if (!apds.latchesOpen && apds.latchT < 0.0) { apds.latchT = t; apds.circProtOff = false; }
        break;
    case APDS_PB_CLOSE_LATCHES:
        if (apds.on) { apds.latchesOpen = false; apds.latchT = -1.0; }
        break;
    case APDS_PB_FIXER_OFF:
        if (apds.on) apds.fixersOff = true;
        break;
    case APDS_PB_PYRO_PROT_OFF: apds.pyroProtOff = true; break;
    case APDS_PB_PYRO_PROT_ON: apds.pyroProtOff = false; break;
    default: note = " -- not modelled"; break;
    }
    fprintf(stderr, "vehdyn: A7L %s at t=%.1f%s\n", APDS_PB_NAME[bit], t, note);
}

void vehdyn_apds_panel(uint16_t sw, uint16_t pb) {
    if (sw & 0x0001u) apds.sw = sw & ~0x0001u;          /* bit 0: the switches are real */
    double t = st.t;
    for (int b = 0; b < 16; b++) {
        uint16_t m = (uint16_t)(1u << b);
        if ((pb & m) && !(apds.pbDown & m)) apds.pbT[b] = t;
        if (!(pb & m)) apds.pbT[b] = -1.0;
    }
    apds.pbDown = pb;
}

/* The mechanism, a step of dt at the clock st.t (already advanced). */
static void apds_step(double dt) {
    double t = st.t;
    for (int b = 0; b < 16; b++) {
        if (b == 15) continue;                           /* LAMP TEST acts while held */
        if (apds.pbT[b] >= 0.0 && t - apds.pbT[b] >= APDS_PB_HOLD_S) {
            apds.pbT[b] = -1.0;                          /* once a press */
            apds_command(b, t);
        }
    }
    if (!(apds.sw & APDS_SW_DS) && apds.on) {           /* its power switched off under it */
        apds.on = false; apds.drive = 0; apds.dampers = false;
    }
    if (apds.driveStopT >= 0.0 && t >= apds.driveStopT) { apds.drive = 0; apds.driveStopT = -1.0; }
    if (apds.drive != 0) {
        apds.ring += apds.drive * APDS_RING_IPS * dt;
        if (apds.ring >= APDS_ZO_FORWARD) { apds.ring = APDS_ZO_FORWARD; apds.drive = 0; }
        if (apds.ring <= APDS_ZO_FINAL) { apds.ring = APDS_ZO_FINAL; apds.drive = 0; }
        /* READY TO HOOK: the hooks close by themselves, the drive stops 20 s on */
        if (apds.drive < 0 && apds.hooks == HOOKS_OPEN && dock.state == DOCK_CAPTURED &&
            apds.ring <= APDS_ZO_HOOK) {
            apds.ring = APDS_ZO_HOOK;
            apds.hooks = HOOKS_CLOSING;
            apds.hookT0 = t;
            apds.driveStopT = t + 20.0;
            fprintf(stderr, "vehdyn: APDS READY TO HOOK at t=%.1f: the hooks closing\n", t);
        }
    }
    if (apds.hooks == HOOKS_CLOSING) {
        double h = t - apds.hookT0;
        /* the hooks draw the interfaces together, sealed at 1:30 */
        double f = h / APDS_SEAL_S;
        if (f > 1.0) f = 1.0;
        if (apds.ring > APDS_ZO_FINAL && dock.state == DOCK_CAPTURED)
            apds.ring = APDS_ZO_HOOK - f * (APDS_ZO_HOOK - APDS_ZO_FINAL);
        if (h >= APDS_HOOK_S) {
            apds.hooks = HOOKS_CLOSED;
            if (dock.state == DOCK_CAPTURED && !dock.mated) {
                dock.mated = true;
                fprintf(stderr, "vehdyn: HARD MATE with vehicle %d: HOOKS 1, 2 CLOSED, the interface sealed "
                                "(Zo %.2f)\n", tgt[dock.k].norad, APDS_ZO_FINAL);
            }
        }
    }
    if (apds.hooks == HOOKS_OPENING && t - apds.hookT0 >= APDS_UNHOOK_S) {
        apds.hooks = HOOKS_OPEN;
        if (dock.state == DOCK_CAPTURED) {
            apds.undockComplete = true;
            undock_release();
        }
    }
    if (apds.latchT >= 0.0 && t - apds.latchT >= 5.0) { apds.latchesOpen = true; apds.latchT = -1.0; }
    if (apds.dampers && t - apds.dampT0 >= APDS_DAMP_MAX_S) apds.dampers = false;
    if (dock.state == DOCK_CAPTURED) {
        if (!apds.dampers && apds.captureT >= 0.0 && t >= apds.captureT + APDS_DAMP_DELAY_S &&
            apds.dampT0 < apds.captureT) {
            apds.dampers = true;
            apds.dampT0 = t;
            fprintf(stderr, "vehdyn: APDS dampers ON at t=%.1f\n", t);
        }
        if (apds.dampT0 >= apds.captureT && apds.captureT >= 0.0 && apds.alpha < 1.0)
            apds.alpha += (1.0 - apds.alpha) * (1.0 - exp(-dt / APDS_ALIGN_TAU_S));
    }
    if (apds.contactT >= 0.0 && t - apds.contactT > 2.0 && dock.state != DOCK_CAPTURED) apds.contactT = -1.0;
}

void vehdyn_apds_lights(uint16_t w[2]) {
    w[0] = w[1] = 0;
    if (!apds_panel_powered()) return;
    double t = st.t;
    bool test = (apds.pbDown & APDS_PB_LAMP_TEST) != 0;
    bool cap = dock.state == DOCK_CAPTURED && apds.captureT >= 0.0 && t >= apds.captureT;
    if (apds.on) {
        w[0] |= 0x8000u;                                                   /* POWER ON */
        if (apds.circProtOff) w[0] |= 0x4000u;                             /* APDS PROTECT CIRCUIT OFF */
        if (dock.state == DOCK_CAPTURED ? (apds.alpha > 0.98 && !apds.dampers)
                                        : apds.contactT < 0.0) w[0] |= 0x2000u;   /* RING ALIGNED */
        if (dock.state != DOCK_CAPTURED && fabs(apds.ring - APDS_ZO_INITIAL) < 0.05) w[0] |= 0x1000u;
        if (apds.fixersOff) w[0] |= 0x0800u;                               /* FIXERS OFF */
        if (apds.hooks == HOOKS_OPEN) w[0] |= 0x0600u;                     /* HOOKS 1, 2 OPEN */
        if (!apds.latchesOpen) w[0] |= 0x0100u;                            /* LATCHES CLOSED */
        if (apds.contactT >= 0.0 && !cap) w[0] |= 0x0040u;                 /* INITIAL CONTACT */
        if (cap) w[0] |= 0x0020u;                                          /* CAPTURE */
        if (apds.ring >= APDS_ZO_FORWARD - 0.05) w[0] |= 0x0010u;          /* RING FORWARD POSITION */
        if (dock.state == DOCK_CAPTURED && apds.hooks != HOOKS_OPEN && apds.hooks != HOOKS_OPENING)
            w[0] |= 0x0008u;                                               /* READY TO HOOK */
        if (apds.hooks != HOOKS_OPEN && apds.hooks != HOOKS_OPENING && t - apds.hookT0 >= APDS_SEAL_S)
            w[0] |= 0x0004u;                                               /* INTERF SEALED */
        if (apds.hooks == HOOKS_CLOSED ||
            (apds.hooks == HOOKS_OPENING && t - apds.hookT0 < APDS_UNHOOK_REL_S)) w[0] |= 0x0003u;  /* HOOKS 1, 2 CLOSED */
        if (apds.undockComplete) w[0] |= 0x0080u;                          /* UNDOCK COMPLETE */
        if (apds.latchesOpen) w[1] |= 0x8000u;                             /* LATCHES OPEN */
        if (apds.ring <= APDS_ZO_FINAL + 0.05 && apds.latchesOpen) w[1] |= 0x4000u;  /* RING FINAL POSITION */
    }
    if (test) { w[0] = 0xFFFFu; w[1] |= 0xC000u | 0x0080u; }
    if (apds.sw & APDS_SW_DS_A) w[1] |= 0x2000u;                           /* A DS, B DS, C DS */
    if (apds.sw & APDS_SW_DS_B) w[1] |= 0x1000u;
    if (apds.sw & APDS_SW_DS_C) w[1] |= 0x0800u;
    if (apds.sw & APDS_SW_PYRO_A) w[1] |= 0x0400u;                         /* A P, B P, C P */
    if (apds.sw & APDS_SW_PYRO_B) w[1] |= 0x0200u;
    if (apds.sw & APDS_SW_PYRO_C) w[1] |= 0x0100u;
    if (apds.pyroProtOff) w[1] |= 0x0080u;                                 /* PYRO PROTECT CIRCUIT OFF */
}

/* Captured: the Orbiter placed off the vehicle.  Its pose is the APDS's --
 * the aligned pose with the ring at its present travel, plus whatever of
 * the captured misalignment the dampers have not yet taken out. */
static void dock_hold(void) {
    const struct Tgt *g = &tgt[dock.k];
    double rt[3], vt[3], Rt[3][3], wt[3];
    tgt_now(g, rt, vt);
    tgt_frame(g, rt, vt, Rt, wt);
    double Rh[3][3], y[3], bAl[3], bCap[3], pAl[3], pAl0[3];
    cross3(g->portAx, g->portUp, y);
    for (int i = 0; i < 3; i++) { Rh[i][0] = g->portUp[i]; Rh[i][1] = y[i]; Rh[i][2] = g->portAx[i]; }
    double ringZo = dock.mated ? APDS_ZO_FINAL : apds.ring;
    ring_body(ringZo, bAl);
    ring_body(APDS_ZO_INITIAL, bCap);
    mv(Rh, bAl, pAl);
    mv(Rh, bCap, pAl0);
    double a = dock.mated ? 1.0 : apds.alpha;
    double p[3], qr[4], Rr[3][3], Ro[3][3], pm[3], om[3];
    for (int i = 0; i < 3; i++)
        p[i] = (g->portB[i] - pAl[i]) + (1.0 - a) * (dock.pCap[i] - (g->portB[i] - pAl0[i]));
    quat_nlerp(dock.qCap, dock.qHm, a, qr);
    qmat_body(qr, Rr);
    for (int i = 0; i < 3; i++)
        for (int j = 0; j < 3; j++) Ro[i][j] = Rt[i][0] * Rr[0][j] + Rt[i][1] * Rr[1][j] + Rt[i][2] * Rr[2][j];
    mv(Rt, p, pm);
    cross3(wt, pm, om);
    /* AND THE POSE'S OWN RATE -- the ring's stroke, the misalignment damping
     * out -- in v and w, so that the state's velocity is how its position
     * moves (portview carries the vehicles between datagrams by v: a
     * docked Orbiter whose v left out the ring's 0.076 in/s jittered
     * against the ISS, 2026-10-09). */
    double dpv[3] = { 0, 0, 0 }, wrel[3] = { 0, 0, 0 };
    double dt = st.t - dock.tPrev;
    if (dock.tPrev >= 0.0 && dt > 1e-6 && dt < 5.0) {
        double dp[3], qi[4], dq[4];
        for (int i = 0; i < 3; i++) dp[i] = (p[i] - dock.pPrev[i]) / dt;
        mv(Rt, dp, dpv);
        /* dq = conj(qPrev) * qr: the relative attitude's change, in the
         * Orbiter's body; its rate is twice its vector part over dt */
        qi[0] = dock.qPrev[0]; qi[1] = -dock.qPrev[1]; qi[2] = -dock.qPrev[2]; qi[3] = -dock.qPrev[3];
        dq[0] = qi[0] * qr[0] - qi[1] * qr[1] - qi[2] * qr[2] - qi[3] * qr[3];
        dq[1] = qi[0] * qr[1] + qi[1] * qr[0] + qi[2] * qr[3] - qi[3] * qr[2];
        dq[2] = qi[0] * qr[2] - qi[1] * qr[3] + qi[2] * qr[0] + qi[3] * qr[1];
        dq[3] = qi[0] * qr[3] + qi[1] * qr[2] - qi[2] * qr[1] + qi[3] * qr[0];
        double sg = dq[0] < 0.0 ? -1.0 : 1.0;
        for (int i = 0; i < 3; i++) wrel[i] = 2.0 * sg * dq[1 + i] / dt;
    }
    if (dt > 1e-6 || dock.tPrev < 0.0) {
        memcpy(dock.pPrev, p, sizeof dock.pPrev);
        memcpy(dock.qPrev, qr, sizeof dock.qPrev);
        dock.tPrev = st.t;
    }
    for (int i = 0; i < 3; i++) { st.r[i] = rt[i] + pm[i]; st.v[i] = vt[i] + om[i] + dpv[i]; }
    mat_quat(Ro, st.q);
    mtv(Ro, wt, st.w);
    for (int i = 0; i < 3; i++) st.w[i] += wrel[i];
}

/* The hooks are open under a docked Orbiter: let go.  The Orbiter keeps the
 * pose and rates dock_hold gives it now; YAGPC_VEHDYN_UNDOCK_FPS (default 0)
 * adds a speed along the port's axis, away from the vehicle. */
static void undock_release(void) {
    int k = dock.k;
    dock_hold();
    const struct Tgt *g = &tgt[k];
    double fps = 0.0;
    const char *e = getenv("YAGPC_VEHDYN_UNDOCK_FPS");      /* read now, not cached: once an undocking */
    if (e && *e) fps = atof(e);
    if (fps != 0.0 && g->port) {
        double rt[3], vt[3], Rt[3][3], wt[3], a[3];
        tgt_now(g, rt, vt);
        tgt_frame(g, rt, vt, Rt, wt);
        mv(Rt, g->portAx, a);
        for (int i = 0; i < 3; i++) st.v[i] += fps * 0.3048 * a[i];
    }
    dock.state = DOCK_FREE;
    dock.mated = false;
    dock.touching = false;
    dock.away = true;
    dock.tPrev = -1.0;
    fprintf(stderr, "vehdyn: UNDOCKED from vehicle %d at t=%.1f: HOOKS 1, 2 OPEN, UNDOCK COMPLETE; "
                    "the Orbiter is free%s\n", g->norad, st.t, fps != 0.0 ? " (pushed off)" : "");
}

/* Free: has the ring met a port?  At most one vehicle is in reach. */
static void dock_check(void) {
    for (int k = 0; k < tgtN; k++) {
        const struct Tgt *g = &tgt[k];
        if (!g->port || !g->placed) continue;
        double rt[3], vt[3], Rt[3][3], wt[3];
        tgt_now(g, rt, vt);
        if (fabs(rt[0] - st.r[0]) > 100.0 || fabs(rt[1] - st.r[1]) > 100.0 || fabs(rt[2] - st.r[2]) > 100.0)
            continue;
        tgt_frame(g, rt, vt, Rt, wt);
        double pm[3], P[3], Pv[3], a[3], u[3], tmp[3];
        mv(Rt, g->portB, pm);
        mv(Rt, g->portAx, a);
        mv(Rt, g->portUp, u);
        cross3(wt, pm, tmp);
        for (int i = 0; i < 3; i++) { P[i] = rt[i] + pm[i]; Pv[i] = vt[i] + tmp[i]; }
        double Ro[3][3], b[3], bm[3], wb[3], Q[3], Qv[3];
        qmat_body(st.q, Ro);
        ring_body(apds.ring, b);
        mv(Ro, b, bm);
        cross3(st.w, b, tmp);
        mv(Ro, tmp, wb);
        double d[3], dn = 0.0, s = 0.0, rv = 0.0;
        for (int i = 0; i < 3; i++) {
            Q[i] = st.r[i] + bm[i];
            Qv[i] = st.v[i] + wb[i];
            d[i] = Q[i] - P[i];
            dn += d[i] * d[i];
            s += d[i] * a[i];
            rv += (Qv[i] - Pv[i]) * a[i];
        }
        if (dock.away) {
            if (sqrt(dn) > 2.0 * DOCK_NEAR_M) dock.away = false;
            continue;
        }
        if (sqrt(dn) > DOCK_NEAR_M) continue;
        double lat = sqrt(fmax(0.0, dn - s * s));
        if (s > 0.0 || lat > CATCH_M) { dock.touching = false; continue; }
        double closing = -rv;                    /* along the axis, toward the port */
        if (closing <= 0.0) continue;            /* inside the plane but opening */
        const double FT = 0.3048;
        double ang[3];
        dock_angles(Ro, a, u, ang);
        bool inside = closing / FT <= CLOSE_MAX_FPS && lat / 0.0254 <= LAT_MAX_IN &&
                      fabs(ang[0]) <= ANG_LIM_DEG && fabs(ang[1]) <= ANG_LIM_DEG && fabs(ang[2]) <= ANG_LIM_DEG;
        const char *why = "";
        bool ready = apds_ready(&why);
        bool ok = inside && ready;
        if (!dock.touching) {
            dock.contacts++;
            apds.contactT = st.t;                    /* INITIAL CONTACT */
            fprintf(stderr, "vehdyn: CONTACT with vehicle %d's port: closing %.3f ft/s%s, lateral %.2f in, "
                            "pitch %+.2f yaw %+.2f roll %+.2f deg -- %s%s\n",
                    g->norad, closing / FT, closing / FT > CLOSE_SPEC_FPS ? " (over the 0.13 spec)" : "",
                    lat / 0.0254, ang[0], ang[1], ang[2],
                    ok ? "CAPTURE" : !inside ? "OUTSIDE THE CAPTURE ENVELOPE: no capture" : "NO CAPTURE: ",
                    ok || !inside ? "" : why);
        }
        if (!ok) {
            /* the contact takes the closing; nothing passes through */
            for (int i = 0; i < 3; i++) st.v[i] += closing * a[i];
            dock.touching = true;
            return;
        }
        /* CAPTURE: the pose now, and the aligned attitude, in the vehicle's body */
        double Rr[3][3], dr[3], Rh[3][3], y[3];
        for (int i = 0; i < 3; i++) dr[i] = st.r[i] - rt[i];
        mtv(Rt, dr, dock.pCap);
        for (int i = 0; i < 3; i++)
            for (int j = 0; j < 3; j++) Rr[i][j] = Rt[0][i] * Ro[0][j] + Rt[1][i] * Ro[1][j] + Rt[2][i] * Ro[2][j];
        mat_quat(Rr, dock.qCap);
        /* mated: body +Z along the port's axis (the ring, -Z, faces into
         * it), +X along its up, +Y completing the set */
        cross3(g->portAx, g->portUp, y);
        for (int i = 0; i < 3; i++) { Rh[i][0] = g->portUp[i]; Rh[i][1] = y[i]; Rh[i][2] = g->portAx[i]; }
        mat_quat(Rh, dock.qHm);
        dock.state = DOCK_CAPTURED;
        dock.tPrev = -1.0;
        apds.captureT = st.t + 1.0;                  /* the capture latches: CAPTURE a second on */
        apds.alpha = 0.0;
        apds.dampT0 = -1.0;
        dock.k = k;
        dock.t0 = st.t;
        dock.mated = false;
        dock.touching = false;
        dock_hold();
        return;
    }
}

static void dock_reset(void) { memset(&dock, 0, sizeof dock); dock.tPrev = -1.0; apds_prep(); }

int vehdyn_docked(void) { return dock.state == DOCK_CAPTURED ? (dock.mated ? 2 : 1) : 0; }

int vehdyn_dock_contacts(void) { return dock.contacts; }

double vehdyn_apds_ring(void) { return apds.ring; }

void vehdyn_advance(double sharedUs) {
    if (sharedUs < 0.0) return;
    double t = sharedUs / 1e6;
    if (!haveTime) { vehdyn_reset(t); return; }
    if (t <= st.t) return;
    /* A long gap -- the computers in HALT, say -- is coasted in larger
     * steps when nothing is firing; with jets on, every step is short. */
    while (st.t < t) {
        ascent_events();
        /* ON THE PAD the stack goes round with the Earth whatever its engines
         * do; its accelerometers feel the pad holding it up. */
        if (asc == ASC_PAD) {
            double dt = t - st.t;
            if (dt > 0.02) dt = 0.02;
            if (dt < 1e-9) { st.t = t; break; }
            double v0[3], g[3], R[3][3];
            memcpy(v0, st.v, sizeof v0);
            tvc_slew(dt);
            pad_state(st.t + dt);
            phys_gravity(st.t, st.r, g);
            double a[3];
            for (int i = 0; i < 3; i++) {
                a[i] = (st.v[i] - v0[i]) / dt - g[i];
                sensedDv[i] += a[i] * dt;
            }
            qmat_body(st.q, R);
            for (int i = 0; i < 3; i++) sfB[i] = R[0][i] * a[0] + R[1][i] * a[1] + R[2][i] * a[2];
            /* the main engines run for 6.6 s before the SRBs light: their
             * propellant comes out of the tank here, though the hold-down
             * posts take their thrust */
            {
                double fp[3] = { 0, 0, 0 }, tp[3] = { 0, 0, 0 }, me = 0.0, ms = 0.0;
                ascent_loads(fp, tp, &me, &ms);
                if (me > 0.0) {
                    etLo2 -= me * dt * 6.0 / 7.0;
                    etLh2 -= me * dt / 7.0;
                    if (etLo2 < 0.0) etLo2 = 0.0;
                    if (etLh2 < 0.0) etLh2 = 0.0;
                    mass_properties();
                }
            }
            hist_push();
            state_log();
            continue;
        }
        double f[3], tau[3], mdot[NMOD], mdotEt = 0.0, mdotSrb = 0.0;
        jet_loads(f, tau, mdot);
        ascent_loads(f, tau, &mdotEt, &mdotSrb);
        if (asc == ASC_NONE) {          /* the orbiter alone: the tables, or the cannonball */
            bool was = aeroOn;
            aeroOn = entry_aero(f, tau);
            ground_forces(f, tau);
            if (aeroOn != was) phys_set_drag(aeroOn ? 0.0 : 2.2, 40.0, 220.0, 360.0);
        }
        bool anyOn = false;                         /* a jet in its tail-on makes no flow yet, but the steps must stay short */
        for (int k = 0; k < VEHDYN_NJETS && !anyOn; k++) anyOn = on[k] && jet_delay_s() > 0.0;
        bool firing = (mdot[0] + mdot[1] + mdot[2] + mdot[3] + mdot[4]) > 0.0 ||
                      asc != ASC_NONE || aeroOn || anyOn;
        double dt = t - st.t;
        double maxDt = firing ? STEP_S : 1.0;
        if (dt > maxDt) dt = maxDt;
        if (dt < 1e-9) { st.t = t; break; }
        oms_slew(dt);
        tvc_slew(dt);
        surf_slew(dt);
        gear_slew(dt);
        /* What the accelerometers feel: everything but gravity -- the jets
         * and the air, the drag taken at the middle of the step. */
        double ad0[3], ad1[3];
        phys_drag_accel(&st, ad0);
        phys_step(&st, dt, firing ? f : NULL, firing ? tau : NULL);
        apds_step(dt);
        bool docked = dock.state == DOCK_CAPTURED;
        if (docked) dock_hold();                  /* moved with the vehicle it is latched to */
        else if (tgtN > 0) dock_check();
        phys_drag_accel(&st, ad1);
        hist_push();
        state_log();
        entry_log();
        for (int i = 0; i < 3; i++) sensedDv[i] += 0.5 * (ad0[i] + ad1[i]) * dt;
        if (firing) {
            double fi[3];
            phys_body_to_inertial(&st, f, fi);
            if (!docked)
                for (int i = 0; i < 3; i++) sensedDv[i] += fi[i] / st.mass * dt;
            for (int k = 0; k < VEHDYN_NJETS; k++)
                if (on[k] && prop[jet_module(&JETS[k])] > 0.0) onSec[k] += dt;
            for (int k = 0; k < VEHDYN_NJETS; k++)
                if (on[k]) jetAge[k] += dt;
            for (int e = 0; e < 2; e++)
                if (oms[e].fire && prop[3 + e] > 0.0) oms[e].onSec += dt;
            for (int m = 0; m < NMOD; m++) {
                prop[m] -= mdot[m] * dt;
                if (prop[m] < 0.0) prop[m] = 0.0;
            }
            if (asc == ASC_STACK || asc == ASC_ORB_ET) {
                double vn = sqrt(st.v[0] * st.v[0] + st.v[1] * st.v[1] + st.v[2] * st.v[2]);
                double rn = sqrt(st.r[0] * st.r[0] + st.r[1] * st.r[1] + st.r[2] * st.r[2]);
                double ai[3], ti[3], tn = 0, ta = 0, da = 0, ga = 0;
                phys_body_to_inertial(&st, aeroFb, ai);
                for (int i = 0; i < 3; i++) {
                    ti[i] = fi[i] - ai[i];
                    tn += ti[i] * ti[i];
                    ta += ti[i] * st.v[i] / vn;
                    da -= ai[i] * st.v[i] / vn;
                    ga += 3.986004418e14 / (rn * rn) * (st.r[i] / rn) * st.v[i] / vn;
                }
                budThrust += sqrt(tn) / st.mass * dt;
                budThrustAlong += ta / st.mass * dt;
                budDrag += da / st.mass * dt;
                budGrav += ga * dt;
            }
            if (asc != ASC_NONE) {
                etLo2 -= mdotEt * dt * 6.0 / 7.0;
                etLh2 -= mdotEt * dt / 7.0;
                srbProp -= 0.5 * mdotSrb * dt;
                if (etLo2 < 0.0) etLo2 = 0.0;
                if (etLh2 < 0.0) etLh2 = 0.0;
                if (srbProp < 0.0) srbProp = 0.0;
                for (int i = 0; i < 3; i++) sfB[i] = f[i] / st.mass;
            }
            mass_properties();
        }
        /* THE ORBITER ALONE: what the accelerometer assemblies feel is the
         * jets' and engines' thrust over the mass plus the air's drag, the
         * same quantity sensedDv integrates.  It was set only while the stack
         * flew, so after ET separation the AAs read the last ascent value
         * through OMS burns, RCS firings and (to come) entry. */
        if (asc == ASC_NONE) {
            double a[3], R[3][3];
            for (int i = 0; i < 3; i++) a[i] = 0.5 * (ad0[i] + ad1[i]);
            if (firing && !docked) {
                double fi[3];
                phys_body_to_inertial(&st, f, fi);
                for (int i = 0; i < 3; i++) a[i] += fi[i] / st.mass;
            }
            qmat_body(st.q, R);
            for (int i = 0; i < 3; i++) sfB[i] = R[0][i] * a[0] + R[1][i] * a[1] + R[2][i] * a[2];
        }
    }
    targets_advance();
}

void vehdyn_set_fire_words(const uint16_t ff[5], const uint16_t fa[5], double sharedUs) {
    if (!vehdyn_enabled()) return;
    vehdyn_advance(sharedUs);
    bool changed = false;
    for (int k = 0; k < VEHDYN_NJETS; k++) {
        const Jet *j = &JETS[k];
        uint16_t w = (j->mdm == 'F') ? ff[j->unit] : fa[j->unit];
        bool now = (w & j->bit) != 0;
        if (now != on[k]) changed = true;
        if (now && !on[k]) jetAge[k] = 0.0;
        on[k] = now;
    }
    if (changed) {
        fireChanges++;
        /* YAGPC_VEHDYN_TRACE=1: every change of the fire command, with the
         * jets then on -- which jets a THC pulse or an RHC deflection fired,
         * and when. */
        static int trace = -1;
        if (trace < 0) trace = yagpc_getenv("YAGPC_VEHDYN_TRACE") != NULL;
        if (trace) {
            fprintf(stderr, "vehdyn: t=%.3f s fire:", st.t);
            int n = 0;
            for (int k = 0; k < VEHDYN_NJETS; k++)
                if (on[k]) { fprintf(stderr, " %s", JETS[k].name); n++; }
            fprintf(stderr, "%s   rates p q r %+.3f %+.3f %+.3f deg/s\n", n ? "" : " none",
                    st.w[0] * 57.29578, st.w[1] * 57.29578, st.w[2] * 57.29578);
        }
    }
}

/* ---------------------------------------------------------------------
 * THE VEHICLE'S CLOCK AND THE EARTH UNDER IT.
 *
 * The state's time t is the shared clock in seconds; the timing unit reports
 * GMT from the same clock, offset by the epoch the run stands for
 * (mtumodel.c, mtu_fill_time), and tells this module that offset as the Unix
 * time of t = 0.  The flight software counts GMT in seconds as
 * day-of-year x 86400 + seconds of the day, with day 1 Jan 1 -- FPMMTURM
 * defaults an unset clock to X'30' half-hours, "GMT TO 1 DAY" -- and so does
 * vehdyn_gmt().  A run that crosses New Year's Eve sees the count wrap, as
 * the unit's own day field does.
 *
 * The Earth turns as the flight software believes it does, exactly: M50 to
 * Earth-fixed at its epoch is GLW_RNP_MAT_COMP (GLWRNP.hal) evaluated with
 * the tape's I-loads -- LAUNCH_YEAR 2000, RNP_DAY 75 (CGGCOM.hal:576-583;
 * YAGPC_RNP=year,day for a tape built otherwise) -- the epoch is
 * RNP_DAY x 86400 (GO2ORB.hal, step 127.7D), and the angle since is
 * CGNS_EARTH_RATE (CGNCOM.hal:123) times the time since (GNFEAR.hal).  A GPS
 * position is then the truth state's own Earth-fixed position as PASS will
 * convert it back, with no difference of frame for navigation to absorb; the
 * gravity field turns with the same Earth.  That this is PASS's model of the
 * sky rather than the real one -- its fit is good near 2022 and the I-loads
 * say 2000 -- does not matter: no part of this simulation looks at stars. */
#define PASS_EARTH_RATE 0.729211514646E-4


static void pass_rnp(int year, int day, double A[3][3]) {
    const double PI = 3.14159265358979323846;
    double jday = day + trunc(365.25 * (year + 4799)) - 31790.5;
    double ut1 = jday - 2459579.5;
    double et = ut1 + 63.18 / 86400.0;
    double at = et * PI * 1e-4, sa = sin(at), ca = cos(at), ss = sa * sa, cc = 1.0 - ss;
    double s2 = 2 * ca * sa, c2 = cc - ss, s3 = sa * (3 * cc - ss), c3 = ca * (cc - 3 * ss);
    double X = 4.086914938E-5 + 3.30570821156E-9 * et + 5.3101057542E-13 * et * et
             + 1.91701187619E-5 * ca + 6.84908162624E-6 * sa - 6.07687147621E-6 * c2
             - 5.08608200417E-6 * s2 - 2.0912057236E-5 * c3 - 3.61848835411E-5 * s3;
    double Y = 7.00499683245E-3 + 2.67922724381E-7 * et - 3.72836339327E-13 * et * et
             - 1.08609567896E-5 * ca - 1.23753947146E-5 * sa - 8.83842901467E-7 * c2
             + 6.05983470459E-6 * s2 - 2.73258319638E-5 * c3 + 1.48249685562E-5 * s3;
    double Z = fmod(1.72302078155 + 6.30038748669 * ut1 - 2.30211679566E-15 * ut1 * ut1, 2 * PI);
    double cx = cos(X), sx = sin(X), cy = cos(Y), sy = sin(Y), cz = cos(Z), sz = sin(Z);
    A[0][0] = cy * cz;  A[0][1] = cx * sz + sx * sy * cz;  A[0][2] = sx * sz - cx * sy * cz;
    A[1][0] = -cy * sz; A[1][1] = cx * cz - sx * sy * sz; A[1][2] = sx * cz + cx * sy * sz;
    A[2][0] = sy;       A[2][1] = -sx * cy;               A[2][2] = cx * cy;
}

void vehdyn_set_gmt_zero(double unixAtZero) {
    unixZero = unixAtZero;
    time_t whole = (time_t)floor(unixAtZero);
    struct tm g;
    gmtime_r(&whole, &g);
    double z = (g.tm_yday + 1) * 86400.0 + g.tm_hour * 3600.0 + g.tm_min * 60.0 + g.tm_sec
             + (unixAtZero - (double)whole);
    if (fabs(z - gmtZero) < 1e-3) return;          /* already so */
    gmtZero = z;
    /* A RESTORED VEHICLE FLIES ON THROUGH THE GAP.  The timing unit's GMT
     * includes the time the restored computers sat in HALT before RUN (its
     * latched halt offset), which the flight software's clock counts and the
     * restored state did not: coast the truth through it, as the real
     * vehicle would have while its computers were stopped, so that state and
     * GMT agree again.  Without this the flight software's navigation,
     * propagated to the new GMT, was seconds -- tens of kilometres -- ahead
     * of the truth. */
    if (restoredGmt > 0.0) {
        double gap = z - restoredGmt;
        restoredGmt = -1.0;
        if (gap > 1e-6 && gap < 3600.0) {
            double r[3], v[3];
            memcpy(r, st.r, sizeof r);
            memcpy(v, st.v, sizeof v);
            PhysState c = st;
            c.t = 0.0;
            phys_advance_to(&c, gap, 1.0, NULL, NULL);
            memcpy(st.r, c.r, sizeof st.r); memcpy(st.v, c.v, sizeof st.v);
            memcpy(st.q, c.q, sizeof st.q); memcpy(st.w, c.w, sizeof st.w);
            histCount = 0;
            hist_push();
            fprintf(stderr, "vehdyn: restored state coasted %.3f s, to the timing unit's GMT\n", gap);
        }
    }
    int year = 2000, day = 75;
    const char *e = yagpc_getenv("YAGPC_RNP");
    if (e != NULL) sscanf(e, "%d,%d", &year, &day);
    double A[3][3];
    pass_rnp(year, day, A);
    /* angle = rate (GMT - RNP_DAY 86400), GMT = gmtZero + t */
    phys_set_earth(A, 0.0, day * 86400.0 - gmtZero, PASS_EARTH_RATE);
}

bool vehdyn_state_at(double t, double r[3], double v[3]) {
    if (histCount == 0) return false;
    int k = histHead, newer = -1;
    for (int n = 0; n < histCount; n++) {
        if (hist[k].t <= t) break;
        newer = k;
        k = (k - 1 + HIST_N) % HIST_N;
        if (n == histCount - 1) return false;          /* older than we keep */
    }
    if (newer < 0) {                                     /* at or after the newest */
        if (t - hist[k].t > 1e-9) return false;
        memcpy(r, hist[k].r, 3 * sizeof *r); memcpy(v, hist[k].v, 3 * sizeof *v);
        return true;
    }
    double t0 = hist[k].t, h = hist[newer].t - t0, s = (t - t0) / h;
    double s2 = s * s, s3 = s2 * s;
    double h00 = 2 * s3 - 3 * s2 + 1, h10 = s3 - 2 * s2 + s, h01 = -2 * s3 + 3 * s2, h11 = s3 - s2;
    double d00 = (6 * s2 - 6 * s) / h, d10 = 3 * s2 - 4 * s + 1, d01 = (-6 * s2 + 6 * s) / h,
           d11 = 3 * s2 - 2 * s;
    for (int i = 0; i < 3; i++) {
        double r0 = hist[k].r[i], v0 = hist[k].v[i], r1 = hist[newer].r[i], v1 = hist[newer].v[i];
        r[i] = h00 * r0 + h10 * h * v0 + h01 * r1 + h11 * h * v1;
        v[i] = d00 * r0 + d10 * v0 + d01 * r1 + d11 * v1;
    }
    return true;
}

double vehdyn_gmt(double t) { return (gmtZero >= 0.0) ? gmtZero + t : -1.0; }
double vehdyn_unix(double t) { return (unixZero >= 0.0) ? unixZero + t : -1.0; }

const PhysState *vehdyn_state(void) { return &st; }
double vehdyn_propellant(int module) { return (module >= 0 && module < NMOD) ? prop[module] : 0.0; }
double vehdyn_oms_load_kg(int e) { return (e >= 0 && e <= 1) ? OMS_LOAD_LB[e] * LB_KG : 0.0; }
double vehdyn_oms_gauge_full_kg(void) { return OMS_GAUGE_FULL_LB * LB_KG; }
double vehdyn_rcs_load_kg(int k) { return (k >= 0 && k < 3) ? RCS_LOAD_KG(k) : 0.0; }
double vehdyn_rcs_gauge_pct0(int k) { return (k >= 0 && k < 3) ? RCS_GAUGE_PCT0[k] : 0.0; }

void vehdyn_set_propellant(int module, double kg) {
    if (module < 0 || module >= NMOD) return;
    prop[module] = (kg > 0.0) ? kg : 0.0;
    mass_properties();
}

void vehdyn_set_oms(int e, bool fire, bool powered, double pitchDeg, double yawDeg,
                    double sharedUs) {
    if (!vehdyn_enabled() || e < 0 || e > 1) return;
    vehdyn_advance(sharedUs);
    if (fire != oms[e].fire) {
        fireChanges++;
        static int trace = -1;
        if (trace < 0) trace = yagpc_getenv("YAGPC_VEHDYN_TRACE") != NULL;
        if (trace)
            fprintf(stderr, "vehdyn: t=%.3f s %s OMS %s, gimbal %+.2f %+.2f deg\n", st.t,
                    e ? "right" : "left", fire ? "ON" : "off", oms[e].pos[0], oms[e].pos[1]);
    }
    if (oms[e].fire && !fire) oms[e].tail = OMS_TAILOFF_S;
    if (fire) oms[e].tail = 0.0;
    oms[e].fire = fire;
    oms[e].powered = powered;
    if (powered) { oms[e].cmd[0] = pitchDeg; oms[e].cmd[1] = yawDeg; }
}

bool vehdyn_oms_burning(int e) {
    return e >= 0 && e <= 1 && oms[e].fire && prop[3 + e] > 0.0;
}

double vehdyn_oms_thrust(int e) { return (e >= 0 && e <= 1) ? oms_fraction(e) : 0.0; }

double vehdyn_oms_gimbal(int e, int axis) {
    return (e >= 0 && e <= 1 && axis >= 0 && axis <= 1) ? oms[e].pos[axis] : 0.0;
}

double vehdyn_oms_on_seconds(int e) { return (e >= 0 && e <= 1) ? oms[e].onSec : 0.0; }
void vehdyn_sensed_dv(double out[3]) { memcpy(out, sensedDv, sizeof sensedDv); }
double vehdyn_jet_on_seconds(int k) { return (k >= 0 && k < VEHDYN_NJETS) ? onSec[k] : 0.0; }
const char *vehdyn_jet_name(int k) { return (k >= 0 && k < VEHDYN_NJETS) ? JETS[k].name : "?"; }
int vehdyn_jet_index(const char *name) {
    for (int k = 0; k < VEHDYN_NJETS; k++) if (strcmp(JETS[k].name, name) == 0) return k;
    return -1;
}

void vehdyn_report(void) {
    if (!vehdyn_enabled() || !haveTime) return;
    double fired = 0.0;
    for (int k = 0; k < VEHDYN_NJETS; k++) fired += onSec[k];
    fprintf(stderr, "vehdyn: t=%.1f s; %ld fire-command change(s), %.2f jet-seconds; "
                    "RCS propellant F/L/R %.1f/%.1f/%.1f kg; OMS L/R %.1f/%.1f kg, "
                    "%.1f/%.1f s burning; rates %.4f/%.4f/%.4f deg/s; "
                    "q %.6f %.6f %.6f %.6f\n",
            st.t, fireChanges, fired, prop[0], prop[1], prop[2], prop[3], prop[4],
            oms[0].onSec, oms[1].onSec,
            st.w[0] * 180 / VD_PI, st.w[1] * 180 / VD_PI, st.w[2] * 180 / VD_PI,
            st.q[0], st.q[1], st.q[2], st.q[3]);
}

/* ---------------------------------------------------------------------
 * IN A SESSION CAPTURE (mdmdev.c writes it into vehdyn.json).  Everything
 * that is state rather than configuration, as numbers in a fixed order after
 * a version.  A restore starts the vehicle's clock at zero, so the state's
 * time is rebased: t becomes 0 and the history starts over at that instant;
 * GMT stays continuous because the timing unit's epoch moves with it
 * (vehdyn_set_gmt_zero is called again from the restored clock). */
#define SAVE_VERSION 1.0

int vehdyn_save(double *b, int max) {
    int n = 0;
#define PUT(x) do { if (n < max) b[n] = (double)(x); n++; } while (0)
    PUT(SAVE_VERSION);
    PUT(haveTime ? 1 : 0);
    PUT(st.t);
    for (int i = 0; i < 3; i++) PUT(st.r[i]);
    for (int i = 0; i < 3; i++) PUT(st.v[i]);
    for (int i = 0; i < 4; i++) PUT(st.q[i]);
    for (int i = 0; i < 3; i++) PUT(st.w[i]);
    for (int k = 0; k < NMOD; k++) PUT(prop[k]);
    for (int i = 0; i < 3; i++) PUT(sensedDv[i]);
    for (int k = 0; k < VEHDYN_NJETS; k++) PUT(on[k] ? 1 : 0);
    for (int k = 0; k < VEHDYN_NJETS; k++) PUT(onSec[k]);
    for (int e = 0; e < 2; e++) {
        PUT(oms[e].fire ? 1 : 0); PUT(oms[e].powered ? 1 : 0);
        PUT(oms[e].cmd[0]); PUT(oms[e].cmd[1]); PUT(oms[e].pos[0]); PUT(oms[e].pos[1]);
        PUT(oms[e].onSec);
    }
    PUT(gmtZero >= 0.0 ? gmtZero + st.t : -1.0);      /* the state's GMT */
    PUT(oms[0].tail); PUT(oms[1].tail);
    /* the ascent: what the vehicle is, and what it has left */
    PUT(asc); PUT(etLo2); PUT(etLh2); PUT(srbProp); PUT(srbIgnT < 0.0 ? -1.0 : srbIgnT - st.t);
    PUT(padAz);
    for (int i = 0; i < 3; i++) PUT(padR[i]);
    for (int i = 0; i < 3; i++) for (int j = 0; j < 3; j++) PUT(padCbe[i][j]);
    for (int a = 0; a < 5; a++) for (int x = 0; x < 2; x++) { PUT(tvcCmd[a][x]); PUT(tvcPos[a][x]); }
    PUT(dryKg);
    /* the aerosurfaces: commands, positions, the body flap and its drive.
     * Without them a resumed entry restarted every surface at zero and the
     * body flap's drive stale -- a jolt PASS then had to fly out of. */
    for (int k = 0; k < SURF_N; k++) { PUT(surfCmd[k]); PUT(surfPos[k]); }
    PUT(bfPos); PUT(bfDrive);
    PUT(gearArmed); PUT(gearDeploying); PUT(gearPos);
    PUT(chuteArmed); PUT(chuteOut); PUT(chuteGone); PUT(chuteOutT < 0.0 ? -1.0 : st.t - chuteOutT);
    PUT(wowMain[0]); PUT(wowMain[1]); PUT(wowNose);
    PUT(brakesOn); PUT(probePos[0]); PUT(probePos[1]);
    /* the docking and the APDS (a -3 marks this form; times are kept
     * relative to the clock, -1e9 for none) */
#define REL(x) ((x) < 0.0 ? -1e9 : (x) - st.t)
    PUT(-3.0);
    PUT(dock.state); PUT(dock.k); PUT(dock.state == DOCK_CAPTURED ? st.t - dock.t0 : 0.0);
    for (int i = 0; i < 3; i++) PUT(dock.pCap[i]);
    for (int i = 0; i < 4; i++) PUT(dock.qCap[i]);
    for (int i = 0; i < 4; i++) PUT(dock.qHm[i]);
    PUT(dock.mated); PUT(dock.contacts);
    PUT(apds.sw); PUT(apds.on); PUT(apds.circProtOff); PUT(apds.pyroProtOff); PUT(apds.ring);
    PUT(apds.drive); PUT(REL(apds.driveStopT)); PUT(apds.fixersOff); PUT(apds.dampers);
    PUT(REL(apds.dampT0)); PUT(REL(apds.latchT)); PUT(apds.latchesOpen); PUT(apds.hooks);
    PUT(apds.hooks == HOOKS_OPEN ? -1e9 : apds.hookT0 - st.t); PUT(REL(apds.captureT)); PUT(apds.alpha);
    PUT(dock.away ? 1.0 : 0.0); PUT(apds.undockComplete ? 1.0 : 0.0);      /* the undocking (after the 33 above) */
#undef REL
#undef PUT
    return n;
}

double vehdyn_load(const double *b, int n) {
    int i = 0;
#define GET() ((i < n) ? b[i++] : (i++, 0.0))
    if (n < 1 || GET() != SAVE_VERSION) return -1.0;
    bool had = GET() != 0.0;
    double t = GET();
    for (int k = 0; k < 3; k++) st.r[k] = GET();
    for (int k = 0; k < 3; k++) st.v[k] = GET();
    for (int k = 0; k < 4; k++) st.q[k] = GET();
    for (int k = 0; k < 3; k++) st.w[k] = GET();
    for (int k = 0; k < NMOD; k++) prop[k] = GET();
    for (int k = 0; k < 3; k++) sensedDv[k] = GET();
    for (int k = 0; k < VEHDYN_NJETS; k++) on[k] = GET() != 0.0;
    for (int k = 0; k < VEHDYN_NJETS; k++) onSec[k] = GET();
    for (int e = 0; e < 2; e++) {
        oms[e].fire = GET() != 0.0; oms[e].powered = GET() != 0.0;
        oms[e].cmd[0] = GET(); oms[e].cmd[1] = GET();
        oms[e].pos[0] = GET(); oms[e].pos[1] = GET();
        oms[e].onSec = GET();
    }
    double gmtCap = (i < n) ? b[i] : -1.0;
    i++;
    for (int e = 0; e < 2; e++, i++) oms[e].tail = (i < n) ? b[i] : 0.0;
    if (i < n) {
        asc = (int)GET(); etLo2 = GET(); etLh2 = GET(); srbProp = GET();
        double ig = GET();
        srbIgnT = ig < 0.0 ? -1.0 : ig;            /* rebased: the clock restarts at 0 */
        padAz = GET();
        for (int k = 0; k < 3; k++) padR[k] = GET();
        for (int k = 0; k < 3; k++) for (int j = 0; j < 3; j++) padCbe[k][j] = GET();
        for (int a = 0; a < 5; a++) for (int x = 0; x < 2; x++) { tvcCmd[a][x] = GET(); tvcPos[a][x] = GET(); }
        if (i < n) dryKg = GET();
        if (i + 2 * SURF_N + 2 <= n) {             /* absent in older captures */
            for (int k = 0; k < SURF_N; k++) { surfCmd[k] = GET(); surfPos[k] = GET(); }
            bfPos = GET();
            bfDrive = (int)GET();
        }
        if (i + 10 <= n) {
            gearArmed = GET() != 0.0; gearDeploying = GET() != 0.0; gearPos = GET();
            chuteArmed = GET() != 0.0; chuteOut = GET() != 0.0; chuteGone = GET() != 0.0;
            double ago = GET();
            chuteOutT = ago < 0.0 ? -1.0 : -ago;      /* the restored clock starts at 0 */
            wowMain[0] = (int)GET(); wowMain[1] = (int)GET(); wowNose = (int)GET();
        }
        if (i + 3 <= n) {
            brakesOn = GET() != 0.0; probePos[0] = GET(); probePos[1] = GET();
        }
        dock_reset();                                /* and the APDS in its docking-prep state */
        if (i + 33 <= n && b[i] == -3.0) {
            /* the restored clock starts at 0: a time t then is t - capture now */
#define ABS(x) ((x) <= -1e8 ? -1.0 : (x))
            i++;
            dock.state = (int)GET(); dock.k = (int)GET();
            dock.t0 = -GET();
            for (int k = 0; k < 3; k++) dock.pCap[k] = GET();
            for (int k = 0; k < 4; k++) dock.qCap[k] = GET();
            for (int k = 0; k < 4; k++) dock.qHm[k] = GET();
            dock.mated = GET() != 0.0; dock.contacts = (int)GET();
            apds.sw = (uint16_t)GET(); apds.on = GET() != 0.0; apds.circProtOff = GET() != 0.0;
            apds.pyroProtOff = GET() != 0.0; apds.ring = GET();
            apds.drive = (int)GET(); { double x = GET(); apds.driveStopT = ABS(x); }
            apds.fixersOff = GET() != 0.0; apds.dampers = GET() != 0.0;
            { double x = GET(); apds.dampT0 = x <= -1e8 ? -1.0 : x; }
            { double x = GET(); apds.latchT = ABS(x); }
            apds.latchesOpen = GET() != 0.0; apds.hooks = (int)GET();
            { double x = GET(); apds.hookT0 = x <= -1e8 ? 0.0 : x; }
            { double x = GET(); apds.captureT = x <= -1e8 ? -1.0 : x; }
            apds.alpha = GET();
            if (i + 2 <= n) {                      /* absent in captures from before the undocking */
                dock.away = GET() != 0.0;
                apds.undockComplete = GET() != 0.0;
            }
#undef ABS
        } else if (i + 17 <= n) {
            /* the first form (2026-10-09, before the APDS): the retraction
             * ran by itself, 60 s of damping then 320 s */
            dock.state = (int)GET(); dock.k = (int)GET();
            double ago = GET();
            dock.t0 = -ago;
            for (int k = 0; k < 3; k++) dock.pCap[k] = GET();
            for (int k = 0; k < 4; k++) dock.qCap[k] = GET();
            for (int k = 0; k < 3; k++) (void)GET();             /* its hard-mated position */
            for (int k = 0; k < 4; k++) dock.qHm[k] = GET();
            if (dock.state == DOCK_CAPTURED) {
                double f = (ago - 60.0) / 320.0;
                f = f < 0.0 ? 0.0 : f > 1.0 ? 1.0 : f;
                dock.mated = f >= 1.0;
                apds.alpha = 1.0;
                apds.captureT = -ago;
                apds.dampT0 = -ago;
                apds.ring = APDS_ZO_INITIAL - f * (APDS_ZO_INITIAL - APDS_ZO_FINAL);
                if (dock.mated) { apds.hooks = HOOKS_CLOSED; apds.hookT0 = -ago; }
            }
        }
        if (dock.state != DOCK_CAPTURED || dock.k < 0 || dock.k >= TGT_MAX) dock.state = DOCK_FREE;
        if (asc != ASC_NONE) phys_set_drag(0.0, 0.0, 0.0, 0.0);
    }
#undef GET
    if (i > n + 3 && asc == ASC_NONE) return -1.0;     /* the GMT and the tail-offs may be missing: older */
    haveTime = had;
    st.t = 0.0;                    /* the restored clock's zero */
    mass_properties();
    histCount = 0;
    hist_push();
    if (gmtZero >= 0.0) gmtZero += t;
    if (unixZero >= 0.0) unixZero += t;
    restoredGmt = gmtCap;
    startRel.pending = false;      /* a restored vehicle is where it was */
    return t;
}

/* THE NAVIGATION BASE, Earth-fixed: where PASS's navigation state is -- the
 * IMUs' location, which its landing aids are measured from (the MLS antenna
 * offset CGNS_MLSANT_NB_DIST, GNAMLS.hal:257; the radar altimeter's
 * 12.915 ft at 2.005 rad, GHEUPG.hal:457-463).  Position m, velocity m/s
 * relative to the turning Earth, and body -> Earth-fixed. */
void vehdyn_cg_offset(double b[3]) { memcpy(b, cgB, sizeof cgB); }

void vehdyn_navbase_ef(double rEf[3], double vEf[3], double Cbe[3][3]) {
    double nb[3], d[3], dI[3], wd[3], wdI[3], M[3][3];
    to_body(NB_XO, NB_YO, NB_ZO, nb);
    for (int i = 0; i < 3; i++) d[i] = nb[i] - cgB[i];
    phys_body_to_inertial(&st, d, dI);
    wd[0] = st.w[1] * d[2] - st.w[2] * d[1];
    wd[1] = st.w[2] * d[0] - st.w[0] * d[2];
    wd[2] = st.w[0] * d[1] - st.w[1] * d[0];
    phys_body_to_inertial(&st, wd, wdI);
    double rI[3], vI[3];
    for (int i = 0; i < 3; i++) { rI[i] = st.r[i] + dI[i]; vI[i] = st.v[i] + wdI[i]; }
    phys_inertial_to_earth(st.t, M);
    double rate = phys_earth_rate();
    for (int i = 0; i < 3; i++) {
        rEf[i] = M[i][0] * rI[0] + M[i][1] * rI[1] + M[i][2] * rI[2];
        vEf[i] = M[i][0] * vI[0] + M[i][1] * vI[1] + M[i][2] * vI[2];
    }
    vEf[0] += rate * rEf[1];
    vEf[1] -= rate * rEf[0];
    for (int j = 0; j < 3; j++) {
        double e[3] = { 0, 0, 0 }, eI[3];
        e[j] = 1.0;
        phys_body_to_inertial(&st, e, eI);
        for (int i = 0; i < 3; i++)
            Cbe[i][j] = M[i][0] * eI[0] + M[i][1] * eI[1] + M[i][2] * eI[2];
    }
}

void vehdyn_set_rv(const double r[3], const double v[3]) {
    memcpy(st.r, r, sizeof st.r);
    memcpy(st.v, v, sizeof st.v);
}

void vehdyn_set_attitude(const double q[4], const double w[3]) {
    double n = sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3]);
    for (int i = 0; i < 4; i++) st.q[i] = (n > 0.0) ? q[i] / n : (i == 0);
    for (int i = 0; i < 3; i++) st.w[i] = w ? w[i] : 0.0;
}
