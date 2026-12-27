#!/usr/bin/env python3
"""FLY STS-134: one GPC, from IPL on the pad to the orbit after OMS 2, by the
book -- the crew's keystrokes, the ground's countdown and uplinks, PASS
doing the flying.

    python3 examples/flights/fly_sts134.py --logs DIR [--port-base N]
                                           [--tape VOLUME] [--from STAGE]
                                           [--to STAGE]

It starts simulatePASS.py and then, phase by phase:

  IPL      one GPC to OPS 9, the launch-day NBAT for memory configurations
           1 and 9, GSE polling on (SPEC 1 ITEM 50)
  UPLINK   the ground: the RNP epoch for 2011 day 136 (message 59) and the
           day-of-launch I-loads (sts134-dolilu.json)
  IMU      SPEC 104: the three IMUs to OPERATE, selected, ATT DET, selected
           again (ATT DET deselects them), GYROCOMP; about 50 minutes
  COUNT    OPS 101; the ground's GMT of liftoff 136/12:56:25 (SRB ignition
           follows 2.8 s later) and RESUME; ends, and is captured, at T minus
           --count-to s (default 5 min) with the stack on the pad
  TERMINAL GO FOR AUTO SEQUENCE at T-31 s and GO FOR ENGINE START at T-10 s,
           by the vehicle's own clock; captured at T-8 s
  ASCENT   PASS's: RSLS, liftoff, SRB and ET separation
  OMS 2    the STS-134 Ascent Checklist's OMS 2 cards: DAP AUTO, OPS 105,
           TRIM LOAD, LOAD, TIMER, MNVR, and EXEC at TIG
  OPS2     the Ascent Checklist's post-burn MAJOR MODE CHANGE (OPS 106 PRO),
           then at MET 0:50 the Post Insertion book's TRANSITION TO GNC
           OPS 2 for a single G2: GPC MEMORY configuration 2 per its table,
           and OPS 201 PRO
  ORBIT    one orbit coasting, the truth's osculating orbit logged
  DEORBIT  the ground's targets for the first KSC 15 opportunity within 550
           n.mi. crossrange (deorbit_target.py, from the ORBIT capture);
           the Entry Checklist (ENT/ALL/GEN H): single-G3 GPC MEMORY and
           OPS 301 at TIG-75, the DEORB MNVR targets (TIG, C1, C2, HT,
           THETA T, PRPLT), LOAD, TIMER and the two-engine trims at TIG-45,
           OPS 302 at TIG-25, MNVR to burn attitude at TIG-20, EXEC at
           TIG-15 s; after the burn OPS 303 and MNVR to the EI attitude
  ENTRY    OPS 304 PRO at EI-5 (ENTRY MANEUVERS cue card) and PASS flying;
           ends at EI+25 min, about TAEM -- the vehicle has no ground or
           landing gear yet

with a capture at the end of each phase (sts134-<phase> in DIR), --from
STAGE to resume from one, and --to STAGE to stop after one.  The vehicle's
clock starts at 2011-05-16 11:30:00 UTC so that liftoff, when the alignment
is done, is at STS-134's own 12:56:27.994.

The STS-134 volume is the generic OI-34 tape with the flight's OPS 1
overlay I-loads (yaGPC2/tools/mission_reconfig.py with
sts134-reconfig.json): make it once with

    python3 yaGPC2/tools/mission_reconfig.py \\
        discretePanel/examples/flights/sts134-reconfig.json VOLUME \\
        --mem <an OPS 1 capture's gpc1.mem.bin> --out STS134.mmv
"""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

# CRT pages carry Greek letters (MEDS2 maps 0x7b to sigma); a redirected stdout on Windows is cp1252 and
# a print of such a page ended a flight (Win11-native, 2026-10-31).  Never let a log line do that.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass

# Where the OMS-2 burn aims its apsis, in degrees ahead of the burn point.  omstarget.py used to search 60-300 degrees
# for the cheapest of many near-equal solutions; a state differing by a fraction of a foot per second chose a target
# anywhere from 166 to 194 degrees ahead (THETA T 296 to 324), so every run flew a different OMS-2 and ended 5 ft/s
# from the last (cross-platform pass, 2026-10-31).  190.5 is what the search chose for the reference run.
OMS2_AHEAD_DEG = 190.5

HERE = os.path.dirname(os.path.abspath(__file__))
PANEL = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, PANEL)
import crewscript    # noqa: E402
import groundstation  # noqa: E402
import pilotmode      # noqa: E402
import abort_sites    # noqa: E402
import oi30_addr      # noqa: E402

EPOCH = "2011-05-16T11:27:50"          # was 11:30:00; 130 s earlier since the CRT timer and MET adjust moved into the IMU phase (ledger #426)

# THE GROUND'S "GMT OF PREDICTED LIFTOFF" IS NOT T-0.  PASS's RSLS starts the
# main engines when the countdown (GMT - GMTLO) passes CGSV_T_SSME_ST, -3.8 s,
# and fires SRB ignition CGSV_T_ENG_OK_CK, 6.6 s, later: T-0 = GMTLO + 2.8 s
# (GSRRSL.hal:370, 379, 822-823, 1859-1872).  GMTLO goes up as whole seconds,
# so for STS-134's SRB ignition at 136/12:56:27.994 the ground sent
# 12:56:25, giving 12:56:27.8 plus the RSLS's own latency.
T0 = 136 * 86400 + 12 * 3600 + 56 * 60 + 27.994        # STS-134's SRB ignition
GMTLO = 136 * 86400 + 12 * 3600 + 56 * 60 + 25.0       # what the ground sends
# after ET separation (DOLILU message 25).  The flown value: the STS-134 Space
# Shuttle Mission Report, App. A, has ET SEP at 136/13:05:10 GMT and OMS 2
# ignition at 136/13:33:25.4, 1,695 s later (cutoff 13:36:14.1: 168.6 s, 259.2
# ft/s, 124.3 x 175.8 nmi).  This was 1,756 s, which put the burn 61 s late.
OMS2_DTIG = 1695.0
# THE FLIGHT: STS-134 unless --flight FILE names another (a JSON object with
# any of these keys; "t0" and "gmtlo" as [day, h, m, s]; "env" extra
# environment for the vehicle, e.g. vehdyn's YAGPC_VEHDYN_ET_LB)
FL = {"name": "sts134", "dolilu": "sts134-dolilu.json", "rnp": [2011, 136],
      "timer_in_imu": True,           # the CRT countdown timer and MET adjust are set in the prelaunch scenarios (the IMU phase), as the ground does (ledger #426)
      "orbiter_kg": 121912, "oms2_hp": 124.3, "oms2_ha": 175.8,
      # the day's air and wind for the truth (vehdyn); the same sounding
      # makes the DOLILU's wind table (message 11).  A flight file's
      # relative sounding path is taken from this directory.
      # The truth flies the air at launch, 12:56Z: the 12Z and 15Z Cape
      # soundings interpolated in time.  PASS's table is from 12Z alone, the
      # last balloon before launch (none earlier is archived for 74794).
      # ET-122's dry weight: vehdyn's default is the 58,500 lb SLWT figure, below every SLWT the Missions Summary weighed
      # (59,212 / 59,942 / 59,137 lb on STS-91 / 95 / 88, App. A note); their mean (ledger #370)
      # The Block II engines' thrust: RPL 469,448 lbf vacuum, 104.5% = 490,847 lbf (Van Hooser & Bradley, "Space Shuttle Main
      # Engine -- The Relentless Pursuit of Improvement", NTRS 20120001539, Fig. 2); vehdyn's 100% is the Phase II 470,000, so
      # the 104 command runs at 490,847 / 4,700 = 104.436% (eiumodel's YAGPC_SSME_K104).  Only that level is remapped; the 72%
      # bucket and the 3-g throttling stay 0.12% high.  MECO +0.28 s (runs fin2 / f134k, ledger #370).
      "env": {"YAGPC_VEHDYN_SOUNDING": "sts134-sounding-74794-20110516-1256Z.csv",
              "YAGPC_VEHDYN_ET_INERT_LB": "59430", "YAGPC_SSME_K104": "104.436"}}
PHASES = ["IPL", "UPLINK", "IMU", "COUNT", "TERMINAL", "ASCENT", "OMS2", "OPS2", "ORBIT", "DEORBIT", "ENTRY", "LAND"]

# EVERY DISPLAY UNIT THAT EXISTS IS POWERED BEFORE THE COMPUTER IS IPLED, as the checklists do (PASS User's Guide, Table 2-2:
# DEUs to STANDBY, then ON at least 30 s later, and the GPC IPL at least 2 minutes after the mass memories came on; the
# Malfunction Procedures' GPC IPL steps start from IDPs already on).  The computer polls every DEU it is assigned from
# the moment it runs, so a DEU left off, or not yet answering, is logged as an I/O ERROR CRTn (ledger #350).
IPL_LOAD = """
+0     gpc 1
+0     mode HALT
+0.02  idppower 1 on
{idp_power}"""
# ...AND THE COMPUTER IS NOT STARTED UNTIL EVERY UNIT HAS SAID IT IS UP.  The power commands only reach the display
# processes; on a loaded host (a Pi at rate 2 with four CRTs: load 7.7 on 4 cores) IDP3's power-on had not completed
# when the computer, running at twice real time, first polled it, and I/O ERROR CRT3 was logged at the IPL (ledger #362).
IPL_RUN = """
+0     script {panel}/examples/ipl-one-gpc.script gpc=1 crt=1 idp=1 kb=KB1
"""
# GPC MEMORY holds one NBAT table per memory configuration.  The vehicle is in OPS 0 (memory configuration 1) when
# this is done, and the table is read for the configuration being entered, so it is filled in twice, identically:
# for 1 (G1: the ascent, OPS 101 on) and for 9 (G9: this OPS 9).
IPL_MC1 = """
+11    keys ITEM 1 + 1 EXEC
{nbat}
"""
IPL_MC9 = """
+8     keys ITEM 1 + 9 EXEC
{nbat}
"""
IPL_OPS9 = """
+21    keys OPS 9 0 1 PRO
# GSE POLL ENABLE: the launch data bus to the ground (DPS UTILITY, OPS 9)
+40    keys SPEC 1 PRO
+5     keys ITEM 5 0 EXEC
+10    keys SPEC 1 0 4 PRO
"""
NBAT_ITEMS = ["2 + 1", "3 + 0", "4 + 0", "5 + 0", "7 + 1", "8 + 1", "9 + 1",
              "1 0 + 1", "1 1 + 1", "1 2 + 1", "1 8 + 1", "1 9 + 1"]

IMU_OPER = """
+1     keys ITEM 1 3 EXEC
+3     keys ITEM 1 4 EXEC
+3     keys ITEM 1 5 EXEC
"""
IMU_ATTDET = """
+1     keys ITEM 1 6 EXEC
+3     keys ITEM 1 7 EXEC
+3     keys ITEM 1 8 EXEC
+5     keys ITEM 1 9 EXEC
"""
IMU_GYROCOMP = """
+1     keys ITEM 1 6 EXEC
+3     keys ITEM 1 7 EXEC
+3     keys ITEM 1 8 EXEC
+3     keys ITEM 2 4 EXEC
"""
OMS2_SETUP = """
# STS-134 Ascent Checklist (ASC/134/FIN) 3-3..3-7: MAJOR MODE CHANGE, OMS 2 BURN SETUP
+1     dap c3 auto
+1     omseng left arm/press
+1     omseng right arm/press
+5     keys OPS 1 0 5 PRO
+20    keys ITEM 6 + 0 . 4 - 5 . 7 + 5 . 7 EXEC
+5     keys ITEM 2 2 EXEC
+5     keys ITEM 2 3 EXEC
+10    keys ITEM 2 7 EXEC
"""
# STS-134 Ascent Checklist (ASC/134/FIN) 5-2, after the post-burn checks:
# MAJOR MODE CHANGE, "CRT1 GNC, OPS 106 PRO".
OPS106 = """
+1     keys OPS 1 0 6 PRO
"""
# STS-134 Post Insertion (PI/134/FIN) 1-2, CONFIG GPCs FOR OPS 2, step 4
# TRANSITION TO GNC OPS 2, the SINGLE G2 column: GNC 0 GPC MEMORY,
# CONFIG - ITEM 1 +2 EXEC, "Modify MC 2 per table" -- GPC 10000; STR 1-4
# to GPC 1; PL 1/2 0; CRT 1,2,4 to 1, CRT 3 0; L 1,2 0; MM 1,2 to 1 -- then
# GNC, OPS 201 PRO, whose base page is GNC UNIV PTG.  Steps 1-3 (freeze-
# drying a second GPC) and the BFC CRT switch steps belong to the
# redundant set and the BFS, which a one-GPC vehicle has not got.  GPC
# MEMORY's items 2-6 are the GPCs, 7-19 the buses: STR 1-4, PL 1/2, CRT
# 1-4, L 1-2, MM 1-2 (CD0001.dfg, CZ2V_STRNG_MC 1-13).
OPS201_ITEMS = ["2 + 1", "3 + 0", "4 + 0", "5 + 0", "6 + 0",
                "7 + 1", "8 + 1", "9 + 1", "1 0 + 1", "1 1 + 0",
                "1 2 + 1", "1 3 + 1", "1 4 + 0", "1 5 + 1",
                "1 6 + 0", "1 7 + 0", "1 8 + 1", "1 9 + 1"]
OPS201 = ("+1     keys SPEC 0 PRO\n"
          "+5     keys ITEM 1 + 2 EXEC\n"
          + "".join("+8     keys ITEM %s EXEC\n" % i for i in OPS201_ITEMS)
          + "+10    keys OPS 2 0 1 PRO\n"
          "wait crt 1 title 2011/ timeout 600\n"
          "+5     subtitle\n")

# THE OPS 3 TRANSITION for a single G3: the OPS 201 single-G2 GPC MEMORY
# table with memory configuration 3 (Entry Checklist ENT/ALL/GEN H deorbit
# prep; the bus items are the same strings).
OPS301 = ("+1     keys SPEC 0 PRO\n"
          "+5     keys ITEM 1 + 3 EXEC\n"
          + "".join("+8     keys ITEM %s EXEC\n" % i for i in OPS201_ITEMS)
          + "+10    keys OPS 3 0 1 PRO\n"
          "wait crt 1 title 3011/ timeout 900\n"
          "+5     subtitle\n")
# ENT/ALL/GEN H 3-9..3-10: TIG-25 "GNC, OPS 302 PRO"; TIG-20 "MNVR - ITEM 27
# EXEC"; 3-25 "TIG-:15 EXEC".  The two-engine trims are 3-8's "L,R - ITEM 6
# +0.0 -5.7 +5.7 EXEC".
# --g3-from-mm ONLY: DPS UTILITY ITEM 49 turns the G3 archive retrieve off,
# so OPS 3 loads G3 from mass memory.  A WORKAROUND for captures made before
# yaGPC2 c87bce8b6 (ledger #283), whose archive was "stored" empty at launch
# and would be retrieved over G3.  Never the default: a flight launched on a
# fixed emulator retrieves G3 from upper memory, as the real one did.
G3_FROM_MM = ("+1     keys SPEC 1 PRO\n"
              "+8     keys ITEM 4 9 EXEC\n"
              "+8     keys RESUME\n")
# GPS INCORPORATE: SPEC 50, NAV GPS item 44 (FORCE), back to the display it
# came from -- Deorbit Prep at the targets ("G50,B50 GPS, INCORPORATE") and
# the Entry Checklist at V = 7K (ENT/134/FIN FS 3-34).  Legal only with the
# mission I-load CGNS_GPS_LOCKOUT >= 3 (tools/sites/sts134-gps-lockout.json,
# on the ksc4 volume); a generic tape rejects it as an ILLEGAL ENTRY.
GPS_INCORPORATE = ("+1     keys SPEC 5 0 PRO\n"
                   "+8     keys ITEM 4 4 EXEC\n"
                   "+8     keys RESUME\n")
# DEVELOPMENT ONLY, with --incorporate-at-land: SPEC 55 ITEM 38, METERING
# OVERRIDE (a toggle; legal in MM 301-603, GKAGPS.hal CASE_10).  A capture
# resumed in TAEM can carry a nav error of 30,000 ft; incorporated, PASS meters
# it into the guidance state at ~130 ft/s and in MM 305 keeps metering until
# the relative velocity is below 200 ft/s -- past touchdown -- so guidance
# flies 7-16 kft off.  A flight that incorporates at the checklist's points
# never builds that error and never needs this.
METERING_OVERRIDE = ("+1     keys SPEC 5 5 PRO\n"
                     "+3     keys ITEM 3 8 EXEC\n"
                     "+3     keys RESUME\n")
# G51 SEL ATMOSPHERE (ENT/134/FIN FS 3-7): the drag-altitude measurement's density model, one of three
# (CGNV_ATM_INDEX = item - 22 here; GKMRMS CASE15).  Inclination <= 50: item 22.  Above 50: by month and
# the hemisphere/pass, the table below; STS-134 (51.6 deg) lands on a northern descending pass.
# KTTS (the Shuttle Landing Facility) METARs bracketing the 152/06:34:50 GMT touchdown: 010600Z and 010700Z both A3001
# (SLP 1016.2 / 1016.1 mb), as supplied by the owner 2026-10-30.  STS-134 specific.
ALTIMETER_INHG = ["3", "0", ".", "0", "1"]
ATM_ITEM_N_DESC = [23, 23, 23, 23, 22, 24, 24, 24, 22, 23, 23, 23]    # Jan .. Dec
def atmosphere_item(gmt_s):
    day = int(gmt_s // 86400.0)                       # day of the (non-leap) year, 0 = Jan 1
    ends = [31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334, 365]
    month = next(i for i, e in enumerate(ends) if day < e)
    return ATM_ITEM_N_DESC[month]

# V = 7K, ENT/134/FIN FS 3-34: "ADTA PROBES - DEPLOY (HEAT)"; and ADTA to
# G&C AUT (SPEC 50 ITEM 28, the checklist's "ADTA AUT 28"), so PASS takes the
# probes' air data into guidance and control once V < 2500 ft/s ("M = 2.0
# Ensure ADTA to G&C") instead of its drag-derived estimate.
#
# AND NAV'S ADTA H TO AUTO, SPEC 50 ITEM 25.  The Entry Flight Procedures Handbook (JSC-11542 Rev E, 'ADTA to AUTO for G&C and
# NAV', M <= 3.5): "Incorporate ADTA-H (SPEC 50, Item 25) and ADTA-G&C (Item 28)... ADTA-H and ADTA to G&C come up in INHIBIT...
# MCC has the crew put ADTA-H and ADTA to G&C into AUTO before Mach 2.5, allowing barometric altitude to update the NAV...
# In any case, ADTA data do not update NAV or GNC until Mach 2.5.  DRAG-H will continue to update NAV until Mach 2.5."  (Items
# 19/22/25/42 are AUT, 20/23/26/43 INH, 21/24/27/44 FOR.)  With ADTA H left INHIBIT, baro altitude is only displayed, drag stops
# at the I-loaded 85,200 ft, and below Mach 2.5 NOTHING counts as processed: PASS raises NAV EDIT ALT after 7 passes (ledger
# #354) on every landing this driver flew.  FLY_ADTA_H_INH=1 leaves it inhibited, as the drivers did before 2026-11-21.
_ADTA_H_AUT = "" if os.environ.get("FLY_ADTA_H_INH") else "+8     keys ITEM 2 5 EXEC\n"
# FLY_ADTA_DELAY=S (default 0): seconds between the probes' DEPLOY and the SPEC 50 keys.  OI-30's PASS ended an RTLS with ADTA H still
# INHIBIT (OI-34's took ITEM 25 three seconds after the switches); the probes need time to come out.
AIR_DATA = ("+1     switch adp_l DEPLOY\n"
            "+1     switch adp_r DEPLOY\n"
            "+%g     keys SPEC 5 0 PRO\n" % (1 + float(os.environ.get("FLY_ADTA_DELAY", "0")))
            + _ADTA_H_AUT +
            "+8     keys ITEM 2 8 EXEC\n"
            "+8     keys RESUME\n")
# THE RTLS RUNWAY: SPEC 50 ITEM 4 selects the landing area's secondary runway
# (ITEM 3 the primary; mutually exclusive), legal in OPS 1, 3 and 6 -- after
# an RTLS's powered pitchdown the runway can still change, only the MECO
# targets no longer follow (DPS Dictionary, SPEC 50 HORIZ SIT).  Area 1 is
# KSC: primary KSC 15, secondary KSC 33 (tools/sites/ksc.json).  Keyed once
# OPS 6 is up -- at once after the ABORT pb, OPS 6 sharing OPS 1's memory
# configuration (G16) -- and back to RTLS TRAJ with RESUME.
RTLS_RW_SEC = ("+10    keys SPEC 5 0 PRO\n"
               "+8     keys ITEM 4 EXEC\n"
               "+8     keys RESUME\n")
OPS302 = "+1     keys OPS 3 0 2 PRO\n"
DEORB_MNVR = ("+1     dap c3 auto\n+1     omseng left arm/press\n"
              "+1     omseng right arm/press\n+5     keys ITEM 2 7 EXEC\n")
ENTRY_OPS304 = "+1     keys OPS 3 0 4 PRO\nwait crt 1 title 3041/ timeout 120\n"
# A TAL's post-MECO OPS 3, keyed at once after ET SEP: entry is close (the
# stack tumbled at ~220 kft, 4-5 min after ET SEP, still in MM 104).  From MM
# 104 in a TAL, OPS 3 0 1 PRO comes up straight in MM 304 (ENTRY TRAJ); the
# OPS 301 GPC MEMORY table first (19 ITEMs, 2.5 min) left OPS 3 0 4 PRO
# rejected on the 1041 GPC MEMORY page (2026-10-10).  G3 from mass memory
# (G3_FROM_MM, below): the upper-memory G3 archive was stored from the volume
# the run's capture was taken on, and a TAL needs the volume's G3 runway table.
TAL_OPS3 = "+1     keys OPS 3 0 1 PRO\nwait crt 1 title 3041/ timeout 180\n"

# A TAL's runway height, for vehdyn's ground (YAGPC_GROUND_ALT_FT, read once
# at start-up; unset is KSC SLF's 8.3 ft, which RTLS and ATO keep).  The flown
# #PCGN13R, tools/sites/sts134-abort-iloads.json (G16 and G3 agree): area N is
# runway slots 2N-1 (primary) and 2N; CGNS_RUNWAY_ALT is ft above PASS's
# ellipsoid (a 20925646.3 ft, f 1/298.3 -- vehdyn's geodetic_h_ft too), DELH
# the MSL above it.  The primary runway's height (the other end's in comment):
#   BEN area 2, slot 3 BEN36 1449 (slot 4 BEN18 1494), DELH 64 -> 1385 ft MSL
#   MRN area 3, slot 5 MRN20  326 (slot 6 MRN02  341), DELH 57 ->  269 ft MSL
#   ZZA area 4, slot 7 ZZA30  927 (slot 8 ZZA12  899), DELH 65 ->  862 ft MSL
# (areas 12-14, slots 23-28, repeat them).  PASS flies CGNS_TAL_PRIME_AREA:
# the tape's 2 (Ben Guerir); flown 4 (Zaragoza, DASS_G3 patch summary 0002 ->
# 0004), which sts134-abort-iloads.json puts in both copies (G16, G3) on -full2.
# THE LANDING SITE of an entry flown from orbit (FLY_LANDING_SITE=edw): KSC's runways are PASS's default.  Edwards (tools/sites/edw.json,
# written into the volume by oi30_iloads --sites ksc,edw, and on OI-34's tape as the flown #PCGN13R): area 45 = slots 89 (EDW 22, the
# primary) and 90 (EDW 04); the crew selects the area on SPEC 50 ITEM 41 (the HORIZ SIT page's site entry).  Runway height above the
# ellipsoid, ft, from the navaids file.
LAND_SITES = {"edw": dict(area=45, slot=89, alt=2281.9)}


def land_site():
    s = os.environ.get("FLY_LANDING_SITE", "").strip().lower()
    return LAND_SITES.get(s) if s else None


TAL_SITES = {"BEN": 1449.0, "MRN": 326.0, "ZZA": 927.0}
TAL_DEFAULT = "ZZA"

# AN ATO's OMS BURNS, on PASS's own ATO targets (sts134-abort-iloads.json,
# #PCGGD01 as flown): OMS 1 at CGGS_ATO_OMS1_REL_TIG, about 102 s after MECO,
# for CGGS_ATO_OMS1_TARGET_ALT 104 n.mi.; OMS 2 at CGGS_ATO_OMS2_REL_TIG with
# its own target.  A low ATO MECO is underspeed by design (57 x -106 n.mi. on
# -full2 with ME2 out at +330 s) and the two burns make the orbit; without
# them the vehicle re-enters within the orbit.  MM 104 comes up at ET SEP and
# MM 105 is keyed for OMS 2 (ASC/134 3-3).  The crew's minimum: DAP AUTO, the
# two-engine trims, LOAD, TIMER, MNVR, then EXEC when the display's TIG comes
# (read off CRT 1, as the crew read it).
ATO_OMS1 = """
wait crt 1 title 1041/ timeout 120
+1     dap c3 auto
+1     omseng left arm/press
+1     omseng right arm/press
+5     keys ITEM 6 + 0 . 4 - 5 . 7 + 5 . 7 EXEC
+5     keys ITEM 2 2 EXEC
+5     keys ITEM 2 3 EXEC
+5     keys ITEM 2 7 EXEC
"""
# OMS 2 on PASS's own ATO targets too: MM 105 after an ATO comes up with
# GH6_OMS2_ATO's I-loaded HT 104, THETA T 400 (from the launch site: one
# revolution plus 40 deg) and TIG.  The keys wait 20 s after the page, as the
# nominal OMS 2 setup's do: keyed 5 s after it, the trims and LOAD were
# refused (ILLEGAL ENTRY; abort8-ato, 2026-10-10) -- the GKPMNV item checks
# refuse targeting items while the maneuver display is initialising.  LOAD's
# solution takes about 12 s to show (delta-V TOT).
ATO_OMS2 = """
+1     dap c3 auto
+1     omseng left arm/press
+1     omseng right arm/press
+5     keys OPS 1 0 5 PRO
wait crt 1 title 1051/ timeout 120
+20    keys ITEM 6 + 0 . 4 - 5 . 7 + 5 . 7 EXEC
+5     keys ITEM 2 2 EXEC
"""
ATO_OMS2_MNVR = """
+1     keys ITEM 2 3 EXEC
+5     keys ITEM 2 7 EXEC
"""
# a MNVR EXEC display's TIG, MET DDD/HH:MM:SS.S: the line under " 10 TIG",
# the day's leading blanks drawn as underscores ("__0/00:11:37.8")
TIG_RE = re.compile(r"\bTIG\b[^/:]*?([0-9_]+)/(\d+):(\d+):(\d+(?:\.\d*)?)")


def icrnl_on():
    """Turn CR->NL translation back on for the terminal on stdin, if it has
    been left off (raw mode, `stty -icrnl`): Enter then echoes "^M" and a
    line never completes, so a held start could not be ended from the
    keyboard (owner, 2026-10-13).  Nothing else of the terminal is touched."""
    try:
        import termios
        fd = sys.stdin.fileno()
        attr = termios.tcgetattr(fd)
        if not attr[0] & termios.ICRNL:
            attr[0] |= termios.ICRNL
            termios.tcsetattr(fd, termios.TCSANOW, attr)
            print("terminal: Enter was not being translated (^M); turned it back on", flush=True)
    except Exception:
        pass


def keys_signed(x, fmt):
    """A number as DEORB MNVR keystrokes: its sign, then digit by digit."""
    t = fmt % abs(x)
    return ("- " if x < 0 else "+ ") + " ".join(t)


# ONE SCRIPT AT A TIME ON THE PANEL.  The panel stops a script that is playing
# when another is played (panelO6.py), and the driver has threads that play
# scripts of their own (RADAR OUTPUT LOW, the C&W acknowledgements) beside the
# flight's.  One that landed in the middle of a THC pulse train dropped its last
# pulses and the driver, waiting for their last line, stopped the run at
# GMT 138/10:05 (owner's overnight run, 2026-10-14: "'+1.0 thc aft -x 0.30'
# never appeared").  So a play and the wait for its end are made under this
# lock, and each thread keeps its own idea of where in the log its script began.
PANEL_LOCK = threading.RLock()
_PLAYED = threading.local()




# ADTA-ONLY LANDINGS NEED THE RIGHT ALTIMETER SETTING.  Where a runway has MLS, PASS's height near the ground is corrected by it; where it has none
# (the ECAL sites: TACAN at most) the autoland flies on the barometric height HPC = HPU - BARO(setting), and that is only right when the setting makes
# it agree with the true height at the field.  The simulator's air-data chain reads PASS's height ~300 ft low at the default 29.92 inHg, so with
# no MLS the flare starts ~300 ft early and the Orbiter floats and stalls (ECAL: 0 of 8 at 29.92; at 30.14-30.17: 191-207 kt, 3-5 ft/s at
# Cherry Point, Oceana, Gabreski, Cape Cod, Pease).  This is what a crew does with HORIZ SIT ITEM 9 "ALTM" from the field's reported setting.
ALTM_NO_MLS = "30.16"      # RETIRED (an empirical fudge for a model error, see ALTM_QNH); kept so old notes still resolve

# THE FIELD'S ALTIMETER SETTING IS THE ATMOSPHERE'S QNH.  PASS's pressure altitude is referenced to the standard atmosphere (29.92 inHg), but
# the simulator's air is src/vehdyn.c's Patrick table, a warm high-pressure subtropical column with 1017.015 mb = 30.032 inHg at sea level,
# so at 29.92 PASS's height reads ~103 ft low at sea level, ~134 ft low at Zaragoza's 862 ft and ~208 ft low at 3,000 ft.  What a crew
# does about that is key the field's reported altimeter setting (HORIZ SIT ITEM 9 "ALTM"), here the table's own sea-level pressure; the
# residual (the column is warmer than standard) is -0 ft at sea level, -31 ft at 862 ft MSL, -10 ft at 300 ft (ledger #386).  With the
# 1976 standard (YAGPC_VEHDYN_ATMOS=us1976) the setting is the default 29.92 and nothing is keyed.  Replaces the 30.16 fudge, which
# over-corrected by ~100 ft and applied only to runways without an MLS.
ALTM_QNH = "30.03"


def site_has_mls(slots, navaids=None):
    """True when the navaids file has an MLS line for any of these runway slots ('mls N SLOT ...')."""
    path = navaids or os.environ.get("YAGPC_NAVAIDS") or ""
    try:
        for l in open(os.path.expanduser(path)):
            q = l.split()
            if len(q) > 2 and q[0] == "mls" and int(q[2]) in slots:
                return True
    except (OSError, ValueError):
        return True            # the file cannot be read: do not change the setting on a guess
    return False


def nap(flight, sim_s):
    """flight.nap(sim_s): sleep that many VEHICLE seconds at the rate the simulator runs now
    (a stand-in object without a truth feed falls back to the launch rate)."""
    f = getattr(flight, "nap", None)
    if f is not None:
        return f(sim_s)
    time.sleep(sim_s / max(float(getattr(getattr(flight, "a", None), "rate", 1.0) or 1.0), 1.0))


def strays_on_base(base):
    """(pid, command) of every process started with this run's --port-base and no other: the windows and servers of a simulation.  A
    simulatePASS in the list is a live run; without one, whatever is listed is left over (ledger #420: a first launch that gave up
    before its windows were up left portview and four more on the base for 90 minutes, 12 cores, and slowed the owner's next run to
    1.5x).  Empty where ps is not available (Windows)."""
    import subprocess
    try:
        out = subprocess.run(["ps", "-eo", "pid,args"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    pat = re.compile(r"--port-base[ =]%d(\s|$)" % int(base))
    # NEVER this process or anything above it: the wizard, the shell that launched it and portbase.py all carry the same --port-base
    parents = {}
    rows = []
    try:
        pp = subprocess.run(["ps", "-eo", "pid,ppid"], capture_output=True, text=True, timeout=10).stdout
        for line in pp.splitlines()[1:]:
            f = line.split()
            if len(f) >= 2 and f[0].isdigit() and f[1].isdigit():
                parents[int(f[0])] = int(f[1])
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    mine = set()
    q = os.getpid()
    while q and q not in mine:
        mine.add(q)
        q = parents.get(q, 0)
    found = []
    for line in out.splitlines()[1:]:
        pid, _, args = line.strip().partition(" ")
        # NOR the speedbrake lever and the pedals that the wizard running this very run started with it (landing_controls.py; ledger #427:
        # the sweep ended them, so no RTLS/TAL/ECAL showed them): those two, as a child of one of this process's ancestors.  A left-over
        # from an earlier run is an orphan, not that.
        if (pid.isdigit() and int(pid) not in mine and pat.search(args)
                and not (parents.get(int(pid), 0) in mine and re.search(r"(sbtc|pedals)\.py", args))
                and not re.search(r"flightwizard|examples/flights|portbase|fly_\w+\.py|rndz_manual", args)):
            found.append((int(pid), args.strip()))
    return found


def sweep_base(base, say=print, grace=15.0):
    """End what is left on this base when no simulatePASS owns it: a polite TERM, then KILL after `grace` s.  Only processes carrying
    exactly this --port-base are touched."""
    left = strays_on_base(base)
    if not left or any("simulatePASS" in a for _, a in left):
        return 0
    say("fly: %d process(es) left on port base %d by an earlier run (%s) -- ending them"
        % (len(left), base, ", ".join(next((w.rsplit("/", 1)[-1] for w in a.split() if w.endswith(".py")), a.split()[0]) for _, a in left[:6])))
    for pid, _ in left:
        try:
            os.kill(pid, 15)
        except OSError:
            pass
    end = time.time() + grace
    while time.time() < end and strays_on_base(base):
        time.sleep(0.5)
    for pid, _ in strays_on_base(base):
        try:
            os.kill(pid, 9)
        except OSError:
            pass
    return len(left)


class Flight:
    @property
    def played_at(self):
        return getattr(_PLAYED, "at", 0)

    @played_at.setter
    def played_at(self, v):
        _PLAYED.at = v

    def __init__(self, a):
        self.a = a
        self.base = a.port_base
        self.log = os.path.join(a.logs, "logs", "yaGPC2.log")

    def say(self, text):
        print("fly_sts134: %s" % text, flush=True)

    # --- the vehicle ----------------------------------------------------
    def start(self, resume=None):
        fenv = {k: (os.path.join(HERE, v) if k == "YAGPC_VEHDYN_SOUNDING" and not os.path.isabs(v) else v)
                for k, v in FL["env"].items()}
        env = dict(os.environ, YAGPC_MDM_DEVICES="1", YAGPC_VEHDYN="1", YAGPC_VEHDYN_PAD="1",
                   YAGPC_VEHDYN_ORBITER_KG=str(FL["orbiter_kg"]),
                   YAGPC_RNP="%d,%d" % tuple(FL["rnp"]), YAGPC_VEHDYN_STATELOG=os.environ.get("FLY_STATELOG", "5"),
                   PYTHONUNBUFFERED="1", **fenv)
        if getattr(self.a, "no_mls", False) or os.environ.get("FLY_NO_MLS"):
            src = env.get("YAGPC_NAVAIDS")
            if src and os.path.exists(os.path.expanduser(src)):
                dst = os.path.join(self.a.logs, "navaids-no-mls.txt")
                os.makedirs(self.a.logs, exist_ok=True)
                kept = [l for l in open(os.path.expanduser(src)) if not l.startswith("mls ")]
                open(dst, "w").writelines(kept)
                env["YAGPC_NAVAIDS"] = dst
                self.say("no MLS: %d MLS beacon line(s) removed from %s" % (sum(1 for l in open(os.path.expanduser(src)) if l.startswith("mls ")), src))
        if os.environ.get("FLY_CREW_PITCH"):
            # the crew's pitch loop reads alpha from vehdyn's entry log; at the default 5 s its attitude estimate drifts and the
            # preflare porpoises in some runs (needs the vehdyn with YAGPC_ENTRY_LOG_S; older binaries ignore it)
            env.setdefault("YAGPC_ENTRY_LOG_S", "0.5")
        if getattr(self.a, "abort", None) == "ATO":
            env["NSTS_ANNOUNCE_ROWS"] = "all"     # the MNVR pages' TIG, for EXEC
        cmd = [sys.executable, "-u", os.path.join(PANEL, "simulatePASS.py"), "--gpcs", "1",
               "--crts", str(self.a.crts), "--tape", self.a.tape, "--no-wait-user", "--size", str(getattr(self.a, "size", 384)),
               "--port-base", str(self.base), "--logs", os.path.join(self.a.logs, "logs"),
               "--snapshot-dir", self.a.logs, "--duration",
               str(getattr(self.a, "duration", None) or os.environ.get("FLY_DURATION", "20000")),
               ]
        if getattr(self.a, "input", None) != "none":     # none: no RHC/THC window at all (IPL and the pad need no hand controller)
            cmd += ["--rhc", "lh", "--input", "virtual"]
        cmd += ["--snapshot-resume", resume] if resume else ["--date-time-epoch", EPOCH]
        if self.a.rate != 1.0:                   # simulated seconds per wall second
            cmd += ["--rt-factor", "%g" % self.a.rate]
        if not self.a.portview:                  # the out-the-window views: opt in
            cmd += ["--no-portview"]
        elif self.a.portview_views:              # which windows (portview's default: front)
            cmd += ["--portview-views", self.a.portview_views]
        if self.a.portview and getattr(self.a, "portview_textures", None):
            cmd += ["--portview-textures", self.a.portview_textures]
        if self.a.portview and getattr(self.a, "portview_site", None):
            cmd += ["--portview-site", self.a.portview_site]
        if self.a.portview and getattr(self.a, "portview_pad", None):
            cmd += ["--portview-pad", self.a.portview_pad]
        for opt in ("station", "input", "hc_keys"):     # the crew station and its hand controllers, as the other drivers
            if getattr(self.a, opt, None) and getattr(self.a, opt) != "none":
                cmd += ["--" + opt.replace("_", "-"), getattr(self.a, opt)]
        if self.a.hold_start:                    # windows up, the vehicle held
            cmd += ["--hold-start"]
        if self.a.layout:                        # the windows where this file says
            cmd += ["--layout", os.path.abspath(os.path.expanduser(self.a.layout))]
        if os.environ.get("FLY_YAGPC"):          # another build, for bisecting
            cmd += ["--yagpc", os.environ["FLY_YAGPC"]]
        if os.environ.get("FLY_YAGPC_EXTRA"):    # extra yaGPC2 options, e.g. "--watch 6f89 --watch-log" (log: WATCHPOINT lines in yaGPC2.log)
            cmd += ["--yagpc-extra", os.environ["FLY_YAGPC_EXTRA"]]
        os.makedirs(self.a.logs, exist_ok=True)
        # a fresh output file, so that an earlier run's lines are never taken
        # for this one's (a run still up on the port refuses to start)
        outp = os.path.join(self.a.logs, "simulatePASS.out")
        if os.path.exists(outp):
            os.replace(outp, outp + ".%d" % int(time.time()))
        self.out = open(outp, "w", encoding="utf-8")
        sweep_base(self.base, self.say)         # windows left by an earlier run that died at its start
        self.proc = subprocess.Popen(cmd, env=env, stdout=self.out, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, cwd=PANEL)
        self.leave_nothing_running()
        self.wait_file(outp, "session commands on port", 420)      # portview's views alone can take 120 s to open without a GPU, then the windows 75 s more
        if self.a.hold_start:
            # simulatePASS has every window up and the vehicle not started:
            # arrange them, then Enter here sends the session command 'go'
            self.wait_file(outp, "HELD:", 300)
            if os.environ.get("FLY_HOLD_EXTERNAL"):
                # flightwizard2.py: its Run button (or Start in the Manager) sends 'go'; nobody reads this driver's terminal
                self.say("HELD: every window is up and nothing is moving.  Arrange the windows, then press Run "
                         "(or Start in the Manager) to start the vehicle.")
                self.wait_file(outp, "released: the vehicle is running", 7 * 86400)
            else:
                self.say("HELD: every window is up and nothing is moving.  Arrange the windows, "
                         "then press Enter here to start the vehicle.")
                if sys.stdin is not None and sys.stdin.isatty():
                    icrnl_on()
                    sys.stdin.readline()
                crewscript.send_session("go", self.base)
            self.say("go: the vehicle starts")
        time.sleep(5)

    def leave_nothing_running(self):
        """When this driver exits with its simulation still up -- an error,
        Ctrl-C, a terminate signal -- the simulation is asked to quit, which
        closes every program it started.  Left behind, they sat on the port
        base: a fresh run beside a stray manager hung at OPS 101 (gpc-causes
        #295), and on Windows taskkill /T /F on the driver left all 30 of a
        run's processes up (Win11-native, 2026-10-10).  A hard kill gives no
        chance to do this; simulatePASS then refuses a start beside the
        strays, naming them."""
        import atexit
        import signal

        def quit_sim():
            p = getattr(self, "proc", None)
            if getattr(self, "quit_sent", False):
                return                          # run() asked already: one quit, not two
            if p is not None and p.poll() is None:
                try:
                    crewscript.send_session("quit", self.base)
                    print("fly: the simulation was still running; asked it to quit", flush=True)
                except OSError:
                    pass
                try:                            # its windows still starting when it quit can outlive it
                    p.wait(timeout=60)
                    time.sleep(5)
                    sweep_base(self.base, lambda m: print(m, flush=True))
                except Exception:
                    pass

        atexit.register(quit_sim)
        for name in ("SIGTERM", "SIGBREAK", "SIGHUP"):
            sig = getattr(signal, name, None)
            if sig is not None:
                try:
                    signal.signal(sig, lambda *_a: sys.exit(1))    # so atexit runs
                except (ValueError, OSError):
                    pass

    def sim_paused(self):
        """True while the owner has the simulation held (the Manager's rate 0: simulatePASS.out's last 'session command: rate X' is 0).  A held
        simulation sends no truth and plays no script, which is not a hung one: the waits must not count that time (2026-12-18: the owner paused
        to arrange his windows, and after five minutes the driver gave up and ended the run)."""
        try:
            with open(os.path.join(self.a.logs, "simulatePASS.out"), errors="replace") as fh:
                last = re.findall(r"session command: rate\s+(\S+)", fh.read())
        except OSError:
            return False
        try:
            return bool(last) and float(last[-1]) == 0.0
        except ValueError:
            return False

    def check_sim(self):
        """Stop if simulatePASS.py has gone -- ended from the Manager, closed, or crashed -- rather than wait on a feed that
        will never come (the waits below otherwise ran on for minutes, or for good, after the owner ended a run: 2026-11-16)."""
        if getattr(self, "proc", None) is not None and self.proc.poll() is not None:
            # and why, in its own words: "has exited" alone sent the owner
            # looking (a missing --layout file, 2026-10-09)
            outp = os.path.join(self.a.logs, "simulatePASS.out")
            why = ""
            try:
                lines = [l.strip() for l in open(outp, errors="replace") if l.strip()]
                why = (": " + lines[-1]) if lines else ""
            except OSError:
                pass
            raise SystemExit("fly_sts134: simulatePASS.py has exited%s (%s)" % (why, outp))

    def wait_file(self, path, text, timeout, after=0):
        """text in path, looking only past byte offset after.  The timeout is for a simulation at real time: a slowed one
        (--rate below 1) is given proportionally longer."""
        timeout *= max(1.0, 1.0 / max(float(getattr(self.a, "rate", 1.0) or 1.0), 1e-3))
        end = time.time() + timeout
        last = time.time()
        while time.time() < end:
            self.check_sim()
            if self.sim_paused():               # a held simulation plays nothing: do not count the time
                end += time.time() - last
            last = time.time()
            try:
                with open(path, "rb") as fh:
                    fh.seek(after)
                    if text in fh.read().decode("utf-8", "replace"):
                        return True
            except OSError:
                pass
            time.sleep(2)
        raise SystemExit("fly_sts134: '%s' never appeared in %s" % (text, path))

    def panel_size(self):
        try:
            return os.path.getsize(os.path.join(self.a.logs, "logs", "panel.log"))
        except OSError:
            return 0

    def play(self, text, name):
        # WHERE THE PANEL LOG STOOD when this script was sent: its steps are
        # looked for only after it.  A script's last line can repeat an
        # earlier script's ("+5 subtitle" ends both OPS 201 and OPS 301), and
        # searching the whole log matched OPS 201's at once (2026-10-06).
        self.played_at = self.panel_size()
        path = os.path.join(self.a.logs, name + ".script")
        with open(path, "w") as fh:
            fh.write(text.lstrip())
        crewscript.send_control("play %s" % path, self.base)
        self.say("crew: %s" % name)
        self.wait_file(os.path.join(self.a.logs, "logs", "panel.log"),
                       "script command: play %s" % path, 60, after=self.played_at)

    def play_nowait(self, text, name):
        """play() without waiting for the panel to acknowledge: for a command that must not hold the loop up (the crew's
        flare loop wants every sim second; play's wait costs two wall seconds, six sim seconds at 3x)."""
        self.played_at = self.panel_size()
        path = os.path.join(self.a.logs, name + ".script")
        with open(path, "w") as fh:
            fh.write(text.lstrip())
        crewscript.send_control("play %s" % path, self.base)
        self.say("crew: %s" % name)

    def script_done(self, name, timeout):
        path = os.path.join(self.a.logs, name + ".script")
        n = sum(1 for l in open(path) if l.strip() and not l.lstrip().startswith("#"))
        # the panel logs every step; done when its last line has been logged
        last = [l for l in open(path) if l.strip() and not l.lstrip().startswith("#")][-1].strip()
        self.wait_file(os.path.join(self.a.logs, "logs", "panel.log"), last, timeout,
                       after=getattr(self, "played_at", 0))
        # ...but a step is logged when it STARTS: a `keys` line is still being
        # typed (about 0.35 s a key), and a script played meanwhile stops this
        # one (panelO6.py 5571), which drops its last keys without a word.
        # Mac-portview found [10A] SPEC 21 ITEM 7 EXEC losing its "7 EXEC",
        # and ITEM 7 toggles, so [10B] then DESELECTED IMU 1; dock5 lost the
        # end of a DAP-button script, and dock4-dock10 the last pulses of THC
        # trains (2026-10-09).  Done is "script complete" (crewscript.py
        # 1516), which a stopped player never logs.
        self.wait_file(os.path.join(self.a.logs, "logs", "panel.log"), "script complete", timeout,
                       after=getattr(self, "played_at", 0))
        return n

    def truth(self):
        # the feed goes quiet while the GPC is off its buses -- an OPS
        # transition reloading from mass memory takes tens of seconds
        tries = 0
        while tries < 100:
            self.check_sim()
            tr = groundstation.truth_state(self.base, timeout=3.0)
            if tr:
                return tr
            if self.sim_paused():
                tries = 0                       # held by the owner: wait as long as it takes
                time.sleep(1.0)
            else:
                tries += 1
        raise SystemExit("fly_sts134: no truth state for five minutes")

    def wait_gmt(self, gmt):
        # The sleep is WALL seconds and the gap is SIM seconds: half the gap in wall
        # seconds is 1.5 times the gap at rate 3, so each wait overshot by up to half
        # of what was left, and the deorbit's EXEC at TIG-15 s went in after TIG
        # (deorb-2, 2026-10-25: the burn never fired).  Divide by the rate.
        # The rate is the one running NOW: the Manager's speed buttons change it
        # mid-run (a 4x fast-forward through the count, 2026-11-16, left the
        # wait at the command-line rate; GO FOR AUTO SEQUENCE then went in at
        # T-10 s instead of T-31 s and the engines never started).
        while True:
            now = self.truth()["gmt"]
            if now >= gmt:
                return
            # Poll in short WALL slices, whatever the rate: the viewer may change
            # it at any moment, so a long sleep sized for the rate of the moment
            # can still be overrun by a later speed-up.  Near the target the
            # slice is a quarter second, a few sim seconds even at 10x.
            rate = max(1.0, self.live_rate())
            gap = gmt - now
            time.sleep(0.25 if gap < 120.0 else min(2.0, gap / (2.0 * rate)))

    def live_rate(self):
        """The simulation's rate as it is now (simulatePASS's rate file), 1 if unreadable."""
        try:
            with open(os.path.join(tempfile.gettempdir(), "simulatePASS-rate-%d" % self.base)) as fh:
                r = float(fh.read().strip())
            return r if math.isfinite(r) and r > 0 else 1.0
        except (OSError, ValueError):
            return 1.0

    def wait_sim(self, dt):
        t0 = self.truth()["t"]
        while self.truth()["t"] < t0 + dt:
            time.sleep(min(30.0, max(0.5, dt / 20.0)))

    def nap(self, sim_s):
        """Sleep SIM_S VEHICLE seconds at the rate the simulator is running NOW.

        The control loops used to sleep sim_s / a.rate wall seconds, and a.rate is the
        rate the run was LAUNCHED at: a run started at 1 and sped up from the manager
        (the owner's 3.5x, 2026-12-22) slept 10 wall seconds = 35 vehicle seconds
        between decisions, braked late on the R-bar, closed to 231 ft and drifted back
        to 600, 25 min late (ledger #416).  A paused simulation waits; the wall time of
        one nap is capped so that a loop can still look at its own limits."""
        t0 = self.truth()["t"]
        wall0 = time.monotonic()
        while self.truth()["t"] < t0 + sim_s and time.monotonic() - wall0 < max(120.0, 10.0 * sim_s):
            time.sleep(min(0.25, max(0.02, sim_s / 40.0)))

    def snapshot(self, name):
        target = os.path.join(self.a.logs, FL["name"] + "-" + name)
        # THE SAVE IS ONE UDP DATAGRAM to the session port: lost (or ignored while the simulator is busy at a batch's start,
        # six at once), it is never answered and the old single 180 s wait ended the run with "'{' never appeared in
        # .../vehicle.json" (rt1, rv1, rx1 on 2026-12-13).  So it is sent again, up to four times, 60 s apart.
        for attempt in range(4):
            crewscript.send_session("save %s" % target, self.base)
            try:
                self.wait_file(os.path.join(target, "vehicle.json"), "{", 60)
                break
            except SystemExit:
                if attempt == 3:
                    raise
                self.say("capture %s: no answer to the save command in 60 s, sending it again" % name)
        # the ground's deorbit targets are not in the vehicle: carry them with the capture, so that a start from this
        # snapshot, made anywhere, has them (fly_return.Return.start copies them back)
        tg = os.path.join(self.a.logs, "deorbit-targets.json")
        if os.path.isfile(tg):
            try:
                shutil.copy(tg, os.path.join(target, "deorbit-targets.json"))
            except OSError:
                pass
        self.say("captured %s" % target)

    def log_text(self):
        try:
            return open(self.log, errors="replace").read()
        except OSError:
            return ""

    def wait_idps_up(self, n, timeout=45.0):
        """Wait (wall seconds) until n display units have logged that they powered on from their stored formats, in
        any of the display processes' logs.  Only a safety wait: a cold-power-on run (no EEPROM image) never logs it,
        and the timeout then just ends the wait."""
        import glob
        t0 = time.time()
        while time.time() - t0 < timeout:
            up = 0
            for f in glob.glob(os.path.join(self.a.logs, "logs", "meds*.log")):
                try:
                    up += open(f, errors="replace").read().count("initialized from its stored critical formats")
                except OSError:
                    pass
            if up >= n:
                self.say("IPL: all %d display units up" % n)
                return True
            time.sleep(0.5)
        self.say("IPL: only some display units reported up after %.0f s; going on" % timeout)
        return False

    # --- the phases -------------------------------------------------------
    def ipl(self):
        nbat = "\n".join("+8     keys ITEM %s EXEC" % i for i in NBAT_ITEMS)
        self.say("IPL: loading the flight software")
        self.play(IPL_LOAD.format(panel=PANEL.replace(os.sep, "/"),
                                  idp_power="".join("+0.1   idppower %d on\n" % k for k in range(2, 5))),
                  "ipl-power")
        self.script_done("ipl-power", 60)
        self.wait_idps_up(4)
        self.play(IPL_RUN.format(panel=PANEL.replace(os.sep, "/")), "ipl-load")
        self.script_done("ipl-load", 900)
        self.say("GPC MEMORY: the NBAT for memory configuration 1 (G1, the ascent from OPS 101 on)")
        self.play(IPL_MC1.format(nbat=nbat), "ipl-nbat1")
        self.script_done("ipl-nbat1", 300)
        self.say("GPC MEMORY: the same NBAT for memory configuration 9 (G9, this OPS 9)")
        self.play(IPL_MC9.format(nbat=nbat), "ipl-nbat9")
        self.script_done("ipl-nbat9", 300)
        self.say("OPS 9, then GSE polling on")
        self.play(IPL_OPS9, "ipl-ops9")
        self.script_done("ipl-ops9", 300)
        self.wait_sim(10)

    def uplink(self):
        link = groundstation.Link(self.base)
        link.send_message(groundstation.two_stage(groundstation.OP_RNP, list(FL["rnp"])))
        self.say("ground: RNP epoch %d day %d (message 59)" % tuple(FL["rnp"]))
        time.sleep(3)
        subprocess.run([sys.executable, os.path.join(PANEL, "groundstation.py"), "--port-base",
                        str(self.base), "dolilu", os.path.join(HERE, FL["dolilu"])], check=True)
        self.wait_sim(10)

    def imu(self):
        if FL.get("timer_in_imu"):
            self.crt_timer_and_met()
            # the timer steps end on the major mode's own display; the IMU items below are keyed on SPEC 104 (IMU ALIGN), where IPL_OPS9 left the CRT
            self.play("+1     keys SPEC 1 0 4 PRO\n", "imu-spec104")
            self.script_done("imu-spec104", 60)
        self.play(IMU_OPER, "imu-oper")
        while self.log_text().count("IN OPERATE") < 3:
            time.sleep(5)
        self.wait_sim(10)
        self.play(IMU_ATTDET, "imu-attdet")
        self.wait_sim(300)                  # ATT DET: thermal stabilization 180 s and data
        self.play(IMU_GYROCOMP, "imu-gyrocomp")
        self.wait_sim(3000)                 # two positions, each ~3 min to stabilize + 10 min data
        self.say("gyrocompass alignment: the time it took on the ground (47 min) has passed")

    def crt_timer_and_met(self):
        """THE CRT COUNTDOWN TIMER AND THE MET ADJUST (SPEC 2 on the OPS 9 TIME display).  The ground does these hours before the count (the T-3:00 hold's
        CRT Countdown Timer Setup), so a flight with \"timer_in_imu\" does them at the start of the IMU phase, in the prelaunch scenarios, and its
        launch scenario finds them done (every mission's flight now has it: STS-117 first, then STS-134 and STS-81); a flight file without it does them in COUNT."""
        # LEDGER #377 (corrected 2026-12-17): the CRT timer was left out on OI-30 because every ascent restored from the COUNT capture with it
        # ended with ~200 arcsec of platform misalignment.  The timer was innocent: its steps (and the MET adjust) cost 20-35 s, and on this
        # tape OPS 101 PRO has to be keyed before about T-1161 s -- a no-timer run keyed 0.2 s later gave the same error (0.06 deg against 0.02 at
        # SRB separation, PASS attitude vs truth), and COUNT TO +-14 s changed nothing.  The flight file's "ops101_latest_s" is that limit with
        # margin; its clock start (make_sts117_flight.py COUNT_LEAD_S) puts the COUNT capture early enough for the uplink, the timer and
        # the MET adjust to finish before it.  FLY_NO_CRT_TIMER=1 still leaves the timer out.
        if not os.environ.get("FLY_NO_CRT_TIMER"):
            # THE CRT COUNTDOWN TIMER, set up as the T-3:00 hold's "CRT Countdown Timer Setup" (KSC OMI S0007.200 16-168..170, S0017.200
            # 16-416..418) has the CDPS console engineer do it, here in OPS 9: SPEC 2 (the TIME display), ITEM 17 (COUNT TO) + the
            # anticipated GMT of liftoff HH MM SS, RESUME.  In MM 101 the launch sequencer then runs the timer down to SRB ignition and
            # CRT 1's header shows it on its second line (STS-83-0020V1-34 4.1.2.1).  FLY_NO_CRT_TIMER=1 leaves it out.
            gl = (int(GMTLO) + int(os.environ.get("FLY_CRT_COUNT_TO_OFFSET", "0"))) % 86400     # dev: ledger #377 bisection
            hms_keys = " + ".join(" ".join("%02d" % v) for v in (gl // 3600, gl % 3600 // 60, gl % 60))
            # ITEM 2 EXEC selects MET for the first line (KSC OMI S0007VL4 49-360..362 "MET 2*"): prelaunch MET is held equal to GMT (the
            # countdown's GMT AND MET ADJUST), so the line reads GMT until SRB ignition zeroes MET (JSC-10559 Ascent/Aborts 3.2).
            sel = not os.environ.get("FLY_NO_MET_SELECT")
            if os.environ.get("FLY_TIMER_SPEC2_ONLY"):       # dev: ledger #377 bisection -- visit SPEC 2 and leave, enter nothing
                self.play("+1     keys SPEC 2 PRO\n+6     keys RESUME\n", "crt-timer")
                sel = False
            else:
              self.play("+1     keys SPEC 2 PRO\n+6     keys ITEM 1 7 + %s EXEC\n%s" % (hms_keys, "+6     keys ITEM 2 EXEC\n" if sel else "")
                      + ("" if sel else "+6     keys RESUME\n"), "crt-timer")
            self.script_done("crt-timer", 60)
            if os.environ.get("FLY_CRT1_CHECK"):
                self.wait_sim(3)
                self.say("CRT 1 after the timer step:\n" + self.crt1_text())
            if sel:
                # GMT AND MET ADJUST (S0007VL4 49-413..415): the vehicle's MET starts wherever its clock was started, so the ground makes it
                # equal GMT with the MET delta update, SPEC 2 items 28-31 staged and ITEM 32 EXEC to apply.  FLY_NO_MET_ADJUST=1 leaves MET as it is.
                # HOW LONG IT MAY TAKE (ledger #369).  OPS 1's IMU alignment is a fixed schedule from OPS 101 PRO: PASS torques the platforms
                # out about 760 s after it (a +203 arcsec step, t=856 s of a COUNT run, T-5:34) and the platforms go inertial at T-4:28.  This
                # phase starts at T-19:50, so OPS 101 PRO must come within about 160 s of it.  The first version waited 130 s here ("takes up to
                # two minutes"), OPS 101 came at T-16:00, the torque-out fell after the platforms were inertial and never happened, PASS assumed
                # it had, and the alignment was 200 arcsec out: 13 kft of navigation error by an RTLS landing (Y -12 to -17 kft; TAL has GPS and
                # the landing aids, and hid it).  The same idle in OPS 9 with NO adjust did the same.  The simulator applies the update at once
                # (MET reference identical after a 2 s and a 20 s wait), so FLY_MET_WAIT (default 10 s) is all it needs.
                if not os.environ.get("FLY_NO_MET_ADJUST"):
                    # MET RESET (ITEM 33) zeroes MET at once; MET then runs from that instant, so the delta that makes it equal GMT is the
                    # GMT of the reset.  (The TIME page's clock fields are not in the text the driver receives, so GMT - MET cannot be read.)
                    self.play("+1     keys ITEM 3 3 EXEC\n", "met-reset")
                    g0 = self.truth()["gmt"]
                    self.script_done("met-reset", 60)
                    g1 = self.truth()["gmt"]
                    d = int(round((g0 + g1) / 2.0))     # the reset fell somewhere between
                    keys = " + ".join(" ".join(f) for f in ("%03d" % (d // 86400), "%02d" % (d % 86400 // 3600), "%02d" % (d % 3600 // 60),
                                                            "%02d" % (d % 60)))
                    self.play("+1     keys ITEM 2 8 + %s EXEC\n+6     keys ITEM 3 2 EXEC\n+%s   keys ITEM 2 EXEC\n+6     keys RESUME\n" % (keys, os.environ.get("FLY_MET_WAIT", "10")), "met-adjust")
                    self.script_done("met-adjust", 260)
                    self.say("ground: MET reset, then set equal to GMT: SPEC 2 items 28-31 delta %d s (reset at GMT %.1f), ITEM 32 EXEC" % (d, g0))
                else:
                    self.play("+1     keys RESUME\n", "crt-timer-end")
                    self.script_done("crt-timer-end", 60)
            self.say("ground: CRT countdown timer set, SPEC 2 ITEM 17 + %02d + %02d + %02d" % (gl // 3600, gl % 3600 // 60, gl % 60))

    def count(self):
        if self.a.reuplink:
            # the day-of-launch I-loads again, in OPS 9, before OPS 101: a
            # revised DOLILU onto an already-aligned vehicle.  ONLY THE
            # MESSAGES THAT CHANGED since the snapshots were captured (the
            # flight's "reuplink_ops"; FLY_REUPLINK_ONLY overrides), at the
            # run's rate, with a short wait: OPS 1's IMU alignment leaves the
            # count only ~25 s of slack before OPS 101 PRO (it is at about
            # T-1089 s; by T-1053 the platforms are not torqued out by
            # liftoff), PASS takes these tables only in OPS 9 (GMESTA; OPS 1's
            # GTCUPL has no opcode 12-14, 39, 40), and a full ten-message
            # uplink put an RTLS landing 22 kft off the runway (ledger #369,
            # #370: 2 messages +18 s landed on the centreline, 7 +36 s did not)
            ops = os.environ.get("FLY_REUPLINK_ONLY") or FL.get("reuplink_ops", "13,14")
            subprocess.run([sys.executable, os.path.join(PANEL, "groundstation.py"), "--port-base",
                            str(self.base), "dolilu", os.path.join(HERE, FL["dolilu"]),
                            "--rate", "%g" % self.a.rate, "--only", ops],
                           check=True)
            self.wait_sim(3)
        if not FL.get("timer_in_imu"):
            self.crt_timer_and_met()
        latest = float(FL.get("ops101_latest_s", 1065))     # STS-134: measured 2026-12-07, T-1071 good, T-1053 bad (ledger #370); STS-117: T-1161 (ledger #377)
        if self.truth()["gmt"] > T0 - latest:
            self.say("WARNING: OPS 101 PRO this late (after T-%.0f s; this is T-%.0f s) misses OPS 1's IMU alignment; the navigation will be off (ledger #369, #377)"
                     % (latest, T0 - self.truth()["gmt"]))
        if os.environ.get("FLY_OPS9_PAD_S"):                 # dev: ledger #377 bisection -- idle in OPS 9 before OPS 101 PRO
            self.wait_sim(float(os.environ["FLY_OPS9_PAD_S"]))
        self.play("+1     keys OPS 1 0 1 PRO\n", "ops101")
        self.wait_sim(40)
        self.sys_summ_crt2()
        if os.environ.get("FLY_CRT1_CHECK"):
            for _ in range(3):
                self.wait_sim(20)
                self.say("CRT 1 header: " + " | ".join(self.crt1_text().splitlines()[:2]))
        if getattr(self.a, "abort", None) == "TAL":
            # THE TAL SITE, as the checklist's TAL SITE (MCC) step / TAL REDESIGNATION card: SPEC 50 ITEM 40 + the area (GKFHOR CASE 1 key 0:
            # OPS 1 only, before any abort)
            info = abort_sites.find(getattr(self.a, "abort_site", None) or TAL_DEFAULT)
            self.play(abort_sites.tal_site_keys(info["area"]), "tal-site")
            self.script_done("tal-site", 60)
            self.say("crew: TAL SITE %s, SPEC 50 ITEM 40 + %d" % (getattr(self.a, "abort_site", None) or TAL_DEFAULT, info["area"]))
        crewscript.send_lps("gmtlo =%.0f" % GMTLO, self.base)
        time.sleep(2)
        crewscript.send_lps("resume", self.base)
        g = int(GMTLO)
        self.say("ground: GMT of liftoff %03d/%02d:%02d:%02d (T-0 2.8 s later), count resumed"
                 % (g // 86400, g % 86400 // 3600, g % 3600 // 60, g % 60))
        # the phase ends -- and its capture is taken -- at T - --count-to s, so
        # that --from TERMINAL restores a stack sitting on the pad with the
        # count running, for as long as a viewer wants to watch it there
        self.wait_gmt(T0 - self.a.count_to)
        self.say("count: T-%.0f s" % self.a.count_to)

    def terminal(self):
        """The ground's last two calls, by the vehicle's own clock; a call
        whose time has already passed (a capture restored later) is skipped."""
        self.launch_config()
        if self.truth()["gmt"] > T0 - 31.0:
            self.say("terminal: restored after T-31 s; GO FOR AUTO SEQUENCE not sent")
        else:
        # the GLS's own times (KLO-82-0071 App A): GO FOR AUTO SEQUENCE at
        # T-31 s -- PASS acts on it from GMTLO - 25 s, CGSV_LPS_GO_AUTO_SEQ_TIME
        # -- and GO FOR ENGINE START at about T-10 s
            self.wait_gmt(T0 - 31.0)
            late = self.truth()["gmt"] - (T0 - 31.0)
            if late > 4.0:
                self.say("terminal: WARNING GO FOR AUTO SEQUENCE is %.0f s late (PASS acts on it only until about T-25 s); "
                         "the run is likely to stay on the pad" % late)
            crewscript.send_lps("go_auto", self.base)
            self.say("ground: GO FOR AUTO SEQUENCE (T-31 s)")
        if self.truth()["gmt"] > T0 - 10.0:
            self.say("terminal: restored after T-10 s; GO FOR ENGINE START not sent")
        else:
            self.wait_gmt(T0 - 10.0)
            crewscript.send_lps("go_engine", self.base)
            self.say("ground: GO FOR ENGINE START (T-10 s)")
        self.wait_gmt(T0 - 8.0)

    def orbit_pfd(self):
        """CRT 2 to the ORBIT PFD, once, if the A/E PFD is up on it.  A PFD on
        screen leaves the FLIGHT INSTRUMENT MENU's edge keys as they were, so
        ORBIT PFD is key 3 as it stands (the owner, at OMS-1 MNVR EXEC,
        2026-10-11); MEDS2.py FLT_INST key 2 is the third key."""
        if self.a.crts < 2 or not getattr(self, "pfd_up", False) or getattr(self, "orbit_pfd_up", False):
            return
        self.play("+1     edgekey crt%d 3\n" % self.pfd_crt(), "pfd-orbit")
        self.script_done("pfd-orbit", 60)
        self.orbit_pfd_up = True
        self.say("crew: ORBIT PFD on CRT %d" % self.pfd_crt())

    def launch_config(self):
        """THE LAUNCH CONFIGURATION a capture does not carry, once: the OMS ENG
        switches are OFF at power-up and the checklist has them ARM/PRESS from
        T-1:20:00 (ASC/134 1-8) -- the burns need them, and nothing forces them
        armed any more; CRT 2 on the A/E PFD, as the video shows it (powered
        only once the computer runs, so a T-8 capture shows it only after
        liftoff: --from TERMINAL, at T-5 min, has it up in time); and the fault
        line a run resumed from a capture shows from its first seconds
        ("I/O ERROR CRT1 1", stamped 00:00:03: the first transaction after the
        resume, seen 2026-10-11) cleared with MSG RESET twice, as the crew
        would -- a pending class-5 ILLEGAL ENTRY absorbs the first."""
        if getattr(self, "launch_config_done", False):
            return
        self.launch_config_done = True
        self.pfd_on_crt2()
        # THE ADI ATTITUDE SWITCHES (F6, F8) are REF for launch (the Ascent Checklist's switch lists, "ADI ATT - REF"); PASS passes the
        # position to the PFD, whose top right reads it: REF until the roll, LVLH after (ascent timeline "R180  LVLH").  Part of this
        # script, since a script played meanwhile stops this one.
        self.play("+0     omseng left arm/press\n+1     omseng right arm/press\n+1     adi l att ref\n+1     adi r att ref\n", "oms-arm")
        # WAIT FOR IT TO FINISH: the right engine is a +1 s line, and a script played meanwhile STOPS this one
        # (panelO6.py 5571) and drops its last line without a word.  The next play (MSG RESET) arrived within a second on
        # the Raspberry Pi 5, the right OMS engine stayed OFF, never fired in the OMS assist, and PASS raised R OMS PC
        # (ledger #359, Claude-pi navedit-D).  Linux got away with it because waiting for the panel's receipt took over
        # a second.
        self.script_done("oms-arm", 30)
        self.say("crew: OMS ENG (two) ARM/PRESS, ADI ATT (two) REF (launch configuration)")
        self.play("+3     keys MSG_RESET\n+3     keys MSG_RESET\n", "msg-reset-launch")

    def roll_complete(self, text):
        """True once the roll to heads-down is done (the ascent timeline's "R180"): after liftoff, the body +Z (the belly) has swung
        into the pitch plane, pointing up, as far as the pitch allows.  From the vehicle model's latest state line (quaternion body
        to inertial; +X is the thrust axis, +Z out the belly)."""
        row = None
        for row in re.finditer(r"vehdyn-state: t=[\d.]+ gmt=([\-\d.]+) r_ft=(\S+) (\S+) (\S+) v_fts=\S+ \S+ \S+ mass_kg=\S+ "
                               r"q=(\S+) (\S+) (\S+) (\S+)", text[-20000:]):
            pass
        if row is None:
            return False
        g = float(row.group(1))
        r = [float(row.group(i)) for i in (2, 3, 4)]
        w, x, y, z = [float(row.group(i)) for i in (5, 6, 7, 8)]
        n = (r[0] ** 2 + r[1] ** 2 + r[2] ** 2) ** 0.5
        bx = ((1 - 2 * (y * y + z * z)) * r[0] + 2 * (x * y + z * w) * r[1] + 2 * (x * z - y * w) * r[2]) / n
        bz = (2 * (x * z + y * w) * r[0] + 2 * (y * z - x * w) * r[1] + (1 - 2 * (x * x + y * y)) * r[2]) / n
        return g >= T0 + 10 and bx < 0.97 and bz >= 0.95 * max(0.0, 1 - bx * bx) ** 0.5

    def ascent(self):
        self.launch_config()
        aborted = not getattr(self.a, "abort", None)
        lvlh = False
        while "ET SEPARATION at" not in self.log_text():
            if not lvlh and self.roll_complete(self.log_text()):
                # the roll is done: the commander and pilot select LVLH on their ADI ATTITUDE switches (ascent timeline "R180  LVLH"; it also
                # keeps the ADI off the pitch = 90 degree discontinuity)
                self.play("+0     adi l att lvlh\n+1     adi r att lvlh\n", "adi-lvlh")
                self.script_done("adi-lvlh", 30)
                self.say("crew: roll complete (R180): ADI ATT (two) LVLH")
                lvlh = True
            if not aborted:
                fails = re.findall(r"eiu: ME\d FAILED at t=[\d.]+", self.log_text())
                m = re.search(r"eiu: ME\d FAILED at t=[\d.]+", self.log_text())
                if getattr(self.a, "abort", None) == "ECAL":
                    m = re.search(re.escape(fails[1]), self.log_text()) if len(fails) >= 2 else None      # the second engine out
                if m:
                    # the crew's minimum (ASC/134 cue cards' boundaries are
                    # the caller's: it picks the failure time and the mode):
                    # ABORT MODE rotary to the mode, ABORT pb, rotary OFF
                    self.wait_sim(getattr(self.a, "abort_react", 5.0))
                    if getattr(self.a, "abort", None) == "ECAL":
                        # THE CONTINGENCY ABORT, 2 OUT SECOND (STS-134 Ascent Checklist, CONTINGENCY ABORT card): TRAJ ABORT ITEM 2 (arm) and
                        # ITEM 4 (start the contingency), ABORT RTLS, then G50 SELECT SITE: SPEC 50 ITEM 41 + the area (GKFHOR.hal:345-349
                        # takes any area once a contingency start is set); MM 602 then comes by itself.
                        info = abort_sites.find(getattr(self.a, "abort_site", None) or "FMH")
                        self.play("+0     keys ITEM 2 EXEC\n+2     keys ITEM 4 EXEC\n+2     switch abort_mode RTLS\n+1     press abort_pb\n"
                                  "+3     switch abort_mode OFF\n+2     keys SPEC 5 0 PRO\n+8     keys ITEM 4 1 + %s EXEC\n%s+8     keys RESUME\n"
                                  % (" ".join(str(info["area"])),
                                     # FLY_ECAL_MEP=1: the crew's low-energy action, SPEC 50 ITEM 7 = the ENTRY POINT switch to MEP (GKFHOR.hal:470-472: it
                                     # complements CGZB_ENTRY_POINT_SWITCH); OPS 6 only ALERTS a short-energy vehicle, it never downmodes by itself
                                     "+8     keys ITEM 7 EXEC\n" if os.environ.get("FLY_ECAL_MEP") else ""), "abort")
                    else:
                        self.play("+0     switch abort_mode %s\n+1     press abort_pb\n"
                                  "+3     switch abort_mode OFF\n" % getattr(self.a, "abort", None), "abort")
                    self.say("crew: %s seen; ABORT MODE %s, ABORT pb" % (m.group(0), getattr(self.a, "abort", None)))
                    aborted = True
                    if getattr(self.a, "abort", None) in ("RTLS", "ECAL"):
                        self.wait_sim(20)               # OPS 6 loads (an RTLS/ECAL goes to MM 601)
                        self.sys_summ_crt2()
                    if getattr(self.a, "abort", None) == "RTLS" and getattr(self.a, "rtls_runway", "15") == "33":
                        self.script_done("abort", 60)
                        self.play(RTLS_RW_SEC, "rtls-runway")
                        self.script_done("rtls-runway", 180)
                        self.say("crew: SPEC 50 ITEM 4 -- RTLS to KSC 33 (the secondary runway)")
            self.check_sim()
            time.sleep(1 if not aborted else 5)
        # ET separation in the vehicle's GMT, from the time-tagged state lines
        # around it, kept for OMS 2 (which may start from a capture)
        text = self.log_text()
        tsep = float(re.search(r"vehdyn: ET SEPARATION at t=([\d.]+)", text).group(1))
        rows = [(float(m.group(1)), float(m.group(2))) for m in
                re.finditer(r"vehdyn-state: t=([\d.]+) gmt=([\d.]+)", text)]
        t, g = min(rows, key=lambda x: abs(x[0] - tsep))
        with open(os.path.join(self.a.logs, "etsep.gmt"), "w") as fh:
            fh.write("%.3f\n" % (g + tsep - t))
        self.say("ET separation at GMT %.3f" % (g + tsep - t))
        # the MPS and ET SEP messages ("MPS CMD C ...") that MECO sets
        self.play("+8     keys MSG_RESET\n+3     keys MSG_RESET\n", "msg-reset-etsep")
        # the ascent is over: CRT 2 from the A/E PFD to the ORBIT PFD, ahead of
        # the OMS burn displays (a run resumed past this does it in ops2)
        # (not after an RTLS or TAL: those go on to entry and keep the A/E PFD)
        if getattr(self.a, "abort", None) not in ("RTLS", "TAL", "ECAL"):
            self.orbit_pfd()
        if getattr(self.a, "abort", None) == "ATO":
            self.wait_sim(5)
            self.ato_burn("ato-oms1", ATO_OMS1, g + tsep - t + 84.0)
        elif getattr(self.a, "abort", None) != "TAL":
            # ASC/134 FB 2-5, MM 104 + 2 s: "If OMS 1 not reqd: OMS ENG (two) -
            # OFF; go to POST OMS 1".  STS-134 was a direct insertion: the
            # Mission Report's App. A has OMS 1 ignition and cutoff "Not
            # Required".  The engines were armed for the assist; the OMS 2
            # setup arms them again ("sqrt OMS ENG (two) - ARM/PRESS").
            self.wait_sim(20)
            self.play("+0     omseng left off\n+1     omseng right off\n", "oms1-not-reqd")
            self.script_done("oms1-not-reqd", 30)                   # see launch_config: a later play would stop it
            self.say("crew: OMS 1 not required: OMS ENG (two) OFF (ASC/134 FB 2-5)")
        else:
            # entry is OPS 3's: PASS stays in OPS 1 (MM 104) until the crew
            # keys it, and OPS 1 flies no aerosurfaces
            self.play(G3_FROM_MM + TAL_OPS3, "tal-ops3")
            self.script_done("tal-ops3", 300)
            self.say("crew: TAL, G3 from mass memory, OPS 3 PRO after ET SEP: MM 304")

    # --- an ATO's burns ------------------------------------------------------
    def crt1_text(self):
        """CRT 1's whole page as MEDS2 last announced it (NSTS_ANNOUNCE_ROWS
        all, set for an ATO): a listener on port base + 91, started once."""
        if not hasattr(self, "_crt1"):
            import socket
            import threading
            self._crt1 = ""
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            s.bind(("", self.base + crewscript.SCREEN_OFFSET))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                         socket.inet_aton(groundstation.MCAST_GROUP)
                         + socket.inet_aton(os.environ.get("NSTS_BUS_IFACE", "127.0.0.1")))
            s.settimeout(1.0)

            def listen():
                while True:
                    try:
                        d = s.recv(8192)
                    except OSError:
                        continue
                    name, _, body = d.decode("utf-8", "replace").partition("\n")
                    if name.strip().lower() == "crt1":
                        self._crt1 = body
            threading.Thread(target=listen, daemon=True).start()
            time.sleep(2)
        return self._crt1

    def vehicle_kg(self):
        """The truth's mass from the last state line: an OMS burn takes
        about 17 kg/s off it."""
        m = re.findall(r"^vehdyn-state: .* mass_kg=([\d.]+)", self.log_text()[-20000:], re.M)
        return float(m[-1]) if m else None

    def ato_oms2_loaded(self, tig):
        """After LOAD: the solution on the page (delta-V TOT) within a
        minute, then TIMER and MNVR.  Without one, say so and go on: the
        EXEC that follows will show the burn not starting."""
        for _ in range(60):
            if re.search(r"VTOT\s+[\d.]+", self.crt1_text()):
                break
            time.sleep(1)
        else:
            self.say("crew: ato-oms2 LOAD gave no solution on CRT 1")
        self.play(ATO_OMS2_MNVR, "ato-oms2-mnvr")
        self.script_done("ato-oms2-mnvr", 60)

    def ato_burn(self, name, script, estimate, targets=None):
        """Set up a burn on PASS's own targets, then EXEC at the TIG on CRT 1
        (estimate, a GMT, if the page cannot be read).  EXEC is taken from
        TIG-15 s; until the vehicle's mass starts falling it is pressed again,
        as a crew would on seeing the burn not start."""
        self.crt1_text()
        self.play(script, name)
        self.script_done(name, 300)
        page = self.crt1_text()
        with open(os.path.join(self.a.logs, name + ".crt1"), "w", encoding="utf-8") as fh:
            fh.write(page)
        m = TIG_RE.search(page)
        if m:
            d, h, mi, sec = m.groups()
            d = d.replace("_", "") or "0"
            tig = T0 + int(d) * 86400 + int(h) * 3600 + int(mi) * 60 + float(sec)
            self.say("crew: %s TIG MET %s/%s:%s:%s on CRT 1 (GMT %.1f)" % (name, d, h, mi, sec, tig))
        else:
            tig = estimate
            self.say("crew: %s TIG not read off CRT 1; estimated GMT %.1f" % (name, tig))
        if targets:
            targets(tig)
            with open(os.path.join(self.a.logs, name + "-loaded.crt1"), "w", encoding="utf-8") as fh:
                fh.write(self.crt1_text())
        self.wait_gmt(tig - 8.0)
        kg0 = self.vehicle_kg()
        for k in range(12):
            self.play("+0     keys EXEC\n", name + "-exec")
            if k == 0:
                # ONE EXEC, THEN WAIT FOR THE BURN: EXEC was pressed again at TIG-4 s and at TIG, before the burn could show in the
                # mass, and a second EXEC on a display already executing is an ILLEGAL ENTRY (flashing on CRT 1 as the burn began;
                # owner, 2026-12-27).  A crew presses it once, and again only when TIG has passed and nothing burns.
                self.wait_gmt(tig + 6.0)
            else:
                self.wait_sim(4)
            kg = self.vehicle_kg()
            if kg0 is not None and kg is not None and kg < kg0 - 20.0:
                self.say("crew: %s EXEC; the burn is on" % name)
                # PASS ends the burn itself; anything keyed meanwhile -- OPS
                # 105 PRO for the next burn above all -- stops it: OPS 105 at
                # once cut an ATO OMS 1 off after 17 s (2026-10-10)
                t0, last = self.truth()["t"], kg
                while self.truth()["t"] - t0 < 900.0:
                    self.wait_sim(5)
                    kg = self.vehicle_kg()
                    if kg is None:
                        kg = last
                        continue
                    if kg > last - 5.0:
                        break
                    last = kg
                self.say("crew: %s done: %.0f kg in %.0f s" % (name, kg0 - kg, self.truth()["t"] - t0))
                return tig
        self.say("crew: %s EXEC pressed %d times; NO BURN seen" % (name, k + 1))
        return tig

    def oms2_targets(self):
        """THE GROUND'S OMS-2 TARGETS from the actual insertion: the truth
        state after ET separation coasted to TIG (standing in for Mission
        Control's tracking), designed with omstarget.py for STS-134's
        124.3 x 175.8 nmi, and uplinked as message 25 (legal in OPS 1,
        GTCUPL) -- as the ground updated OMS-2 targets after MECO."""
        omst = os.path.join(PANEL, "omstarget.py")
        state = os.path.join(self.a.logs, "oms2-state.json")
        log = self.log if "ET SEPARATION at" in self.log_text() else None
        if log is None:
            self.say("no ET separation in this run's log: OMS-2 targets as uplinked before launch")
            return
        subprocess.run([sys.executable, omst, "fromlog", log, "%.1f" % OMS2_DTIG, state], check=True)
        # the reports give HA x HP above a spherical Earth of the mean radius,
        # 6,371 km -- 3.854 nmi below the equatorial radius omstarget and PASS
        # measure from: STS-134's 124.3 x 175.8 for 259.2 ft/s is unreachable
        # otherwise, and taken so it designs to 262.0 (flight sts134d)
        mr = (6378137.0 - 6371000.0) / 1852.0
        if FL.get("apsis_eq"):
            # STS-81: the Missions Summary's 159.9 x 84.9 are heights above the EQUATORIAL radius (the Orbiter's own element
            # sets, planet4589 S24711, give 163.3 x 88.7 above a 6,371 km sphere = 159.5 x 84.9 above the equatorial radius
            # after OMS-2, and 213.5 x 145.5 = 209.7 x 141.7 after OMS-5; the burn table at k = 1 from the flown state
            # reproduces them)
            mr = 0.0
        out = subprocess.run([sys.executable, omst, "design", state, "%.2f" % (FL["oms2_hp"] - mr),
                              "%.2f" % (FL["oms2_ha"] - mr), "--ahead", "%.1f" % FL.get("oms2_ahead", OMS2_AHEAD_DEG)], check=True,
                             capture_output=True, text=True).stdout
        m = re.search(r"HT ([\d.]+)\s+THETA T ([\d.]+)", out)
        ht, th = float(m.group(1)), float(m.group(2))
        dol = json.load(open(os.path.join(HERE, FL["dolilu"])))
        msg = [x for x in dol["messages"] if x["op"] == 25][0]
        msg["fields"][3]["E"] = [OMS2_DTIG, ht, th, 0.0, 0.0]
        path = os.path.join(self.a.logs, "oms2-targets.json")
        json.dump({"messages": [msg]}, open(path, "w"), indent=1)
        subprocess.run([sys.executable, os.path.join(PANEL, "groundstation.py"), "--port-base",
                        str(self.base), "dolilu", path], check=True)
        self.say("ground: OMS-2 targets HT %.2f THETA T %.2f uplinked (%s)"
                 % (ht, th, out.strip().splitlines()[-1]))

    def oms2(self):
        etsep = float(open(os.path.join(self.a.logs, "etsep.gmt")).read())
        if getattr(self.a, "abort", None) == "ATO":
            # PASS's ATO OMS 2 target; the estimate is the I-load's 2,760 s
            # from MECO (about 18 s before ET SEP), should the page not read
            tig = self.ato_burn("ato-oms2", ATO_OMS2, etsep - 18.0 + 2760.0, self.ato_oms2_loaded)
            self.wait_gmt(tig + 300.0)
            return
        tig = etsep + OMS2_DTIG
        self.wait_gmt(etsep + 120.0)
        self.oms2_targets()
        self.wait_gmt(etsep + 600.0)        # the post-MECO procedures first
        self.play(OMS2_SETUP, "oms2-setup")
        self.wait_gmt(tig - 8.0)
        self.play("+0     keys EXEC\n", "oms2-exec")
        self.say("crew: EXEC at TIG-8 s (TIG GMT %.1f)" % tig)
        self.wait_gmt(tig + 300.0)
        # ASC/134 FB 2-8, CUTOFF: "+:02 OMS ENG (two) - OFF"
        self.play("+0     omseng left off\n+1     omseng right off\n", "oms-eng-off")
        self.script_done("oms-eng-off", 30)                         # see launch_config: a later play would stop it
        self.say("crew: OMS ENG (two) OFF after the burn")

    def ops2(self):
        # PRO to post-OMS-2 coast once the burn is done and checked; the
        # OMS 2 phase ends at TIG + 300 s
        self.play(OPS106, "ops106")
        self.script_done("ops106", 120)
        # the Post Insertion timeline puts CONFIG GPCs FOR OPS 2 at MET 0:50
        self.wait_gmt(T0 + 50 * 60.0)
        self.play(OPS201, "ops201")
        self.script_done("ops201", 900)
        self.say("OPS 201: GNC UNIV PTG on CRT 1")
        self.play("+1     switch plbd OPEN\n", "plbd-open")           # RPOP's outline shows the doors from this switch
        self.script_done("plbd-open", 30)
        self.say("crew: PAYLOAD BAY DOOR OPEN")
        self.orbit_pfd()
        self.wait_sim(30)

    def orbit(self):
        self.wait_sim(5600)
        orb = [l for l in self.log_text().splitlines() if l.startswith("vehdyn-orbit")]
        self.say("%d orbit samples; last: %s" % (len(orb), orb[-1] if orb else "none"))

    # --- deorbit and entry -------------------------------------------------
    def deorbit_targets(self):
        """THE GROUND'S DEORBIT TARGETS from the truth at the ORBIT capture:
        deorbit_target.py, standing in for Mission Control's tracking."""
        cap = os.path.join(self.a.logs, FL["name"] + "-orbit")
        ls_ = land_site()
        site = os.path.join(PANEL, "..", "yaGPC2", "tools", "sites", ("%s.json" % os.environ["FLY_LANDING_SITE"].strip().lower()) if ls_ else "ksc.json")
        extra_ = ["--runway", str(ls_["slot"])] if ls_ else []
        out = subprocess.run([sys.executable, os.path.join(PANEL, "deorbit_target.py"), cap, site] + list(getattr(self, "DEORBIT_ARGS", [])) + extra_
                             + __import__("shlex").split(os.environ.get("FLY_DEORBIT_ARGS", "")),   # e.g. "--after 1.0": a later opportunity
                             check=True, capture_output=True, text=True).stdout
        for line in out.strip().splitlines():
            self.say("ground: " + line.strip())
        g = lambda pat: re.search(pat, out)
        def gmt(s):
            d, h, m, sec = re.match(r"(\d+)/(\d+):(\d+):([\d.]+)", s).groups()
            return int(d) * 86400 + int(h) * 3600 + int(m) * 60 + float(sec)
        tig = gmt(g(r"TIG GMT (\S+)").group(1))
        ei = gmt(g(r"EI GMT (\S+)").group(1))
        theta = float(g(r"THETA T ([\d.]+)").group(1))
        dv = float(g(r"impulsive dV ([\d.]+)").group(1))
        c1 = float(g(r"C1 (-?[\d.]+)").group(1))
        c2 = float(g(r"C2 ([-+][\d.]+)").group(1))
        ht = float(g(r"HT ([\d.]+)").group(1))
        # PRPLT: the propellant the burn needs (no out-of-plane waste), from
        # the truth's mass: 2 OMS, Isp 316 s (VEX 10136.8 ft/s, FSSR K-loads)
        vd = json.load(open(os.path.join(cap, "vehdyn.json")))["vehdyn"]
        # the dry mass: the last value of the array until the docking block was appended to it (2026-10-09);
        # since, vehdyn_save's index 167 (the last, alpha, is ~1.0 -- the PRPLT it gave was a tenth of the burn's)
        dry = vd[167] if len(vd) > 167 and vd[167] > 50000.0 else vd[-1]
        kg = dry + sum(vd[16:21])
        prplt = kg / 0.45359237 * (1.0 - math.exp(-dv / 10136.8))
        out_d = dict(tig=tig, ei=ei, theta=theta, c1=c1, c2=c2, ht=ht, prplt=prplt)
        lv = g(r"LVLH dV X ([-+][\d.]+) Y ([-+][\d.]+) Z ([-+][\d.]+)")
        if lv:      # the burn as an ORBIT MNVR EXEC EXT DV (fly_deorb_ops2.py)
            out_d["lvlh"] = [float(x) for x in lv.groups()]
        return out_d

    # THE CREW'S ANSWER TO "SW TO MEP".  TAEM guidance (GGTTAE.hal 656-663; GG9GLI 815 for the RTLS) sets CGGB_MEPALERT, bit 3 counted from the
    # left of CGGB_C13_FLAG1 (mask 0x2000: the message table's HEX'2000', CGA1MC/CGA3MC copies 165/112), when the energy over weight is below the
    # MEP's reference while the entry point is still the NEP; it only alerts, and the crew keys SPEC 50 (HORIZ SIT) ITEM 7 EXEC.  The first cell of
    # #PCGGC13 in OI-34's G16 (OPS 1/6: RTLS, ECAL) and G3 (OPS 3) memory, carried to OI-30 by oi30_addr.  No log carries the message and the CRT
    # snapshots hold only a screen's top lines, so the flag is READ with the live patch: a request line whose WAS and NEW are equal never writes,
    # and counts as "already there" when the cell holds that value; one line for each of the 32,768 values with the bit set, so a single "already
    # there" means the bit is on (whatever the other flags hold).  Not for OI-30 builds without the map or OI-34 (no flag, no answer).
    # "OTT ST IN" is the same kind of alert: CGGB_OHALRT, bit 4 of CGGB_C13_FLAG2 (the next halfword; message copy 160, HEX'1000'), set when the
    # energy is too low for the overhead HAC (GGTTAE.hal 'OVERHEAD ALERT', GG9GLI 818); the crew keys SPEC 50 ITEM 6 EXEC (the alternate HAC
    # indicator, GKFHOR.hal 508-530: OVHD off, a straight-in).
    MEP_FLAG = {True: 0xF8AC, False: 0xE90E}
    MEP_MASK = 0x2000
    OTT_MASK = 0x1000

    def pass_flag(self, g16, word, mask, what):
        """True if the bit(s) `mask` of the halfword `word` after CGGB_C13_FLAG1 are on now, None if the memory could not be read."""
        a = oi30_addr.translate({"x": self.MEP_FLAG[g16] + word}, "G16" if g16 else "G3")["x"]
        req = "".join("%05X %04X %04X\n" % (a, v, v) for v in range(0x10000) if v & mask)
        res = self.patch_memory(req, what, quiet=True)
        return None if res is None else res[1] > 0

    def mep_alert(self, g16):
        return self.pass_flag(g16, 0, self.MEP_MASK, "MEP ALERT read")

    def ott_alert(self, g16):
        return self.pass_flag(g16, 1, self.OTT_MASK, "OTT ST IN read")

    def patch_memory(self, request, what="memory patch", quiet=False):
        """THE RUNNING COMPUTERS' MEMORY, written live (simulatePASS 'patch', run.c batchrunner_apply_patch): `request` is
        the text of the ADDR WAS NEW lines.  A cell is written only where the memory still holds WAS.  Returns
        (written, already, neither), or None if the emulator could not do it."""
        path = os.path.join(self.a.logs, "patch-%d.request" % int(time.time()))
        with open(path, "w") as fh:
            fh.write(request)
        res = path + ".result"
        if os.path.exists(res):
            os.unlink(res)
        crewscript.send_session("patch " + path, self.base)
        self.wait_file(res, "\n", 120)
        try:
            out = open(res).read().split()
        except OSError:
            out = []
        for f in ((path, res) if quiet else ()):
            try:
                os.unlink(f)
            except OSError:
                pass
        if not out or out[0] != "ok":
            # an emulator without the live patch takes the signal for a snapshot request and never answers
            self.say("%s: not taken live (%s)" % (what, " ".join(out) or "no answer"))
            return None
        w, same, other = (int(x) for x in out[1:4])
        if not quiet:
            self.say("%s: %d written, %d already there, %d neither (left alone)" % (what, w, same, other))
        return w, same, other

    def deorbit_hook(self, where):
        """A place for a subclass to look at (or capture) the vehicle during the deorbit sequence."""

    def deorbit(self):
        t = self.deorbit_targets()
        self.tgt = t
        json.dump(t, open(os.path.join(self.a.logs, "deorbit-targets.json"), "w"), indent=1)
        tig = t["tig"]
        self.wait_gmt(tig - 75 * 60.0)
        self.play("+1     switch plbd CLOSE\n", "plbd-close")
        self.script_done("plbd-close", 30)
        self.say("crew: PAYLOAD BAY DOOR CLOSE (the deorbit preparations)")
        self.deorbit_hook("pre-ops301")
        if self.a.attach:
            # --attach: the running vehicle's OPS 301 script was sent by the
            # driver that stopped; wait for that one, from where it was played.
            with open(os.path.join(self.a.logs, "logs", "panel.log"), "rb") as fh:
                at = fh.read().rfind(b"script command: play %s"
                                     % os.path.join(self.a.logs, "ops301.script").encode())
            if at < 0:
                raise SystemExit("fly_sts134: --attach, but no OPS 301 script was played")
            self.played_at = at
        elif self.a.g3_from_mm:
            self.say("WORKAROUND --g3-from-mm: ITEM 49 off, G3 from mass memory, not the archive")
            self.play(G3_FROM_MM + OPS301, "ops301")
        else:
            self.play(OPS301, "ops301")
        self.script_done("ops301", 1200)
        # THE TRANSITION MUST HAVE HAPPENED before anything else is keyed:
        # the next steps are ITEM entries, and on the GPC MEMORY page that a
        # failed transition leaves up, ITEMs 10-19 are the string and CRT
        # assignments (2026-10-06: OPS 301 accepted, G3 never loaded).
        with open(os.path.join(self.a.logs, "logs", "panel.log"), "rb") as fh:
            fh.seek(self.played_at)
            met = [l for l in fh.read().decode("utf-8", "replace").splitlines()
                   if "wait met after" in l and "title 3011/" in l]
        if not met:
            raise SystemExit("fly_sts134: OPS 301 did not complete (no DEORB MNVR COAST on CRT 1) "
                             "-- stopping before the deorbit targets are keyed")
        self.say("crew: OPS 301 (single G3)")
        self.deorbit_hook("post-ops301")
        # TIG-45: the DEL PAD read up, the targets keyed on DEORB MNVR COAST
        self.wait_gmt(tig - 45 * 60.0)
        met = tig - T0
        d, rem = divmod(met, 86400.0)
        hh, rem = divmod(rem, 3600.0)
        mm, ss = divmod(rem, 60.0)
        # ITEM 1 FIRST: OMS BOTH.  The engine selection is a PASS variable that survives
        # the OPS changes; a run that had flown RCS burns (the STORRM re-rendezvous: ITEM 4,
        # RCS SEL) came to the deorbit with RCS SEL starred, a 9 min RCS burn at TGO 9:15,
        # and no OMS ever lit (deorb-2, deorb-3, 2026-10-25).  Deorbit Prep keys it too.
        script = ("+1     keys ITEM 1 EXEC\n"
                  "+4     keys ITEM 1 0 + %s + %s + %s + %s EXEC\n"
                  % (" ".join("%d" % d), " ".join("%d" % hh), " ".join("%d" % mm), " ".join("%.1f" % ss)))
        # ONE ITEM AT A TIME, C1 first.  The five-field entry "ITEM 14 C1 C2
        # HT THETA PRPLT EXEC" was refused as a whole on 2026-10-06 (PEG 4
        # left at its defaults, PEG 7 still loaded, LOAD solved a 370 ft/s
        # burn).  C1 alone was taken and cleared PEG 7, and the other four
        # then went in one by one; why the combined entry was refused is not
        # established (the message line is not logged).
        for item, v, fmt in ((14, t["c1"], "%.0f"), (15, t["c2"], "%.4f"), (16, t["ht"], "%.3f"),
                             (17, t["theta"], "%.3f"), (18, t["prplt"], "%.0f")):
            script += "+4     keys ITEM %s %s EXEC\n" % (" ".join(str(item)), keys_signed(v, fmt))
        script += ("+5     keys ITEM 6 + 0 . 0 - 5 . 7 + 5 . 7 EXEC\n"
                   "+5     keys ITEM 2 2 EXEC\n"
                   "+5     keys ITEM 2 3 EXEC\n")
        open(os.path.join(self.a.logs, "deorb-targets.script"), "w").write(script)
        self.play(script, "deorb-targets")
        self.script_done("deorb-targets", 300)
        self.say("crew: DEORB MNVR targets loaded (MET TIG %d/%02d:%02d:%04.1f)" % (d, hh, mm, ss))
        if not os.environ.get("FLY_NO_GPS"):         # OV-104 (STS-81, 1997) had no GPS: nothing to incorporate
            self.play(GPS_INCORPORATE, "gps-incorporate-deorbit")
            self.script_done("gps-incorporate-deorbit", 60)
            self.say("crew: GPS INCORPORATE (SPEC 50 ITEM 44)")
        self.wait_gmt(tig - 25 * 60.0)
        self.play(OPS302, "ops302")
        self.wait_gmt(tig - 20 * 60.0)
        self.deorbit_hook("pre-mnvr")
        self.play(DEORB_MNVR, "deorb-mnvr")
        self.script_done("deorb-mnvr", 120)
        self.deorbit_hook("post-mnvr")
        self.wait_gmt(tig - 15.0)
        self.deorbit_hook("pre-exec")
        self.play("+0     keys EXEC\n", "deorb-exec")
        self.say("crew: EXEC at TIG-15 s (TIG GMT %.1f)" % tig)
        # the burn (about 2.5 min), the trim of the residuals, then MM 303 and
        # the maneuver to the EI-5 attitude
        self.wait_gmt(tig + 6 * 60.0)
        # THE TRANSITION BEFORE ANYTHING ELSE: the DEORBIT capture follows this,
        # and one taken before PASS had reached MM 303 (2026-10-06) restored a
        # vehicle still in MM 302, where OPS 304 is illegal -- it entered
        # tail-first and skipped out.
        self.play("+1     keys OPS 3 0 3 PRO\n"
                  "wait crt 1 title 3031/ timeout 120\n"
                  "+3     keys ITEM 2 7 EXEC\n", "ops303")
        self.script_done("ops303", 180)
        self.say("crew: OPS 303, MNVR to EI attitude")

    PFD_ON_CRT2 = ("+1     idppower {n} on\n"
                   # PASS loads IDP 2 itself once it is powered (IPL_REQUIRED,
                   # then the format fills) -- measured 2026-10-06, about 5 s
                   "+10    edgekey crt{n} 1\n"          # UP: the main menu
                   "+2     edgekey crt{n} 2\n"          # FLT INST
                   "+2     edgekey crt{n} 2\n")         # A/E PFD

    def pfd_crt(self):
        """The MDU that carries the PFD: CRT 2 with one or two CRTs; with three or four, CRT 3 -- CRT 1 and CRT 2 are in front of the CDR and
        the PLT and CRT 3 is the one between them, so the PFD goes there and CRT 2 is free for the second DPS display (sys_summ_crt2)."""
        return 3 if self.a.crts >= 3 else 2

    def sys_summ_crt2(self):
        """With three or four CRTs, GNC SYS SUMM on CRT 2 (the owner, 2026-12-18: there is no BFS code, so CRT 2's DPS display is SYS SUMM).  The MDU
        is brought to its DPS display from the main menu (key 3) and the SYS SUMM key typed on keyboard 2.  A DPS display is dropped by an OPS
        transition, so this is called again after the ones the drivers make (OPS 101, the abort's OPS 6)."""
        if self.a.crts < 3:
            return
        n = 2
        if not getattr(self, "sys_summ_up", False):
            self.play("+1     idppower %d on\n+10    edgekey crt%d 1\n+2     edgekey crt%d 3\n" % (n, n, n), "sys-summ-crt2-mdu")
            self.script_done("sys-summ-crt2-mdu", 120)
            self.sys_summ_up = True
        self.play("+1     keys KB2 SYS_SUMM\n", "sys-summ-crt2")
        self.script_done("sys-summ-crt2", 60)
        self.say("crew: GNC SYS SUMM on CRT 2")

    def pfd_on_crt2(self):
        """THE OWNER'S PFD: CRT 2 powered and showing the A/E PFD, as a pilot's
        MDU would through entry and landing.  CRT 1 stays the crew's DPS
        display, where the driver keys."""
        if self.a.crts < 2 or getattr(self, "pfd_up", False):
            return
        self.play(self.PFD_ON_CRT2.format(n=self.pfd_crt()), "pfd-crt2")
        self.script_done("pfd-crt2", 120)
        self.pfd_up = True
        self.say("crew: A/E PFD on CRT %d" % self.pfd_crt())

    # THE PFD ON CRT 2 FROM THE START OF EVERY FLOWN SCENARIO (owner, 2026-11-17: only the launch's terminal count and
    # the entry set it up; a landing run from DEORBIT, and the orbit scenarios, left CRT 2 to the user).  Not for the
    # IPL, UPLINK and IMU phases, which are the computer system's own and have nothing to fly.
    PFD_FREE = ("IPL", "UPLINK", "IMU")
    PFD_AE = ("COUNT", "TERMINAL", "ASCENT", "DEORBIT", "ENTRY", "LAND", "PRE-MNVR", "BURN", "TIG1", "EXEC")
    ORBIT_PFD_ON_CRT2 = ("+1     idppower {n} on\n"
                         "+10    edgekey crt{n} 1\n"          # UP: the main menu
                         "+2     edgekey crt{n} 2\n"          # FLT INST
                         "+2     edgekey crt{n} 3\n")         # ORBIT PFD

    def pfd_at_start(self, first):
        """CRT 2 on a PFD before the first phase: the A/E PFD for the launch and the descent, the ORBIT PFD for the
        orbit scenarios.  With four CRTs the aft displays are the docking phase's own (dock_autopilot), so
        pfd_up is left clear there and it still sets them up."""
        if self.a.crts < 2 or first in self.PFD_FREE or getattr(self, "pfd_up", False):
            return
        if first in self.PFD_AE:
            self.pfd_on_crt2()
            if first in ("COUNT", "TERMINAL"):
                # OPS 101's PFD reads REF at the top right until the roll, then LVLH (the CDR and PLT ADI ATTITUDE switches go to LVLH
                # when it is done; the viewers' report of 2026-12-18).  The switches are REF from the start of the count, not only
                # from the terminal count (launch_config), or the first 15 minutes of OPS 101 read the switch's power-up LVLH.
                self.play("+0     adi l att ref\n+1     adi r att ref\n", "adi-ref-count")
                self.script_done("adi-ref-count", 30)
                self.say("crew: ADI ATT (two) REF (OPS 101)")
            return
        self.play(self.ORBIT_PFD_ON_CRT2.format(n=self.pfd_crt()), "pfd-crt2-start")
        self.script_done("pfd-crt2-start", 120)
        if self.a.crts < 4:
            self.pfd_up = True
        self.say("crew: ORBIT PFD on CRT %d" % self.pfd_crt())

    def entry(self):
        self.entry_ei()
        self.snapshot("ei")             # OPS 304 and the HORIZ SIT / atmosphere items done, EI about 5 minutes ahead: --from EIFLY
        self.entry_fly()

    def entry_ei(self):
        t = getattr(self, "tgt", None) or json.load(open(os.path.join(self.a.logs, "deorbit-targets.json")))
        self.wait_gmt(t["ei"] - 5 * 60.0)
        self.play(ENTRY_OPS304, "ops304")
        self.script_done("ops304", 180)
        self.say("crew: OPS 304 at EI-5")
        # HORIZ SIT ITEM 9, "ALTM": the landing field's altimeter setting (ENT/134/FIN FS 3-7, GKFHOR CASE1 key 3 ->
        # CGZV_BARO -> GYAADT's pressure-altitude correction, HPC = HPU - BARO).  Default 29.9213.
        # FLY_LANDING_RUNWAY=33 (the wizard's landing runway): SPEC 50 ITEM 4, the secondary runway of the area (ITEM 3 the
        # primary, CG0500.dfg), before the altimeter setting
        rwy = "+8     keys ITEM 4 EXEC\n" if os.environ.get("FLY_LANDING_RUNWAY") == "33" else ""
        if land_site():
            # a landing area other than KSC: SPEC 50 ITEM 41 + the area number (EDW: 45), before the runway of it
            rwy = "+8     keys ITEM 4 1 + %s EXEC\n" % " ".join(str(land_site()["area"])) + rwy
            self.say("crew: HORIZ SIT ITEM 41, landing area %d (%s)" % (land_site()["area"], os.environ["FLY_LANDING_SITE"].upper()))
        if rwy:
            self.say("crew: HORIZ SIT ITEM 4, the secondary runway (KSC 33)")
        self.play("+1     keys SPEC 5 0 PRO\n%s+8     keys ITEM 9 + %s EXEC\n+8     keys RESUME\n" %
                  (rwy, " ".join(ALTIMETER_INHG)), "altimeter")
        self.script_done("altimeter", 60)
        self.say("crew: HORIZ SIT ITEM 9, altimeter setting %s inHg" % "".join(ALTIMETER_INHG))
        item = atmosphere_item(t["ei"])
        self.play("+1     keys SPEC 5 1 PRO\n+8     keys ITEM %d %d EXEC\n+8     keys RESUME\n" % (item // 10, item % 10), "atmosphere")
        self.script_done("atmosphere", 60)
        self.say("crew: G51 SEL ATMOSPHERE, ITEM %d (ENT/134/FIN FS 3-7, inclination > 50 deg, N descending)" % item)
        if os.environ.get("FLY_TACAN"):
            # TACAN AUTO (SPEC 50 ITEM 19; 20 = INHIBIT, the default, 21 = FORCE; GKFHOR.hal:620-631): the crew's choice
            # on a TACAN vehicle, so its navigation takes the fixes once the units lock
            self.play("+1     keys SPEC 5 0 PRO\n+8     keys ITEM 1 9 EXEC\n+8     keys RESUME\n", "tacan-auto")
            self.script_done("tacan-auto", 60)
            self.say("crew: TACAN to AUTO (SPEC 50 ITEM 19)")
        self.pfd_on_crt2()

    def entry_fly(self):
        """The rest of ENTRY, from the EI capture (--from EIFLY) or straight on: GPS and air data at V = 7K, to EI + 25 min."""
        t = getattr(self, "tgt", None) or json.load(open(os.path.join(self.a.logs, "deorbit-targets.json")))
        # V = 7K: GPS INCORPORATE (Entry Checklist FS 3-34)
        while True:
            tr = self.truth()
            if tr.get("gs_kt", 1e9) * 0.514444 / 0.3048 < 7000.0 or tr["gmt"] > t["ei"] + 25 * 60.0:
                break
            self.check_sim()
            time.sleep(2.0)
        if not os.environ.get("FLY_NO_GPS"):         # OV-104 (STS-81, 1997) had no GPS: TACAN is its entry navaid
            self.play(GPS_INCORPORATE, "gps-incorporate-entry")
            self.script_done("gps-incorporate-entry", 60)
            self.say("crew: V = 7K, GPS INCORPORATE (SPEC 50 ITEM 44)")
        # OV-105 has no TACAN (STS-118 on); "GPS will be prime navigational tool during entry" (STS-118 MOD FRR, Three
        # String GPS), so after the V = 7K INCORPORATE (item 44, one update) GPS stays in navigation: GPS TO NAV AUTO
        # (SPEC 50 item 42).  FLY_GPS_INH=1 leaves it inhibited, as the checklist's HORIZ SIT config alone would.
        if not os.environ.get("FLY_GPS_INH") and not os.environ.get("FLY_NO_GPS"):
            self.play("+1     keys SPEC 5 0 PRO\n+8     keys ITEM 4 2 EXEC\n+8     keys RESUME\n", "gps-aut")
            self.script_done("gps-aut", 60)
            self.say("crew: NAV GPS to AUTO (SPEC 50 ITEM 42): GPS prime for entry navigation on OV-105")
        self.play(AIR_DATA, "air-data")
        self.script_done("air-data", 60)
        self.air_data_done = True
        self.adta_h_workaround(False)
        self.say("crew: V = 7K, ADTA PROBES DEPLOY; ADTA H to AUT and ADTA to G&C AUT (SPEC 50 ITEMS 25 and 28)")
        self.wait_gmt(t["ei"] + 25 * 60.0)

    # THE CORRIDOR IS NOW IN THE TAPE (tools/make_sts117_traj_reconfig.py + package_mission.py tiers, 2026-12-24): the page's first draw is right and no crew
    # step redraws it; these constants are what that tool imports.  OI-30's XXXXXX TRAJ page (1011, MM 101-103 and 601) draws its corridor from CGZV_VECTOR_SEG_BEG/END, which the source (CGZ1DI.hal:96-103)
    # labels ILOAD.  The OI-30.17 source defaults are about 1.8 times too tall: the OI-20, OI-27 and OI-28 figures of the page show the same
    # drawing squatter, the lines spanning rows 7.5-17.7 below the top axis (ours 4.5-21.4) and clear of the text block, and the simulated
    # symbol ran far below and to the right of the lines.  The flown values are not in our sources.  Y' = TRAJ_A * Y + TRAJ_B puts the lines
    # where the figures have them (the OI-27 and OI-28 extents agree); CGZV_R2_Y_BIAS_PASS (GZX6XT.hal:148, also an I-load) moves by TRAJ_SYM_DY
    # so the simulated ascent path (right-hand rising line) and RTLS path (descending left-hand line) lie within about 2 rows of the lines, as
    # the figures' symbols do.  X is unchanged (ledger #404).  Addresses are halfword addresses in the OPS 1/6 memory of the OI-30.17 tape
    # (G16); a cell is written only where it still holds the source default, so a different build is left alone.
    # 2026-12-18, owner: three rows (3 x 25.6 units) lower still, clear of the "-GO" text (OI-30 has more text at the top right than the figures
    # do, so its drawing may well sit lower): TRAJ_B -56 -> -132.8, and the symbol bias with it, 105.5 -> 28.7.
    TRAJ_A, TRAJ_B = 0.565, -132.8
    TRAJ_SYM_DY = 28.7
    TRAJ_BIAS_ADDR, TRAJ_BIAS_WAS = 0x39C44, -491.5
    TRAJ_BEG = [89, -239, 161, 18, 205, 26, 114, 47, 170, -212, 227, -19, 281, 87, 372, 165, 375, 192, 312, 218, 243, 210, -187, -106, -338, -146, 372, 165, 454, 190]
    TRAJ_END = [161, 18, 205, 26, 114, 47, -25, -19, 227, -19, 281, 87, 372, 165, 375, 192, 312, 218, 243, 210, -187, -106, -338, -146, -417, -126, 454, 190, 498, 193]

    @staticmethod
    def ibm_float(x):
        """x as an IBM System/360 single-precision float (the AP-101's SCALAR), as an int."""
        if x == 0:
            return 0
        sign = 0x80000000 if x < 0 else 0
        x, e = abs(float(x)), 0
        while x >= 1.0:
            x /= 16.0
            e += 1
        while x < 1.0 / 16.0:
            x *= 16.0
            e -= 1
        m = int(round(x * (1 << 24)))
        if m >= 1 << 24:
            m >>= 4
            e += 1
        return sign | ((e + 64) << 24) | m

    def adta_h_workaround(self, g16):
        """STALE (checked 2026-12-19): on b35/b37 ITEM 25 DOES take.  The owner's HORIZ SIT shows items 25 and 28 starred in an STS-117 ECAL run, and the
        run's final memory image holds CGNV_BARO_AIF = 1 (AUT) and CGNV_DRAG_AIF = 1 at #PCGNFL1+16C (0xD7C0) with this patch off.  The text below
        describes an early build (b25) and is kept for the history; the patch is not needed.
        FLY_ADTA_H_PATCH=1 (OI-30 builds): SPEC 50 ITEM 25 never reaches GKFHOR on OI-30 (a break at its entry never fires for items 22-27 and
        42-44, while items 3, 4, 28-30 do), so ADTA H stays INHIBIT and the barometric altitude never updates the navigated one.  Write the
        AUT (1) into CGNV_BARO_AIF live, where the ITEM would have put it: #PCGNFL1+16C, 0xD7C0 in the OPS 1/6 memory (G16), 0xC7FA in
        OPS 3's (G3), only where it still holds INHIBIT (2)."""
        if not os.environ.get("FLY_ADTA_H_PATCH"):
            return
        self.patch_memory("%05X 0002 0001\n" % (0xD7C0 if g16 else 0xC7FA), "ADTA H AUT (CGNV_BARO_AIF)")

    def last_entry_state(self):
        """The newest vehdyn-entry line's numbers: h (ft), M, and t."""
        for l in reversed(self.log_text().splitlines()):
            if l.startswith("vehdyn-entry:"):
                f = dict(re.findall(r"(\w+)=([-0-9.]+)", l))
                return {k: float(v) for k, v in f.items() if k in ("t", "h", "M", "alpha", "q")}
        return None

    # THE LANDING'S CREW ACTIONS (STS-134 Entry cue cards; gear-rollout
    # findings): gear ARM at 2000 ft and DN at 300 ft wheel height; the drag
    # chute at main-gear touchdown; brakes once the nose is down and below
    # 120 KGS; the chute off at 60 KGS; wheels stop.  The landing gear and the
    # chute are hardwired (panel F6, F2) -- PASS commands neither.
    GEAR_ARM_FT, GEAR_DN_FT = 2000.0, 300.0
    BRAKES_KGS, CHUTE_JETT_KGS = 120.0, 60.0

    def wheels_and_speed(self, tr):
        """Main-wheel height above the runway (ft) and ground speed (kt): the
        crew's eyes and their airspeed / ground-speed cues, from the truth
        feed (vehdyn_ground_state)."""
        return tr.get("wheel_ft", 1e9), tr.get("gs_kt", 0.0)

    # THE CREW'S LATERAL STEERING ON FINAL (FLY_CREW_LATERAL=1) -- A DISPLAY AID, NOT FLOWN SOFTWARE BEHAVIOUR.
    # An abort's landing has no autoland in the flight rules, and at a field with no MLS (Ben Guerir) PASS's own
    # lateral guidance flies the TACAN-only navigated centreline, which on STS-81 ended 430-700 ft off the true one
    # (nav error on final, not guidance: heading error 0 from X = -42,000 ft, a constant offset all the way down).  A
    # crew sees the runway and corrects.  This stands in for them: on final it presses ROLL/YAW CSS (F2; pitch stays
    # AUTO, so PASS still flies the glideslope and flare), then holds the ground track onto the runway centreline
    # with small bank commands through the RHC, from the TRUTH (position, velocity) and the truth's bank.  The
    # runway it steers to is the site's primary one.  FLY_CREW_* env vars tune it (gain, look-ahead, limits, signs).
    CREW_RW = {"BEN": (0.56036454439163208, -0.13747072219848633, 6.2134990692138672),     # BEN36
               "MRN": (0.6490897536277771, -0.09789806604385376, 3.4877996444702148),      # MRN20
               "ZZA": (0.72716414928436279, -0.018216226249933243, 5.2363996505737305)}    # ZZA30

    def _crew_epoch(self):
        """(year, day of year) of the flight's RNP epoch, which the piloting app turns the truth's M50 position into the Earth's frame
        with.  The rendezvous-family drivers (fly_return.py, fly_undock.py, fly_rndz134.py: FL name 'sts134r') carry their own, set by a
        --mission file (STS-81: 1997, 12); the others take the flight's (FL['rnp'])."""
        R = sys.modules.get("fly_rndz134")
        if R is not None and FL.get("name") == "sts134r" and getattr(R, "RNP", None):
            return tuple(R.RNP)
        return tuple(FL["rnp"])

    def _crew_runway(self):
        """(latitude, longitude, azimuth (rad), height above the ellipsoid (ft)) of the runway PASS lands on, which the piloting app
        steers to.  From the run's own navaids file (YAGPC_NAVAIDS: the 'runway SLOT ID lat lon alt azimuth' lines the simulator's world
        and PASS's tables are written from, tools/landing_sites.py), so any site and either runway: a TAL's site (--abort-site), else
        KSC, runway 33 when FLY_LANDING_RUNWAY or --rtls-runway says so, else 15.  A file with no such runway falls back to CREW_RW."""
        sites = os.path.join(os.path.dirname(PANEL), "yaGPC2", "tools", "sites")
        paths = [os.path.expanduser(os.environ["YAGPC_NAVAIDS"])] if os.environ.get("YAGPC_NAVAIDS") else []
        paths.append(os.path.join(sites, "ksc-navaids.txt"))
        tal = getattr(self.a, "abort", None) == "TAL"
        want = (getattr(self.a, "abort_site", None) or TAL_DEFAULT).upper() if tal else "KSC"
        rw = os.environ.get("FLY_LANDING_RUNWAY") or getattr(self.a, "rtls_runway", None) or "15"
        for path in paths:
            try:
                rows = []
                for l in open(path):
                    p = l.split()
                    if len(p) >= 7 and p[0] == "runway" and p[2].upper().startswith(want):
                        rows.append((int(p[1]), p[2], float(p[3]), float(p[4]), float(p[5]), float(p[6])))
            except (OSError, ValueError):
                continue
            if want == "KSC":
                rows = [r for r in rows if r[1].upper().endswith(rw)]
            if rows:
                slot, name, lat, lon, hft, az = min(rows)
                self.say("crew: the piloting app steers to %s (slot %d of %s): lat %.6f lon %.6f az %.2f deg, %.0f ft"
                         % (name, slot, os.path.basename(path), math.degrees(lat), math.degrees(lon), math.degrees(az), hft))
                return lat, lon, az, hft
        if want in self.CREW_RW:
            lat, lon, az = self.CREW_RW[want]
            self.say("crew: no %s runway in the navaids file; the piloting app uses its built-in one" % want)
            return lat, lon, az, TAL_SITES.get(want, 0.0)
        raise SystemExit("fly_sts134: the piloting app found no runway %s%s in %s" % (want, rw if want == "KSC" else "", ", ".join(paths)))

    def crew_lateral(self, tr, text):
        """The crew's steering this step: roll (and pitch when FLY_CREW_PITCH) pulses go out as ONE script, because the panel plays one
        script at a time and a new play stops the old one (separate roll and pitch scripts cut each other's pulses short)."""
        self._crew_cmds = []
        try:
            self._crew_lateral_step(tr, text)
        finally:
            if self._crew_cmds:
                path = os.path.join(self.a.logs, "crew-rhc.script")
                with open(path, "w") as fh:
                    fh.write("".join(self._crew_cmds))
                crewscript.send_control("play %s" % path, self.base)

    def _crew_lateral_step(self, tr, text):
        """One step of the crew's lateral steering; see CREW_RW's note.  In ROLL/YAW CSS the DAP holds the attitude it is
        left in, so a pulse of RHC roll changes the bank by G x deflection x seconds and then nothing moves it: the law
        is a pulse width -- the bank change wanted, over G, as a pulse of at most 0.5 deflection -- on a bank the steering
        keeps itself (what it has commanded, pulled toward the bank implied by the track's turn rate)."""
        g = lambda n, d: float(os.environ.get("FLY_CREW_" + n, d))
        st = getattr(self, "_crew", None)
        if st is None:
            import fd13_propagator as P
            lat, lon, az, hft = self._crew_runway()
            ry, rd = self._crew_epoch()
            st = self._crew = dict(rnp=P.pass_rnp(ry, rd), W=P.PASS_EARTH_RATE, day=rd, lat=lat, lon=lon, az=az,
                                   engaged=False, t_cmd=0.0, n=0, hist=[], phi=0.0, t_last=None,
                                   o=self._crew_ecef(lat, lon, hft))
            os.environ.setdefault("FLY_CREW_FIELD_MSL_FT", "%g" % hft)       # the pitch law's air density: the field's own height
        wh, kgs = self.wheels_and_speed(tr)
        a = st["W"] * (tr["gmt"] - st["day"] * 86400.0)
        c, s = math.cos(a), math.sin(a)
        r = [x / 0.3048 for x in tr["r"]]
        v = [x / 0.3048 for x in tr["v"]]
        q = [sum(st["rnp"][i][j] * r[j] for j in range(3)) for i in range(3)]
        w = [sum(st["rnp"][i][j] * v[j] for j in range(3)) for i in range(3)]
        p = [c * q[0] + s * q[1], -s * q[0] + c * q[1], q[2]]
        vf = [c * w[0] + s * w[1], -s * w[0] + c * w[1], w[2]]
        vf = [vf[0] + st["W"] * p[1], vf[1] - st["W"] * p[0], vf[2]]
        lat, lon, az = st["lat"], st["lon"], st["az"]
        E = [-math.sin(lon), math.cos(lon), 0.0]
        N = [-math.sin(lat) * math.cos(lon), -math.sin(lat) * math.sin(lon), math.cos(lat)]
        d = [x - y for x, y in zip(p, st["o"])]
        e, n = sum(x * y for x, y in zip(E, d)), sum(x * y for x, y in zip(N, d))
        X, Y = e * math.sin(az) + n * math.cos(az), e * math.cos(az) - n * math.sin(az)       # along, to the right
        ve, vn = sum(x * y for x, y in zip(E, vf)), sum(x * y for x, y in zip(N, vf))
        vx, vy = ve * math.sin(az) + vn * math.cos(az), ve * math.cos(az) - vn * math.sin(az)
        gs = math.hypot(vx, vy)
        t = tr["t"]
        chi = math.degrees(math.atan2(vy, vx))                          # the ground track's angle off the runway, + right
        if "MAIN gear TOUCHDOWN" in text and os.environ.get("FLY_CREW_ROLLOUT") and st["engaged"] and gs > g("YAW_STOP_FPS", 40.0):
            # THE ROLLOUT (needs the nose-wheel steering model, FLY_NWS=1 and the vehdyn that has it): in ROLL/YAW CSS the crew's pedal
            # input (the RPTA, `rhc lh pedal`) is PASS's DRLIM and steers the nose wheel (GCDAER.hal 671-681); the ground track goes onto the
            # centreline with a proportional deflection held for the step
            if t - st.get("t_y", -1e9) >= g("YAW_CYCLE_S", 1.0):
                st["t_y"] = t
                chi_cmd = -math.degrees(max(-0.05, min(0.05, Y / (g("LOOKAHEAD_S", 14.0) * max(gs, 100.0)))))
                dy = max(-g("YAW_MAX", 0.5), min(g("YAW_MAX", 0.5), g("K_YAW", 0.1) * (chi_cmd - chi))) * g("YAW_SIGN", -1.0)
                self.say("crew-lateral rollout: t %.0f X %+.0f Y %+.0f chi %+.2f chi_cmd %+.2f RHC yaw %+.2f gs %.0f ft/s" % (t, X, Y, chi, chi_cmd, dy, gs))
                if abs(dy) >= 0.02:
                    self._crew_cmds.append("+0     rhc lh pedal %.2f %.2f\n" % (dy, g("YAW_CYCLE_S", 1.0) + 0.2))
        if "MAIN gear TOUCHDOWN" in text:
            if st.get("p_on") and not st.get("p_off"):
                st["p_off"] = True                                      # PASS derotates and brakes the rollout in AUTO
                self.play("+0     press pitch_auto_cdr\n", "pitch-auto")
                self.say("crew: PITCH back to AUTO at main-gear touchdown")
            if st.get("engaged") and not st.get("ry_off") and os.environ.get("FLY_CREW_RY_AUTO_AT_TD"):
                st["ry_off"] = True                                     # DEVELOPMENT: PASS's rollout steering instead of an unsteered CSS
                self.play("+0     press ry_auto_cdr\n", "ry-auto")
                self.say("crew: ROLL/YAW back to AUTO at main-gear touchdown (FLY_CREW_RY_AUTO_AT_TD)")
            return          # no steering after touchdown: RHC yaw has no authority on the rollout in the sim (no nose-wheel steering)
        if os.environ.get("FLY_CREW_PITCH") and st["engaged"]:
            self._crew_pitch(st, tr, wh, gs, vf, lat, lon, t, text)
        if gs < 150.0:
            return
        if not st["engaged"]:
            if wh < g("ENGAGE_FT", 9000.0) and -g("ENGAGE_X", 45000.0) < X < 0.0:
                self.play("+0     press ry_css_cdr\n", "ry-css")
                st["engaged"] = True
                st["phi"], st["t_last"] = 0.0, t
                st["hist"] = []
                self.say("crew: ROLL/YAW to CSS on final, pitch stays AUTO (FLY_CREW_LATERAL, a display aid: the crew's visual "
                         "steering) at X %+.0f Y %+.0f ft, %.0f ft wheel height" % (X, Y, wh))
            return
        st["hist"].append((t, chi))
        st["hist"] = [h for h in st["hist"] if t - h[0] <= 6.0]
        if t - st["t_cmd"] < g("CYCLE_SIM_S", 3.0):
            return
        # THE BANK: the newest logged bank (vehdyn-entry, which can be a few seconds old) plus the roll the pulses sent since
        # then are worth (in CSS the DAP holds what it is left with).  The track's turn rate (a coordinated turn:
        # chi' = g tan(phi) / V) is logged for comparison only.
        phi_trk = None
        if len(st["hist"]) >= 3 and st["hist"][-1][0] - st["hist"][0][0] >= 2.5:
            (t0, c0), (t1, c1) = st["hist"][0], st["hist"][-1]
            phi_trk = math.degrees(math.atan(math.radians(c1 - c0) / (t1 - t0) * gs / 32.174))
        ta = ba = None
        for l in reversed(text.splitlines()[-400:]):
            if l.startswith("vehdyn-entry:"):
                m = re.search(r"t=([0-9.]+).*?bank=(-?[0-9.]+)", l)
                if m:
                    ta, ba = float(m.group(1)), float(m.group(2)) * g("BANK_SIGN", 1.0)
                break
        if ta is None:
            return
        G = g("G", 12.0)
        st["phi"] = ba + G * sum(df * max(0.0, min(t, pe) - max(ta, ps)) for ps, pe, df in st.setdefault("pulses", []) if pe > ta)
        st["pulses"] = [pl for pl in st["pulses"] if pl[1] > ta - 1.0]
        fade = min(1.0, wh / g("FADE_FT", 60.0))                       # wings level by the ground
        chi_cmd = -math.degrees(max(-0.12, min(0.12, Y / (g("LOOKAHEAD_S", 8.0) * gs)))) * fade
        pm = g("PHI_MAX", 8.0) if wh > 600.0 else g("PHI_LOW", 4.0)     # little bank while PASS flares (a hard, fast touchdown in 1 of 6 runs)
        phi_cmd = max(-pm, min(pm, g("K_CHI", 3.0) * (chi_cmd - chi)))
        u = (phi_cmd - st["phi"]) / G * g("RHC_SIGN", 1.0)              # deflection-seconds wanted
        st["n"] += 1
        self.say("crew-lateral %d: t %.0f X %+.0f Y %+.0f chi %+.2f chi_cmd %+.2f phi %+.1f (track %s) phi_cmd %+.1f RHC %+.2f s*u wh %.0f"
                 % (st["n"], t, X, Y, chi, chi_cmd, st["phi"], "%+.1f" % phi_trk if phi_trk is not None else "-", phi_cmd, u, wh))
        st["t_cmd"] = t
        if abs(u) < 0.08:
            return
        # half throw at least: below about 0.3-0.4 the RHC is inside its soft stop in CSS and commands no rate (the early
        # small pulses did nothing); the amount is the pulse's DURATION
        dlt = math.copysign(min(1.0, max(0.5, abs(u) / g("PULSE_MAX_S", 2.0))), u)
        dur = min(g("PULSE_MAX_S", 2.0), abs(u) / abs(dlt))
        st["pulses"].append((t, t + dur, dlt * g("RHC_SIGN", 1.0)))
        # no wait for the player; the line goes out with whatever else the crew does this step (crew_lateral's one script)
        self._crew_cmds.append("+0     rhc lh roll %.2f %.2f\n" % (dlt, dur))

    # the sim's lift curve at the flare's Mach numbers (vehdyn-entry logs of landing runs): alpha (deg) -> CL
    _CL_A = (2.0, 4.0, 5.0, 6.0, 7.0, 8.0, 10.0, 12.0, 15.0, 18.0)
    _CL_C = (0.22, 0.305, 0.386, 0.403, 0.442, 0.531, 0.673, 0.830, 1.027, 1.250)

    def _crew_pitch(self, st, tr, wh, gs, vf, lat, lon, t, text):
        """THE CREW'S PREFLARE AND FLARE (FLY_CREW_PITCH=1, with FLY_CREW_LATERAL=1) -- A DISPLAY AID, NOT PASS: flown by the crew model on the pitch axis.
        Measured 2026-12-01, STS-81 TAL to Ben Guerir on TACAN, no GPS, full runs: 5 of 5 touched down at 169-198 kt, sink 1.0-5.9 ft/s.  In PITCH CSS
        the DAP holds the pitch attitude it is left in and PASS no longer flares, so the crew flies the path.  The path follows
        the attitude as an integrator -- gamma' = g (n - 1) / V, n - 1 = CLalpha (alpha - alpha_trim) q / (W/S) -- so the law is
        a cascade: the path angle wanted (the outer glideslope of 19 deg to 1,800 ft, a preflare to a 12 ft/s sink at 300 ft, an
        exponential flare to 2.5 ft/s) gives the path rate wanted, that gives the angle of attack above trim, that gives the
        attitude, and RHC pitch pulses (pulse width, G deg per deflection-second) move the attitude there.  The attitude is
        dead-reckoned: the newest logged alpha plus the path angle then, plus what the pulses since are worth."""
        g = lambda n, d: float(os.environ.get("FLY_CREW_" + n, d))
        U = [math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)]
        hdot = sum(x * y for x, y in zip(U, vf))                         # ft/s, + up
        gam = math.degrees(math.atan2(hdot, gs))
        hist = st.setdefault("ph", [])
        hist.append((t, gam))
        st["ph"] = hist = [h for h in hist if t - h[0] <= 14.0]
        if not st.get("p_on"):
            if wh < g("PITCH_ENGAGE_FT", 5200.0):
                self.play("+0     press pitch_css_cdr\n", "pitch-css")
                st["p_on"], st["t_p"], st["pp"] = True, t, []
                self.say("crew: PITCH to CSS for the preflare and flare (FLY_CREW_PITCH, a display aid) at %.0f ft, gamma %+.1f deg, hdot %+.0f ft/s"
                         % (wh, gam, hdot))
            return
        if t - st["t_p"] < g("CYCLE_P_S", 1.0):
            return
        st["t_p"] = t
        ta = aa = None
        for l in reversed(text.splitlines()[-300:]):
            if l.startswith("vehdyn-entry:"):
                m = re.search(r"t=([0-9.]+).*?alpha=(-?[0-9.]+)", l)
                if m:
                    ta, aa = float(m.group(1)), float(m.group(2))
                    mc = re.search(r"q=([0-9.]+) psf CL=(-?[0-9.]+)", l)
                    st["q_log"], st["cl_log"] = (float(mc.group(1)), float(mc.group(2))) if mc else (None, None)
                    me = re.search(r"elev=(-?[0-9.]+) (-?[0-9.]+) (-?[0-9.]+) (-?[0-9.]+)", l)
                    st["elev_max"] = max(float(x) for x in me.groups()) if me else 0.0
                break
        if ta is None or not hist:
            return
        ga = min(hist, key=lambda h: abs(h[0] - ta))[1]
        G = g("G_P", 3.7)
        th = ga + aa + G * sum(df * max(0.0, min(t, pe) - max(ta, ps)) for ps, pe, df in st["pp"] if pe > ta)
        st["pp"] = [x for x in st["pp"] if x[1] > ta - 1.0]
        alpha = th - gam
        V = max(gs, 150.0)
        gs_ft = V
        alt_ft = wh + g("FIELD_MSL_FT", 1385.0)
        rho = 0.002377 * (1.0 - 6.8756e-6 * alt_ft) ** 4.2559
        q = 0.5 * rho * V * V
        # THE WEIGHT AND THE LIFT CURVE ARE THE VEHICLE'S, NOT BEN'S.  The wing loading is the truth's mass over the wing (2,690 ft2), and the
        # trim alpha -- the one that gives the lift this path needs -- is anchored to the lift coefficient vehdyn logs for the alpha it
        # logs, so a speedbrake still open, a different Mach or a different weight moves it with the vehicle (the BEN table alone put
        # the RTLS's trim 2 deg low: the app never pulled out, 240 kt and 26 ft/s at the runway's foot).  FLY_CREW_WS_PSF /
        # FLY_CREW_NO_ANCHOR restore the old fixed 80 psf and the table's own curve.
        WS = g("WS_PSF", 0.0) or st.get("ws") or 80.0
        if not g("WS_PSF", 0.0) and not st.get("ws_t") or t - st.get("ws_t", -1e9) > 30.0:
            mm = re.findall(r"^vehdyn-state: .* mass_kg=([\d.]+)", self.log_text()[-20000:], re.M)
            if mm:
                st["ws"], st["ws_t"] = float(mm[-1]) * 2.2046226 / 2690.0, t
                WS = g("WS_PSF", 0.0) or st["ws"]
        if os.environ.get("FLY_CREW_QLOG", "1") != "0" and st.get("q_log"):
            q = st["q_log"]                                              # the truth's own dynamic pressure (psf), not the standard-day estimate
        cl0 = WS * math.cos(math.radians(gam)) / q
        A, C = self._CL_A, self._CL_C
        a0 = A[-1] if cl0 >= C[-1] else A[0] if cl0 <= C[0] else next(
            A[k] + (cl0 - C[k]) / (C[k + 1] - C[k]) * (A[k + 1] - A[k]) for k in range(len(A) - 1) if C[k] <= cl0 <= C[k + 1])
        if not os.environ.get("FLY_CREW_NO_ANCHOR") and st.get("cl_log") is not None and aa is not None:
            k0 = max(range(len(A) - 1), key=lambda k: 0.0 if not (A[k] <= aa <= A[k + 1]) else 1.0)
            slope = (C[k0 + 1] - C[k0]) / (A[k0 + 1] - A[k0])          # CL per degree where the vehicle is
            a0 = max(1.0, min(14.0, aa + (cl0 - st["cl_log"]) / max(slope, 0.03)))
        kk = math.degrees(32.174 * g("CLA", 0.07) * q / (WS * V))        # path rate per degree of alpha above trim, deg/s
        hd_gs = -gs_ft * math.tan(math.radians(g("GS_DEG", 19.0)))
        # 2026-12-09 (owner's RTLS: touchdown 166-170 kt at 5-6 ft/s, a bounce, against PASS's 207): the preflare began at 3,000 ft and sank to 20 ft/s at
        # 300 ft, a long shallow glide that drag bled to 400 ft/s (PASS: 480) before the flare, so it touched down at 170 kt with the alpha limit reached.
        # Now 2,200 ft and 34 ft/s (the flare's own schedule at 300 ft, 38, takes over smoothly), and no nose-down pulse in the flare (an under-sink
        # was answered by pushing the nose down, and the next pull-out came too late): RTLS 195 kt 2.5 ft/s with one 0.8 ft/s hop; Ben Guerir 205 kt
        # 0.6 ft/s; Zaragoza 216 kt 0.9 ft/s, no hop.  The old values: FLY_CREW_PF_START_FT=3000 FLY_CREW_PF_SINK=20 FLY_CREW_U_DOWN_FLARE=0.15 FLY_CREW_U_DOWN_CAPPED=0.15.
        pf0, pf1 = g("PF_START_FT", 2200.0), g("PF_END_FT", 300.0)
        hd_pf = -(g("PF_SINK", 34.0) + max(0.0, wh - pf1) / (pf0 - pf1) * (-hd_gs - g("PF_SINK", 34.0)))
        hd_pf = max(hd_gs, hd_pf)
        # the flare: the sink wanted falls linearly with height (TD_SINK at the ground, KF per second of height above; 0.12 since 2026-12-06: at 0.18
        # the flare began about 90 ft up, with the pitch pulses already saturated, and the heavy, fast cases (Zaragoza, Moron, RTLS 33) touched down at 8-11 ft/s;
        # at 0.12 Zaragoza: 3.2 ft/s) -- an
        # exponential in height started too late for a plant that answers in about two seconds (tal70: -18 ft/s at 34 ft)
        hd = max(hd_pf, -(g("TD_SINK", 2.5) + g("KF", 0.12) * wh)) if wh < pf1 else (hd_gs if wh > pf0 else hd_pf)
        hd = min(hd, -g("TD_SINK", 2.5))
        gam_cmd = math.degrees(math.atan2(hd, gs_ft))
        low = wh < g("FLARE_FT", 190.0)             # the flare has its own, faster gains: the preflare's are gentle (a hot loop porpoised)
        gdot_cmd = max(-g("GDOT_MAX", 2.5), min(g("GDOT_MAX", 2.5), (gam_cmd - gam) / (g("T_G_FLARE", 1.6) if low else g("T_G", 2.0))))
        # near the ground a pilot never pushes the nose below the flare attitude: a balloon is held, not pushed over
        a_cmd = max(g("A_MIN_FLARE", 5.0) if low else g("A_MIN", 1.0), min(g("A_MAX", 15.0), a0 + gdot_cmd / kk))
        # and never far from trim: the path rate it can ask for is bounded, so an oscillation cannot grow into a stall (tal81)
        a_cmd = max(a0 - g("A_BELOW", 2.5), min(a0 + g("A_ABOVE", 4.0), a_cmd))
        # the path follows the attitude within about a second, so the attitude must run AHEAD of the path by the rate it is
        # to turn at: a command referred to the present path angle alone lags a ramp by (rate x lag) -- tal65's preflare
        th_cmd = gam + a_cmd + g("T_LEAD_S", 1.2) * gdot_cmd
        u = (g("K_TH_FLARE", 0.8) if low else g("K_TH", 0.6)) * (th_cmd - th) / G
        u = max(-(g("U_DOWN_FLARE", 0.0) if low else g("U_MAX", 0.25)), min(g("U_MAX", 0.25), u))      # nose-down pulses are limited in the flare
        # NO NOSE-UP PULSE WHILE AN ELEVON IS NEAR ITS LIMIT CHECK: PASS annunciates FCS SAT POS when an elevon's feedback passes +12 deg while the
        # Orbiter is in the air (GACLIM.hal); PASS's own flares stay under 9, this app's reached 12-14 (owner's demo-manual6, 2026-12-02)
        # (positive elevon is trailing-edge DOWN, i.e. nose-down: t1b's spikes to 14-16 deg came with NOSE-DOWN pulses, u < 0 -- the first version of this
        # cap blocked u > 0 and did nothing)
        if u < 0.0 and st.get("elev_max", 0.0) >= g("ELEV_CAP", 9.0):
            u = 0.0
        elif u < 0.0 and low:
            u = max(u, -g("U_DOWN_CAPPED", 0.0))
        self.say("crew-pitch: t %.0f wh %.0f hdot %+.1f (cmd %+.1f) gamma %+.2f (cmd %+.2f) alpha %.1f (trim %.1f, cmd %.1f) theta %+.1f (cmd %+.1f) RHC %+.2f s*u q %.0f gs %.0f"
                 % (t, wh, hdot, hd, gam, gam_cmd, alpha, a0, a_cmd, th, th_cmd, u, q, gs))
        if wh < g("HOLD_FT", 10.0):
            return          # the last feet: hold the attitude, do not chase a balloon or a bounce (a pilot does not pump the stick at the ground)
        if abs(u) < 0.05:
            return
        # (no half-throw floor on pitch, unlike roll: small pitch pulses do move the attitude, and a floor made the loop porpoise)
        dlt = math.copysign(min(1.0, max(0.15, abs(u) / g("PULSE_P_S", 1.0))), u)
        dur = min(g("PULSE_P_S", 1.0), abs(u) / abs(dlt))
        st["pp"].append((t, t + dur, dlt))
        self._crew_cmds.append("+0     rhc lh pitch %.2f %.2f\n" % (dlt, dur))

    def crew_pitch_test(self, tr):
        """DEVELOPMENT: measure the pitch response of CSS to RHC pulses on final (FLY_CREW_PITCH_TEST=1): presses PITCH CSS
        below 7,000 ft wheel height, then sends +0.30 for 1 s, -0.30 for 1 s ... every 10 vehicle seconds, and says when."""
        wh = self.wheels_and_speed(tr)[0]
        st = getattr(self, "_pt", None)
        if st is None:
            st = self._pt = dict(on=False, t0=None, n=0)
        t = tr["t"]
        if not st["on"]:
            if wh < 7000.0:
                self.play("+0     press pitch_css_cdr\n", "pitch-css")
                st.update(on=True, t0=t + 4.0)
                self.say("crew-pitch-test: PITCH to CSS at t %.1f, wheel height %.0f ft" % (t, wh))
            return
        if st["n"] < 6 and t >= st["t0"] + 10.0 * st["n"] and wh > 400.0:
            d = 0.30 if st["n"] % 2 == 0 else -0.30
            path = os.path.join(self.a.logs, "crew-pitch.script")
            with open(path, "w") as fh:
                fh.write("+0     rhc lh pitch %.2f 1.0\n" % d)
            crewscript.send_control("play %s" % path, self.base)
            self.say("crew-pitch-test: RHC pitch %+.2f for 1.0 s at t %.1f, wheel height %.0f ft" % (d, t, wh))
            st["n"] += 1

    def _crew_ecef(self, lat, lon, hft):
        a = 6378137.0 / 0.3048
        e2 = 0.00669437999014
        n = a / math.sqrt(1 - e2 * math.sin(lat) ** 2)
        return [(n + hft) * math.cos(lat) * math.cos(lon), (n + hft) * math.cos(lat) * math.sin(lon), (n * (1 - e2) + hft) * math.sin(lat)]

    def land(self):
        """TAEM, approach and landing: PASS flies (MM 305 follows MM 304 by
        itself, autoland in A/L); the crew deploys the gear and the drag
        chute and brakes; until the wheels stop or the time runs out."""
        self.pfd_on_crt2()
        if os.environ.get("FLY_TACAN") and getattr(self.a, "abort", None) in ("RTLS", "TAL", "ECAL"):
            # a TACAN vehicle (OV-104, STS-81): an abort's entry skips entry_ei, where TACAN is put to AUTO (SPEC 50 ITEM 19;
            # INHIBIT is PASS's default), so without this an abort landing flew on inertial navigation alone (STS-81 TAL
            # runs, 2026-11-30: 13,900-41,000 ft short at the TAL site)
            # AND BEFORE 140,000 ft.  Measured 2026-12-03 (yaGPC2 --watch on CGNV_SENSOR_EDIT, N_SEQ_TAC, the TACAN data-good flags,
            # STS-81 TAL): the units' data are good from Mach 8.4 (158 kft), but with TACAN still INHIBIT (display only) PASS counts
            # every nav pass below 140 kft as a missed TACAN fix, N_SEQ_TAC passes 7 near 130 kft and NAV EDIT TAC is annunciated.
            # Keyed at Mach 5 (as before) processing began at 109 kft, after the message.  AUTO at Mach 10 or below avoids it.
            while (self.last_entry_state() or {}).get("M", 99.0) > 10.0:
                self.check_sim()
                time.sleep(2.0)
            item = "2 1" if os.environ.get("FLY_TACAN", "").lower() == "force" else "1 9"       # SPEC 50 item 21 FORCE, 19 AUTO
            self.play("+1     keys SPEC 5 0 PRO\n+8     keys ITEM %s EXEC\n+8     keys RESUME\n" % item, "tacan-auto-land")
            self.script_done("tacan-auto-land", 60)
            self.say("crew: TACAN to AUTO (SPEC 50 ITEM 19) at Mach 10")
        if getattr(self.a, "abort", None) in ("RTLS", "TAL", "ECAL"):
            # an abort's entry flies itself (MM 304 after a TAL's ET SEP; RTLS
            # MM 601-603 then 305): the air data probes at Mach 5, not before
            while (self.last_entry_state() or {}).get("M", 99.0) > 5.0:
                self.check_sim()
                time.sleep(2.0)
        if not getattr(self, "air_data_done", False):    # resumed past V = 7K
            self.play(AIR_DATA, "air-data")
            self.script_done("air-data", 60)
            self.air_data_done = True
            self.adta_h_workaround(getattr(self.a, "abort", None) in ("RTLS", "ECAL"))
            self.say("crew: ADTA PROBES DEPLOY; ADTA H and ADTA to G&C AUT (ITEMS 25 and 28, at the start of LAND)")
        altm = os.environ.get("FLY_ALTM")
        if not altm and os.environ.get("YAGPC_VEHDYN_ATMOS", "") != "us1976":
            altm = ALTM_QNH       # the field's altimeter setting in the simulated atmosphere (see ALTM_QNH), every landing
        if altm and getattr(self.a, "abort", None) in ("RTLS", "TAL", "ECAL"):
            # HORIZ SIT ITEM 9 "ALTM", the landing field's altimeter setting, as entry_ei keys it (PASS's pressure altitude
            # is zero at 29.92 inHg, so with the default a day of 30.2 reads ~300 ft low).  Only a field with no MLS needs
            # it: where MLS covers the end of the approach it corrects the height.  FLY_ALTM is the setting in inHg,
            # e.g. 30.21 (the field's QNH from the day's sounding for the STS-81 TAL to Ben Guerir).
            self.play("+1     keys SPEC 5 0 PRO\n+8     keys ITEM 9 + %s EXEC\n+8     keys RESUME\n"
                      % " ".join(altm), "altimeter-land")
            self.script_done("altimeter-land", 60)
            self.say("crew: HORIZ SIT ITEM 9, altimeter setting %s inHg at the start of LAND" % altm)
        # INCORPORATE FIRST, THEN AUTO.  GPS to NAV AUTO applies the residual edit test, and until nav has been pulled
        # to GPS the ratio is far above 1 (a TAL's nav has had no GPS since the pad): after an I-loaded number of
        # cycles PASS raises NAV EDIT GPS (GLJRCV.hal 494: GPS_RATIO_FLAG on, GPS TO NAV = AUTO, N_RATIOS_ABOVE_LIMIT
        # reached).  The old order here, AUTO (17 s of keystrokes) and only then INCORPORATE, left GPS in AUTO with the
        # ratio above 1 for that long: the message fired when the cycles beat the second script (Win11-native twice,
        # Pi navedit-C and -E; not Pi navedit-D, -F; ledger #360), and ITEM 44 after ITEM 42 ended in FORCE, which is
        # exclusive with AUTO.  The handbook order is force first and AUTO once the ratio is below 1 (JSC-11542 Rev E,
        # 'After the ratio has become less than 1, select AUTO'; ENT/134/FIN FS 3-34, V = 7K: GPS INCORPORATE).
        if os.environ.get("FLY_ECAL_STRAIGHTIN"):
            # THE LOW-ENERGY CREW ACTION FOR A LONG OVERHEAD TURN: SPEC 50 ITEM 6 (ALTERNATE HAC) toggles overhead <-> straight-in (GKFHOR.hal:479-492; PASS only
            # ALERTS with CGGB_OHALRT, GG9GLI.hal:598-603, never downmodes itself); legal only in MM 602/603 (and 101/304/305), so here, after site selection
            self.play("+1     keys SPEC 5 0 PRO\n+8     keys ITEM 6 EXEC\n+8     keys RESUME\n", "straight-in-hac")
            self.script_done("straight-in-hac", 60)
            self.say("crew: ALTERNATE HAC (SPEC 50 ITEM 6) -- straight-in (FLY_ECAL_STRAIGHTIN)")
        sb_presses = int(os.environ.get("FLY_SPDBK_MODE", "0") or 0)
        if sb_presses > 0 and getattr(self.a, "abort", None) in ("ECAL", "TAL", "RTLS"):
            # SPEC 50 ITEM 39 SPDBK per the Ascent Checklist's ECAL LANDING table (runway length + overrun: >= 11,000 ft NOM, 8,500-11,000 ft SHORT,
            # < 8,500 ft ELS; Flight Maps Rev G: Wallops rwy 28 is 7,505 ft): each EXEC steps NOM -> SHORT -> ELS -> NOM (GKFHOR.hal case 13, ITEM 39)
            keys = "+8     keys ITEM 3 9 EXEC\n" + "+4     keys ITEM 3 9 EXEC\n" * (sb_presses - 1)
            self.play("+1     keys SPEC 5 0 PRO\n" + keys + "+8     keys RESUME\n", "spdbk-mode")
            self.script_done("spdbk-mode", 60)
            self.say("crew: SPEC 50 ITEM 39 SPDBK x%d (%s) per the ECAL LANDING table" % (sb_presses, ("SHORT", "ELS")[min(sb_presses, 2) - 1]))
        if getattr(self.a, "gps_to_nav_at_land", False):
            # FORCE (ITEM 44) first, AUTO (ITEM 42) once the ratio is below 1: the order the comment above gives (JSC-11542 Rev E)
            self.play(GPS_INCORPORATE, "gps-incorporate-nav")
            self.script_done("gps-incorporate-nav", 60)
            self.say("crew: GPS INCORPORATE (SPEC 50 ITEM 44) at the start of LAND (--gps-to-nav-at-land)")
            self.wait_sim(12)
            self.play("+1     keys SPEC 5 0 PRO\n+8     keys ITEM 4 2 EXEC\n+8     keys RESUME\n", "gps-to-nav-auto")
            self.script_done("gps-to-nav-auto", 60)
            self.say("crew: NAV GPS to AUTO (SPEC 50 ITEM 42) (--gps-to-nav-at-land)")
        if self.a.incorporate_at_land:
            self.play(GPS_INCORPORATE, "gps-incorporate-land")
            self.script_done("gps-incorporate-land", 60)
            self.say("crew: GPS INCORPORATE at the start of LAND (--incorporate-at-land)")
        if self.a.gps_auto_at_land:
            # an abort's entry skips the V = 7K steps above; flight rules keep autolands out of aborts, but
            # where there is no (or no usable) navaid the autoland needs GPS in navigation: GPS TO NAV AUTO
            self.play("+1     keys SPEC 5 0 PRO\n+8     keys ITEM 4 2 EXEC\n+8     keys RESUME\n", "gps-auto-land")
            self.script_done("gps-auto-land", 60)
            self.say("crew: NAV GPS to AUTO (SPEC 50 ITEM 42) at the start of LAND (--gps-auto-at-land)")
        if self.a.incorporate_at_land:
            self.play(METERING_OVERRIDE, "metering-override-land")
            self.script_done("metering-override-land", 60)
            self.say("crew: SPEC 55 METERING OVERRIDE (--incorporate-at-land)")
        t_end = self.truth()["t"] + self.a.land_time
        last, done = None, set()
        log0 = len(self.log_text())
        stopped_since = None
        pace = [time.time(), self.truth()["t"], 1.0]
        mep_t = 0.0
        page_t, page_n = 0.0, 0     # FLY_MSG_PAGE=SECONDS (dev): MSG RESET every so many sim seconds, to read the fault queue behind the first message
        while True:
            tr = self.truth()
            if os.environ.get("FLY_FAULT_SUMM") and not page_n < 0 and tr["t"] >= float(os.environ["FLY_FAULT_SUMM"]):
                page_n = -1     # FLY_FAULT_SUMM=T (dev): FAULT SUMM once at sim time T, to read every fault PASS has kept
                self.play("+1     keys FAULT_SUMM\n", "fault-summ")
            if os.environ.get("FLY_MSG_PAGE") and tr["t"] - page_t >= float(os.environ["FLY_MSG_PAGE"]):
                page_t, page_n = tr["t"], page_n + 1
                self.play("+1     keys MSG_RESET\n", "msg-page%d" % page_n)
            # THE PACE the simulation is running at now (the owner changes it from the Manager): a press takes about
            # two wall seconds to go in, which is eight sim seconds at 4x, so the gear commands are given from
            # that much higher up (a rate-4 run of 2026-10-28 pressed ARM at 1,692 ft and DN at 66 ft).  This
            # is about command timing only: that run's gear-up touchdown was a dive at 296 kt, which no
            # gear command could have prevented.
            if time.time() - pace[0] >= 3.0:
                pace = [time.time(), tr["t"], max(1.0, (tr["t"] - pace[1]) / (time.time() - pace[0]))]
            k = pace[2]
            if tr["t"] >= t_end:
                self.say("land: time is up")
                return
            wh, kgs = self.wheels_and_speed(tr)
            text = self.log_text()[log0:]
            st = self.last_entry_state()
            if (not ("mep" in done and "ott" in done) and (st or {}).get("M", 99.0) < 6.0
                    and time.time() - mep_t >= 5.0 and wh > 500.0 * k
                    and not (getattr(self.a, "pilot", False) or os.environ.get("FLY_PILOT"))):
                # SW TO MEP: the crew's ITEM 7 (see MEP_FLAG); read every five seconds from Mach 6 down to 500 ft, once
                mep_t = time.time()
                g16 = getattr(self.a, "abort", None) in ("RTLS", "ECAL")
                # each answer has its own switch, so one can be tried without the other: with MEP selected the OTT ST IN may never come
                if os.environ.get("FLY_NO_MEP_RESPONSE"):
                    done.add("mep")
                if os.environ.get("FLY_NO_OTT_RESPONSE"):
                    done.add("ott")
                if "mep" not in done and self.mep_alert(g16):
                    self.play("+1     keys SPEC 5 0 PRO\n+8     keys ITEM 7 EXEC\n+8     keys RESUME\n", "mep")
                    self.script_done("mep", 60)
                    done.add("mep")
                    self.say("crew: SW TO MEP -- SPEC 50 ITEM 7 EXEC (ENTRY POINT to MEP) at %.0f ft, M %.2f" % (wh, st["M"]))
                    self.wait_sim(6)
                    self.say("crew: MEP ALERT now %s (read back from PASS's memory)" % {True: "STILL ON", False: "off", None: "unreadable"}[self.mep_alert(g16)])
                if "ott" not in done and self.ott_alert(g16):
                    self.play("+1     keys SPEC 5 0 PRO\n+8     keys ITEM 6 EXEC\n+8     keys RESUME\n", "ott-st-in")
                    self.script_done("ott-st-in", 60)
                    done.add("ott")
                    self.say("crew: OTT ST IN -- SPEC 50 ITEM 6 EXEC (straight-in) at %.0f ft, M %.2f" % (wh, st["M"]))
                    self.wait_sim(6)
                    self.say("crew: OTT ST IN now %s (read back from PASS's memory)" % {True: "STILL ON", False: "off", None: "unreadable"}[self.ott_alert(g16)])
            if st and st != last:
                last = st
                self.say("land: t=%.0f h=%.0f ft (wheels %.0f) M=%.3f alpha=%.1f q=%.0f GS %.0f kt"
                         % (st["t"], st["h"], wh, st["M"], st.get("alpha", 0), st.get("q", 0), kgs))
            if os.environ.get("FLY_CAPTURE_AT_WHEEL_FT") and "cap" not in done and wh < float(os.environ["FLY_CAPTURE_AT_WHEEL_FT"]):
                done.add("cap")            # DEVELOPMENT: a capture on the way down, to resume a final approach from
                self.snapshot("final")
            pilot = getattr(self.a, "pilot", False) or bool(os.environ.get("FLY_PILOT"))
            if pilot:
                done.update(("arm", "dn", "chute", "brakes", "jett", "nws", "sbtc"))     # the person's, not the script's
            if not pilot and os.environ.get("FLY_CREW_PITCH_TEST") and getattr(self.a, "abort", None) in ("RTLS", "TAL", "ECAL"):
                self.crew_pitch_test(tr)
            if not pilot and os.environ.get("FLY_CREW_LATERAL"):          # the piloting app (pilotmode.py): any landing, abort or not
                self.crew_lateral(tr, text)
            if "arm" not in done and wh < self.GEAR_ARM_FT * k:
                (self.play_nowait if os.environ.get("FLY_CREW_LATERAL") else self.play)("+0     press gear_arm\n", "gear-arm"); done.add("arm")
                self.say("crew: LANDING GEAR ARM at %.0f ft" % wh)
            if "dn" not in done and "arm" in done and wh < self.GEAR_DN_FT * k:
                (self.play_nowait if os.environ.get("FLY_CREW_LATERAL") else self.play)("+0     press gear_dn\n", "gear-dn"); done.add("dn")
                self.say("crew: LANDING GEAR DN at %.0f ft, %.0f KGS" % (wh, kgs))
            if "chute" not in done and "MAIN gear TOUCHDOWN" in text:
                self.play("+0     press chute_arm\n+1     press chute_dpy\n", "chute"); done.add("chute")
                self.script_done("chute", 30)                       # DPY is the +1 s line; the brakes play follows
                self.say("crew: DRAG CHUTE ARM, DPY at main-gear touchdown, %.0f KGS" % kgs)
            if os.environ.get("FLY_SBTC_TEST") and "sbtc" not in done and wh < float(os.environ["FLY_SBTC_TEST"]):
                # DEVELOPMENT: take over the speedbrake with the SBTC slider (sbtc.py), then hold the lever at 50 % / 80 %
                self.play_nowait("+0     sbtc lh takeover 1.5\n+3     sbtc lh set 0.5\n+40    sbtc lh set 0.8\n", "sbtc"); done.add("sbtc")
                self.say("crew: SBTC takeover, lever 50 %% then 80 %% (FLY_SBTC_TEST) at %.0f ft" % wh)
            if os.environ.get("FLY_NWS_NOW") and "nws" not in done:          # DEVELOPMENT: select NWS 1 at once, to see its discretes
                self.play_nowait("+0     switch nws 1\n", "nws-1"); done.add("nws"); self.say("crew: NWS 1 selected at once (FLY_NWS_NOW)")
            if os.environ.get("FLY_NWS") and "nws" not in done and "NOSE gear TOUCHDOWN" in text:
                # NOSE WHEEL STEERING 1 once the nose is down (L2 panel; PASS's NWS command, GCDAER.hal 629-700, needs the mode)
                self.play_nowait("+0     switch nws 1\n", "nws-1"); done.add("nws")
                self.say("crew: NOSE WHEEL STEERING 1 at nose-gear touchdown, %.0f KGS (FLY_NWS)" % kgs)
            if "brakes" not in done and "NOSE gear TOUCHDOWN" in text and kgs < self.BRAKES_KGS:
                if os.environ.get("FLY_TOE_BRAKES"):      # the pedals' brakes (pedals.py), proportional: full on both for 60 s
                    self.play_nowait("+0     brake both %s 60\n" % os.environ["FLY_TOE_BRAKES"], "brakes")
                else:
                    self.play("+0     press brakes_on\n", "brakes")
                done.add("brakes")
                self.say("crew: BRAKES at %.0f KGS" % kgs)
            if "jett" not in done and "chute" in done and kgs < self.CHUTE_JETT_KGS:
                self.play("+0     press chute_jett\n", "chute-jett"); done.add("jett")
                self.say("crew: DRAG CHUTE JETT at %.0f KGS" % kgs)
            if "WITHOUT THE GEAR DOWN" in text:
                self.say("land: ON THE GROUND WITHOUT THE GEAR -- stopping")
                return
            if "dn" in done and "MAIN gear TOUCHDOWN" in text and kgs < 0.5:
                stopped_since = stopped_since or time.time()
                if time.time() - stopped_since > 5.0:
                    for l in text.splitlines():
                        if "TOUCHDOWN" in l:
                            self.say(l.strip())
                    self.say("land: WHEELS STOP")
                    return
            else:
                stopped_since = None
            self.check_sim()
            time.sleep(0.12 if os.environ.get("FLY_CREW_LATERAL") else 0.5)     # the crew's loops want sim-second resolution

    def run(self):
        start = PHASES.index(self.a.from_) if self.a.from_ else 0
        resume = (os.path.join(self.a.logs, FL["name"] + "-" + PHASES[start - 1].lower())
                  if start else None)
        if resume and not os.path.isdir(resume) and PHASES[start - 1] == "TERMINAL":
            # a run made before TERMINAL existed: its COUNT capture is at T-7 s
            resume = os.path.join(self.a.logs, FL["name"] + "-count")
        if self.a.attach:
            self.say("attached to the vehicle already running on port base %d" % self.base)
        else:
            self.start(resume)
        stop = PHASES.index(self.a.to) + 1 if self.a.to else len(PHASES)
        phases = PHASES[start:stop]
        if getattr(self.a, "abort", None) in ("RTLS", "TAL", "ECAL") and "ASCENT" in phases:
            # no orbit: from the abort's ET SEP straight to the landing
            phases = phases[:phases.index("ASCENT") + 1] + (["LAND"] if "LAND" in phases else [])
        if phases and not self.a.attach:
            self.pfd_at_start(phases[0])
        for ph in phases:
            self.say("== %s" % ph)
            getattr(self, ph.lower())()
            self.snapshot(ph.lower())
        if getattr(self.a, "stay", False) and getattr(self, "proc", None) is not None:
            # --stay: the phases are done but the vehicle is left to the owner,
            # who ends it from the Manager (End simulation) or Ctrl-C here
            self.say("done with the phases; the simulation stays up (End simulation in the "
                     "Manager, or Ctrl-C here, ends it)")
            try:
                self.proc.wait()
            except KeyboardInterrupt:
                pass
            return
        # every phase captured: end the simulation, which would otherwise run
        # on to its --duration (hours) holding a core
        crewscript.send_session("quit", self.base)
        self.quit_sent = True
        try:
            self.proc.wait(timeout=120)
        except subprocess.TimeoutExpired:
            self.say("the simulation has not exited 120 s after 'quit'; see %s"
                     % os.path.join(self.a.logs, "simulatePASS.out"))
        self.say("done")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--logs", required=True, help="directory for the logs, scripts and captures")
    ap.add_argument("--port-base", type=int, default=38000)
    ap.add_argument("--stay", action="store_true",
                    help="after the last phase leave the simulation running (the default ends "
                         "it); end it with the Manager's End simulation or Ctrl-C here")
    ap.add_argument("--rate", type=float, default=1.0,
                    help="simulated seconds per wall second (simulatePASS --rt-factor); 2 is "
                         "measured clean for one GPC on orbit")
    ap.add_argument("--tape", required=True, help="the mass-memory volume: T1.mmv or T1-no136.mmv (unpacked from the OI340700-OPS*.7z tapes)")
    ap.add_argument("--portview", action="store_true",
                    help="start portview's out-the-window views (simulatePASS does by default; "
                         "this driver passes --no-portview unless asked, so automated and "
                         "headless runs never render four views in software)")
    ap.add_argument("--count-to", type=float, default=300.0,
                    help="COUNT ends, and is captured, this many seconds before T-0 (default 300); "
                         "--from TERMINAL then restores the stack on the pad with the count running")
    ap.add_argument("--reuplink", action="store_true",
                    help="with --from COUNT: send the DOLILU again before OPS 101")
    ap.add_argument("--to", choices=PHASES,
                    help="stop after this phase (an ascent test needs no OPS 2 or orbit: --to OMS2)")
    ap.add_argument("--from", dest="from_", choices=PHASES[1:],
                    help="resume from the capture the previous phase left")
    ap.add_argument("--g3-from-mm", action="store_true",
                    help="WORKAROUND, not for new flights: disable the G3 archive retrieve "
                         "(DPS UTILITY ITEM 49) before OPS 301, for captures made before "
                         "yaGPC2 c87bce8b6 whose archive is empty (ledger #283)")
    ap.add_argument("--size", type=int, default=384, help="simulatePASS --size: the MDU window size in pixels (default 384)")
    ap.add_argument("--crts", type=int, default=2,
                    help="display units: CRT 1 for the crew's DPS pages (the driver keys there), "
                         "CRT 2 (and 3) for the owner -- the A/E PFD in entry (default 2)")
    ap.add_argument("--land-time", type=float, default=900.0,
                    help="LAND: simulated seconds to fly before giving up (default 900)")
    ap.add_argument("--incorporate-at-land", action="store_true",
                    help="DEVELOPMENT: force a GPS incorporation as LAND starts, for a run "
                         "resumed straight into TAEM, then SPEC 55 METERING OVERRIDE (not in any checklist)")
    ap.add_argument("--attach", action="store_true",
                    help="with --from DEORBIT: drive the vehicle ALREADY RUNNING on --port-base "
                         "(a driver that stopped after sending OPS 301) instead of starting one")
    ap.add_argument("--gps-to-nav-at-land", action="store_true",
                    help="at the start of LAND take GPS to NAV as the handbook gives it: SPEC 50 ITEM 44 (incorporate), a wait for the residual "
                         "ratio to settle, then ITEM 42 (AUTO) -- Ascent Flight Procedures 4.8.3.5.4: where an ECAL site has no MLS, PAPI or "
                         "ball bars the crew may take GPS to NAV (ceiling/visibility, day/night, unfamiliarity are the factors); no metering "
                         "override (that is --incorporate-at-land's development aid)")
    ap.add_argument("--gps-auto-at-land", action="store_true",
                    help="DEVELOPMENT: GPS TO NAV AUTO (SPEC 50 item 42) as LAND starts; an abort's entry otherwise "
                         "never sends the V = 7K GPS steps")
    ap.add_argument("--abort", choices=["RTLS", "TAL", "ATO", "ECAL"],
                    help="ASCENT: on the first engine failure (YAGPC_SSME_FAIL), the crew's "
                         "ABORT MODE rotary and ABORT pb; RTLS and TAL then go from ET SEP "
                         "straight to LAND (give --land-time for the whole entry)")
    ap.add_argument("--pilot", action="store_true",
                    help="a PERSON flies the landing: the scenario setup (TACAN, altimeter setting) stays automatic, but the crew's "
                         "own actions in LAND -- CSS, landing gear, drag chute, brakes, nose-wheel steering, the speedbrake -- are "
                         "left to you (the controls: handcontrollers.py, sbtc.py, pedals.py, the panels).  Ends when the wheels "
                         "stop or --land-time is up.  FLY_PILOT=1 does the same")
    pilotmode.add_argument(ap)
    ap.add_argument("--no-mls", action="store_true",
                    help="switch the landing site's MLS off in the world (its beacons are removed from the YAGPC_NAVAIDS file the run "
                         "uses): the TACAN-and-baro landing.  PASS's table still lists the MLS where the tape has one; it gets "
                         "no valid MLS data, as at a site whose MLS is off.  FLY_NO_MLS=1 does the same")
    ap.add_argument("--abort-site", type=str.upper, metavar="SITE",
                    help="with --abort TAL: the TAL site to land at, any site in the tape's runway table (abort_sites.py lists them: "
                         "ZZA, MRN, FMI, BEN, ...).  The crew chooses it as the checklist's TAL SITE does, SPEC 50 ITEM 40 + the site's "
                         "area at the start of the count (no tape change), and the simulated ground is at that runway's height.  "
                         "Default %s" % TAL_DEFAULT)
    ap.add_argument("--portview-pad", choices=("lc39a", "lc39b", "none"), metavar="PAD",
                    help="with --portview: portview's --pad, the launch pad to draw (default lc39a, STS-134's; "
                         "lc39b for STS-81, whose night launch the pad's searchlights light)")
    ap.add_argument("--portview-site", metavar="SITE",
                    help="with --portview: portview's --site, the landing site whose close-up imagery to load "
                         "(default: portview's own, ksc; with --abort TAL, ksc and the TAL site "
                         "(zza unless --abort-site says otherwise), the one the run begins at first; a list "
                         "names sites to take in turn as the eye moves)")
    ap.add_argument("--portview-textures", choices=("auto", "full", "reduced"), metavar="MODE",
                    help="with --portview: portview's --textures; 'reduced' for a GPU that crashes with the full "
                         "textures (a shared-memory Intel GPU reports no memory size)")
    ap.add_argument("--portview-views", metavar="LIST",
                    help="with --portview: the windows to open, e.g. front,up,left,right "
                         "(portview's default is front alone)")
    ap.add_argument("--layout", metavar="FILE",
                    help="simulatePASS's --layout: put the windows where this layout file says "
                         "once they are up (the Manager's Save then writes to it)")
    ap.add_argument("--station", choices=("fwd", "aft", "all", "auto"), help="simulatePASS --station (default: its own)")
    ap.add_argument("--input", choices=("auto", "both", "joystick", "virtual", "none"), help="simulatePASS --input (default: virtual); none starts no hand controller")
    ap.add_argument("--hc-keys", metavar="FILE", help="simulatePASS --hc-keys: keys that stand in for the hand controllers")
    ap.add_argument("--hold-start", action="store_true",
                    help="bring every window up, hold the vehicle until Enter is pressed in "
                         "this terminal (time to arrange the windows), then fly")
    ap.add_argument("--rtls-runway", choices=["15", "33"], default="15",
                    help="with --abort RTLS: KSC 15 (area 1's primary, PASS's default) or KSC 33, "
                         "which the crew selects on SPEC 50 (ITEM 4) once OPS 6 is up")
    ap.add_argument("--abort-react", type=float, default=5.0,
                    help="with --abort: simulated seconds from the failure to the ABORT pb")
    ap.add_argument("--flight", help="a JSON file of another flight's constants (default STS-134)")
    a = ap.parse_args()
    pilotmode.apply(a)                      # who flies the landing: auto, the piloting app or a person
    if a.abort in ("TAL", "ECAL"):          # vehdyn's ground at the TAL / ECAL runway
        site = a.abort_site or (TAL_DEFAULT if a.abort == "TAL" else "FMH")
        info = abort_sites.find(site)                # the tape's own runway table: the area, the runway's height
        # portview takes the sites in turn as the eye moves (--site ksc,zza): the launch's at KSC, the landing's here;
        # the first is on the GPU at the start, so it is the one the run begins at.  Only sites portview has imagery for
        # (portview/cache/sites/<code>); another site is flown without its own picture.
        # With no imagery installed portview still takes the site, and draws its runway on plain ground.
        if not a.portview_site:
            late = a.from_ and PHASES.index(a.from_) >= PHASES.index("ENTRY")
            a.portview_site = "%s,ksc" % site.lower() if late else "ksc,%s" % site.lower()
        have_site = any(os.path.isdir(os.path.join(PANEL, d, "sites", site.lower())) for d in ("portview/cache", "textures"))
        if not have_site and a.portview:
            print("fly_sts134: NOTE: no imagery of %s is installed (portview/cache/sites/%s), so the out-the-window views show plain "
                  "ground there (with the runway drawn, at Ben Guerir, Moron and Zaragoza).  portview-optional.7z has every TAL site's: copy the current one beside portview.py "
                  "and run python3 portview.py --setup (an older copy of that archive lacks Ben Guerir and Moron)." % (site, site.lower()),
                  flush=True)
        os.environ["YAGPC_GROUND_ALT_FT"] = "%g" % info["alt"]
        print("fly_sts134: TAL to %s (area %d): ground at %g ft above the ellipsoid"
              % (site, info["area"], info["alt"]), flush=True)
    if land_site():                         # vehdyn's ground and the landing aids at the landing site
        os.environ["YAGPC_GROUND_ALT_FT"] = "%g" % land_site()["alt"]
        nv = os.path.join(PANEL, "..", "yaGPC2", "tools", "sites", "%s-navaids.txt" % os.environ["FLY_LANDING_SITE"].strip().lower())
        if os.path.exists(nv):
            os.environ["YAGPC_NAVAIDS"] = os.path.normpath(nv)
        print("fly_sts134: landing at %s: ground %g ft above the ellipsoid, navaids %s"
              % (os.environ["FLY_LANDING_SITE"].upper(), land_site()["alt"], os.environ.get("YAGPC_NAVAIDS")), flush=True)
    if a.flight:
        global EPOCH, T0, GMTLO, OMS2_DTIG
        f = json.load(open(a.flight))
        FL.update(f)
        hms = lambda x: x[0] * 86400 + x[1] * 3600 + x[2] * 60 + x[3]
        EPOCH = f.get("epoch", EPOCH)
        T0 = hms(f["t0"]) if "t0" in f else T0
        GMTLO = hms(f["gmtlo"]) if "gmtlo" in f else GMTLO
        OMS2_DTIG = f.get("oms2_dtig", OMS2_DTIG)
    if oi30_addr.is_oi30():
        # an OI-30 tape: the simulated air data must be encoded with OI-30.17's own ADTA tables (src/adtaair.c, ledger #386)
        os.environ.setdefault("YAGPC_ADTA_RELEASE", "oi30")
    Flight(a).run()


if __name__ == "__main__":
    main()
