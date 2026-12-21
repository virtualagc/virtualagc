#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Visual simulation of Space Shuttle overhead panel O6 (paddle switches).

The GENERAL PURPOSE COMPUTER hardware controls live on panel O6, overhead
of the commander's seat.  This program draws that GPC half of the panel
(the MDM power switches on the left of the physical panel are not yet
included) and lets the controls be operated with the mouse.

It is also the crew panel on the GPC discrete bus, replacing
discretePanel.py: the same UDP multicast set/reset protocol (discretes.py),
the same 250 ms republishing, the same --script language.  EVERY column
drives its own GPC: each computer has its own discrete channel (port 6980
+ GPC ID), so all five columns publish, each on the channel of the GPC it
belongs to.  The per-GPC controls -- MODE, IPL, OUTPUT, BFC ENGAGE -- go
only to that column's computer; the shared IPL SOURCE, BFC CRT, BFC
DISENGAGE and RHC BFC ENGAGE controls are one wire feeding all five, and
are published to each.  --gpc-id names the column the log calls primary
and the channel this panel listens on for mass memory READY.  See "GPC
discrete inputs" below for the bit-by-bit mapping and where each part of
it comes from.

Control changes, and the discrete words they produce, are printed to
stdout.

The figure this layout follows is "GENERAL PURPOSE COMPUTER Hardware
Controls" in the Shuttle Crew Operations Manual (SCOM, USA007587 Rev A,
printed page 2.6-4).  Two rows of that figure are easy to misread:

  * The second row is not a set of slide switches.  Those hatched windows
    are the OUTPUT talkbacks: gray if that GPC may transmit on the
    flight-critical buses, barberpole if it may not.  They are driven by
    GPC output discretes, not by a crew switch of their own: here by each
    GPC's DO bit 7 (I/O ACTIVE TALKBACK), as yaGPC2 publishes it on that
    GPC's channel.  PASS sets it once in RUN.
  * The fifth row is the MODE talkback (RUN, IPL, or barberpole), not a
    control, and likewise driven by the GPC: IPL from DO bit 31 (IPL,
    hardware) while a bootstrap is in, RUN from DO bit 9 (RUN(READY)
    TALKBACK) once the GPC has initialised -- which, after an IPL, is how the
    crew knows the load is complete ("When the talkback goes to RUN, the IPL
    is complete", DPS Workbook USA005350 Rev B), even with the switch still
    in STBY -- and barberpole otherwise, or before the GPC is heard.  Each
    change is logged ("GPC2 MODE tb  BP -> RUN"), and a --script or
    simulatePASS --keys file can wait for one.

The OUTPUT switch itself is the third-row three-position toggle
(BACKUP / NORMAL / TERMINATE).  The MODE switch is the bottom-row
three-position toggle (RUN / STBY / HALT), lever-locked in RUN on the
real hardware; this simulation does not require pulling a lock.

To the right of O6 are the BFC CRT block from panel C3 (DISPLAY ON/OFF
and SELECT 1+2 / 2+3 / 3+1) and the BFC DISENGAGE block from panel F6
(a horizontal two-position toggle; RIGHT disengages the BFS).  Those
follow the highlighted insets on SCOM printed page 2.6-25.

Below the IPL SOURCE tab, in the same column, are two panes that are not
on any one crew panel.  RHC BFC ENGAGE holds the BFS ENGAGE pushbuttons
from the tops of the commander's and pilot's rotational hand controllers.
ACTIVITY has MM1 and MM2 lamps showing the mass memories' own READY
lines as heard on the bus: pane grey (OFF) until a unit's READY is first
heard, then green READY or red BUSY (READY dropped) for good.

To the right of those, a column of its own, are the IDP controls.  Panel
C2's inset (DPS Workbook USA005350 Rev B figure 2-31; Crew Software Interface
USA006083 Rev B sections 2.3-2.5): POWER and MAJ FUNC for IDP/CRT 1, 3 and 2,
in that order left to right, and below them the LEFT and RIGHT IDP/CRT SEL
switches, which say which IDP each forward keyboard talks to (left: 1 or 3;
right: 3 or 2).  Under C2 is panel O6's INTEGRATED DISPLAY PROCESSOR inset,
the four momentary LOAD switches, and under that IDP/CRT 4's POWER and MAJ
FUNC, which in the orbiter are beside the aft keyboard on panel R11 (Crew
Software Interface figure 2-3).  These go to the display processors, not to
the GPCs: see
"The IDP buses" below.

Usage:
    python3 panelO6.py
    python3 panelO6.py --size 512
    python3 panelO6.py --geometry 948x1250+80+20
    python3 panelO6.py --gpc-id 2 --port-base 7900
    python3 panelO6.py --script ipl.script --quit-after 60000
"""

import argparse
import collections
import faulthandler
from collections import OrderedDict
import json
import math
import re
import os
import sys
import select
import socket
import struct
import subprocess
import threading
import time
import tkinter as tk
import tkinter.font as tkfont

import crewscript
import cwaudio
import panelcontrols as PC
import helvetica

# JUST "Panel".  The desktop's task bar labels its button with the window
# title and has room for a few characters, so a long one is indistinguishable
# from its neighbours -- three buttons all reading "Panels O6, C3, F..." tell
# nobody which window is which.  What the panel COLLECTS is documented; the
# title's job here is to be recognised at a glance.
TITLE_BASE = "Panel"
import discretes as D

GPCS = ("GPC1", "GPC2", "GPC3", "GPC4", "GPC5")
N_GPC = 5

POWER_POS = ("ON", "OFF")          # up, down
OUTPUT_POS = ("BACKUP", "NORMAL", "TERMINATE")   # up, mid, down
MODE_POS = ("RUN", "STBY", "HALT")               # up, mid, down
IPL_SOURCE_POS = ("MMU 1", "OFF", "MMU 2")       # up, mid, down
BFC_DISPLAY_POS = ("ON", "OFF")                 # up, down
BFC_SELECT_POS = ("1+2", "2+3", "3+1")          # up, mid, down
BFC_DISENGAGE_POS = ("LEFT", "RIGHT")           # left, right; unlabeled
# The GPC discrete OUTPUT bits that drive O6's talkbacks (IBM numbering;
# SSSRC/BILDNEW5.asm's DO table).  Bit 7 is the I/O ACTIVE talkback.
DO_IO_ACTIVE_TB_BIT = 7
DO_READY_TB_BIT = 9
DO_IPL_TB_BIT = 31
IPL_TO_MODE_TB_GAP = 50  # = the IPL pushbutton's height
MMUS = ("MM1", "MM2")                           # ACTIVITY lamps, left to right
ACTIVITY_STATES = ("OFF", "READY", "BUSY")      # unpowered, green, red
RHCS = ("CDR", "PLT")                           # BFS ENGAGE pushbuttons

# Typical pre-flight: GPC 5 is the BFS computer, OUTPUT in BACKUP.  The
# GPCs start unpowered.  POWER drives no discrete -- the emulator is its own
# process -- so OFF only keeps the OUTPUT talkbacks barberpole.
DEFAULT_POWER = ["OFF"] * N_GPC
DEFAULT_OUTPUT = ["NORMAL", "NORMAL", "NORMAL", "NORMAL", "BACKUP"]
DEFAULT_MODE = ["HALT"] * N_GPC
DEFAULT_IPL_SOURCE = "OFF"
DEFAULT_BFC_DISPLAY = "OFF"
DEFAULT_BFC_SELECT = "1+2"
DEFAULT_BFC_DISENGAGE = "LEFT"     # RIGHT disengages the BFS
DEFAULT_ACTIVITY = ["OFF", "OFF"]
DEFAULT_GPC_ID = 1

# ---- The IDP buses ----------------------------------------------------------
#
# Panel C2 and the O6 IDP LOAD switches are wired to the display processors,
# which MEDS2.py simulates.  They talk to each IDP over its MDU <-> IDP bus,
# _IDPn: UDP multicast on the discrete bus's group, port base + 40 + n,
# big-endian 16-bit words, word 0 a tag.  These are MEDS2's MDU -> IDP tags
# (MDUMsg), the ones its IDP pane and simulatePASS's --keys tokens send; words
# 0xFF00 and up are IDP -> MDU traffic and are ignored here.
#
#     SET_MAJOR_FUNC 0x0001 [mf]    mf 0 PL, 1 GNC, 2 SM, 3 ILLEGAL
#     IDP_LOAD       0x0002         (MEDS2's DEU_LOAD); no words
#     IDP_POWER      0x0003 [on]    1 ON, 0 OFF
#     KYBD_SEL       0x0004 [mask]  bit 0: the LEFT keyboard talks to this
#                                   IDP; bit 1: the RIGHT keyboard does
#
# POWER and MAJ FUNC for IDPs 1-4, and KYBD_SEL for IDPs 1-3, are sent on
# every change and re-asserted every IDP_REPUBLISH_MS, as the discretes are: a
# late-starting MEDS2 gets them within a second.  LOAD goes once, when
# thrown.  And THE PANEL FOLLOWS THE BUS: the same messages from anyone else --
# a --keys token, a MEDS2 window's major function keys -- move the matching
# switch, so the re-assertion never fights them and the picture always shows
# what the IDPs were last told.
IDP_POWER_POS = ("ON", "OFF")                   # up, down
MAJ_FUNC_POS = ("GNC", "SM", "PL")              # up, mid, down

# ---- the ADI switches and the SENSE switch (forward-MDM crew contacts) ----
#
# Unlike everything above, these are not GPC discretes: each is a contact on
# a forward MDM's discrete input card, and PASS reads it as a bit of an FF
# DSCRT word.  They are published on each MDM's HARDWARE SIDE bus, the
# reference's `_FFk_mdmIO` (port base + 100 + k - 1), as datagrams of five
# big-endian halfwords -- op (1 SET, 2 RESET), card type (2, DIH), card << 8
# | channel, count (1), the bits -- which yaGPC2's mdmdev.c ORs into what the
# MDM answers.  Field by field, break before make, as the GPC discretes.
# Bits, cards and units are crew-switches-OPS2.md's, from the flight source:
#   ADI ATTITUDE / RATE / ERROR   DSCRT2 (DIH card 4 ch 1) of FF1 (CDR, F6),
#                                 FF2 (PLT, F8), FF3 (aft, A6U); GDPSWP.hal
#   SENSE -Z / -X (A6U)           DSCRT7 (DIH card 9 ch 1) of FF1, FF2, FF3
#                                 -- three contacts, voted; GR2ORB.hal
#   ATT REF pushbutton            DSCRT11 (DIH card 12 ch 2) bits 7 and 8 of
#                                 the station's MDM -- two contacts; GR2ORB
# Appearance follows SCOM (USA007587 Rev A) printed page 2.7-5, "Commander's
# / Pilot's / Aft ADI Switches and ATT REF Pushbutton on Panel F6 / F8 /
# A6U", and 2.7-7, "SENSE Switch on Panel A6U".
ADI_STATIONS = ("L", "R", "A")                  # CDR F6, PLT F8, aft A6U
ADI_STATION_NAME = {"L": "F6 CDR", "R": "F8 PLT", "A": "A6U AFT"}   # logs
ADI_PANEL = {"L": "F6", "R": "F8", "A": "A6U"}
ADI_UNIT = {"L": 1, "R": 2, "A": 3}
ADI_ATT_POS = ("INRTL", "LVLH", "REF")          # up, mid, down
ADI_LEVEL_POS = ("HIGH", "MED", "LOW")          # up, mid, down (ERROR, RATE)
ADI_FIELDS = ("att", "err", "rate")
ADI_BITS = {"att":  {"INRTL": 0x8000, "LVLH": 0x4000, "REF": 0x2000},
            "rate": {"HIGH": 0x1000, "MED": 0x0800, "LOW": 0x0400},
            "err":  {"HIGH": 0x0200, "MED": 0x0100, "LOW": 0x0080}}
SENSE_POS = ("-Z", "-X")                        # up, down
SENSE_BITS = {"-Z": 0x4000, "-X": 0x2000}
ATT_REF_BITS = 0x0300                           # contacts A and B
DEFAULT_ADI = dict(("%s_%s" % (st, f), "LVLH" if f == "att" else "MED")
                   for st in ADI_STATIONS for f in ADI_FIELDS)
DEFAULT_SENSE = "-Z"
MDM_IO_OFFSET = 100            # _FF1_mdmIO's port offset; FF2-4 follow
MDM_OP_SET, MDM_OP_RESET = 1, 2
MDM_TYPE_DIH = 2
# THE STAR TRACKERS' HARDWIRED SIDE (O6 STAR TRACKER; panelcontrols.py), to
# yaGPC2's startrk.c on the MDM each hangs off: op 4 VALUE, type 7, card 3
# channel 2, one word -- 0x8000 powered, 0x4000 door fully open.
MDM_OP_VALUE = 4
MDM_TYPE_STU = 7
# THE VEHICLE'S HARDWIRED WORD (landing gear, drag chute): the 'hardwired'
# bits of the buttons held (panelcontrols.py), op 4 VALUE, type 8, to FF1.
MDM_TYPE_HW = 8
# THE APDS CONTROL PANEL A7L (panelcontrols.py, the controls' 'apds' bits),
# to yaGPC2's vehdyn.c through mdmdev.c: op 4 VALUE, type 11, two words to
# FF1 -- the switches (bit 0 set: they are the panel's) and the pushbuttons
# held now.  Its lights come back as the vehicle status words, unit 0.
MDM_TYPE_APDS = 11
# THE KU-BAND RADAR'S PANEL (A1U; panelcontrols.py, the controls' 'ku'
# bits), to yaGPC2's kuradar.c: op 4 VALUE, type 9, one word, to FF3.
MDM_TYPE_KU = 9
# The vehicle's own indications (landing gear, drag chute), from yaGPC2's
# mdmdev.c veh_status_publish: filed as unit PC.VEH_UNIT.
MDM_TYPE_VEH = 10
KU_UNIT = 3
STU_UNIT = {"z": 1, "y": 3}                    # -Z on FF1, -Y on FF3
STU_POWERED, STU_DOOR_OPEN = 0x8000, 0x4000
# The doors (TD0216 pp. 3-1 to 3-6): two motors through a differential, 6 s
# end to end with both, 12 s with one; opening needs the tracker's POWER,
# closing does not.  SYS 1 and SYS 2 each drive one motor of BOTH doors.
DOOR_MOTOR_RATE = 1.0 / 12.0                   # of full travel a second, a motor
DOOR_TICK_MS = 200
PLBD_OFFSET = 111               # the payload bay doors' state, once a second and on a change: b'PLBD' + 1 (open) or 0 (closed), for RPOP's drawing
# The -Y door's limit-switch contacts (JSC-12770 Vol 6 B-35; CGBIH1.hal
# 2877-2880): OP on FF1, CL on FF3, DSCRT11 bits 14 and 13.
STRK_Y_DOOR_OP = (1, 11, 0x0004)
STRK_Y_DOOR_CL = (3, 11, 0x0008)
ATT_REF_HOLD_MS = 500          # three GR2 passes at 6.25 Hz, and some

# ---- the ORBITAL DAP pushbuttons (C3 forward, A6U aft) ----------------------
#
# Forward-MDM crew contacts like the ADI switches, published the same way.
# The grid is SCOM printed page 2.13-22's panel C3 and 2.7-28's A6U, which
# are laid out alike: SELECT A B and CONTROL AUTO INRTL LVLH FREE across the
# top; MANUAL MODE below in three rows under TRANSLATION X Y Z and ROTATION
# ROLL PITCH YAW.  Contacts are crew-switches-OPS2.md sections B and C, from
# GPZORB.hal / GR2ORB.hal / CGBIH1.hal: the six top-row buttons have three
# contacts (A and B on one bit of two MDMs, C on another bit of a third),
# the eighteen others two (A and B, ANDed).  Forward A/B are FF1/FF2 and C is
# FF3; aft A/B are FF3/FF4 and C is FF1.  DSCRTn -> (card, channel):
# 6 -> (9, 0), 7 -> (9, 1), 8 -> (9, 2), 11 -> (12, 2).
_DSCRT_CC = {6: (9, 0), 7: (9, 1), 8: (9, 2), 11: (12, 2)}
# (legend, word, mask for contacts A/B, (word, mask) for contact C or None)
DAP_PB = {
    "A":      ("A", 6, 0x0800, (6, 0x0200)),
    "B":      ("B", 6, 0x0400, (6, 0x0100)),
    "AUTO":   ("AUTO", 6, 0x0080, (6, 0x0020)),
    "INRTL":  ("INRTL", 6, 0x0040, (6, 0x0010)),
    "LVLH":   ("LVLH", 7, 0x0004, (11, 0x0002)),
    "FREE":   ("FREE", 7, 0x0002, (11, 0x0001)),
    "PRI":    ("PRI", 7, 0x0800, None),
    "ALT":    ("ALT", 7, 0x0100, None),
    "VERN":   ("VERN", 7, 0x0020, None),
    "ROLL_DISC": ("DISC\nRATE", 7, 0x0400, None),
    "ROLL_PULSE": ("PULSE", 7, 0x0200, None),
    "PITCH_DISC": ("DISC\nRATE", 7, 0x0080, None),
    "PITCH_PULSE": ("PULSE", 7, 0x0040, None),
    "YAW_DISC": ("DISC\nRATE", 7, 0x0010, None),
    "YAW_PULSE": ("PULSE", 7, 0x0008, None),
    "X_NORM": ("NORM", 7, 0x0001, None),
    "X_PULSE": ("PULSE", 8, 0x8000, None),
    "X_SPARE": ("", 8, 0x4000, None),
    "Y_NORM": ("NORM", 8, 0x2000, None),
    "Y_PULSE": ("PULSE", 8, 0x1000, None),
    "LOW_Z":  ("LOW Z", 8, 0x0800, None),
    "Z_NORM": ("NORM", 8, 0x0400, None),
    "Z_PULSE": ("PULSE", 8, 0x0200, None),
    "HIGH_Z": ("HIGH Z", 8, 0x0100, None),
}
# The grid, row by row, columns X Y Z ROLL PITCH YAW (top row: SELECT A B,
# CONTROL AUTO INRTL LVLH FREE).
DAP_GRID = (("A", "B", "AUTO", "INRTL", "LVLH", "FREE"),
            ("X_SPARE", "LOW_Z", "HIGH_Z", "PRI", "ALT", "VERN"),
            ("X_NORM", "Y_NORM", "Z_NORM", "ROLL_DISC", "PITCH_DISC", "YAW_DISC"),
            ("X_PULSE", "Y_PULSE", "Z_PULSE", "ROLL_PULSE", "PITCH_PULSE", "YAW_PULSE"))
DAP_STATIONS = ("FWD", "AFT")
DAP_PANEL = {"FWD": "C3", "AFT": "A6U"}
DAP_UNITS = {"FWD": (1, 2, 3), "AFT": (3, 4, 1)}   # contacts A, B, C
DAP_HOLD_MS = 500             # a scripted press: three GR2 passes, and some
# THE LAMPS, as PASS drives them: forward-MDM discrete OUTPUTS, DOH cards 2
# and 10, channels 1-2 -- C3's through FF1 only, A6U's through FF3 only --
# written whole, RESET then SET, a lamp lit when its SET bit is 1 (GCQORB.hal
# SET_LAMPS 2714-2818, bit map 730-765; aft rotation lamps GPZORB.hal 160,
# 238-264, which also does the -Z sense swap; output buffer CGBOBF.hal 595-
# 621; commands FIOHOS08/FIOHOS11, BCEEQU.asm 334-344).  yaGPC2 sends each
# channel's word as a VALUE record on the MDM's hardware-side bus.
DAP_LAMP_UNIT = {"FWD": 1, "AFT": 3}
DAP_LAMP = {   # button: (card, channel, mask)
    "PRI": (10, 1, 0x4000), "ROLL_DISC": (10, 1, 0x2000), "ROLL_PULSE": (10, 1, 0x1000),
    "ALT": (10, 1, 0x0800), "PITCH_DISC": (10, 1, 0x0400), "PITCH_PULSE": (10, 1, 0x0200),
    "VERN": (10, 1, 0x0100), "YAW_DISC": (10, 1, 0x0080), "YAW_PULSE": (10, 1, 0x0040),
    "X_NORM": (10, 1, 0x0020), "X_PULSE": (10, 1, 0x0010), "X_SPARE": (10, 1, 0x0008),
    "Y_NORM": (10, 1, 0x0004), "Y_PULSE": (10, 1, 0x0002), "LOW_Z": (10, 1, 0x0001),
    "Z_NORM": (10, 2, 0x8000), "Z_PULSE": (10, 2, 0x4000), "HIGH_Z": (10, 2, 0x2000),
    "AUTO": (2, 1, 0x0004), "A": (2, 1, 0x0002), "LVLH": (2, 1, 0x0001),
    "INRTL": (2, 2, 0x1000), "B": (2, 2, 0x0800), "FREE": (2, 2, 0x0400),
}
MDM_OP_VALUE, MDM_TYPE_DOH = 4, 4

# ---- section D: the other switches GR2 reads in OPS 2 and 8 -----------------
#
# crew-switches-OPS2.md section D, checked against the flight source: the
# slow triple-switch words GR2ORB.hal 185-215, CGBIH1.hal 2167-2174, 2489,
# 2752-2819, GSAXFD.hal 134-148.  Contacts are (unit, DSCRT, mask); units 1-4
# are FF1-4 and 5-8 FA1-4, each on its MDM's hardware-side bus.  Appearance
# follows SCOM (USA007587 Rev A): C3 FCS CHANNEL (printed 2.13-44) and OMS
# ENG (2.18-8), O7 MASTER RCS CROSSFEED (2.18-18), F2/F4 BODY FLAP and SPD
# BK/THROT (2.13-39), F3 TRIM RHC/PNL (2.13-41).  On those drawings a legend
# printed above a three-position switch is its up position, one printed down
# its side the middle, and one below it down -- as on BFC CRT SELECT.
_DSCRT_ALL = {1: (4, 0), 2: (4, 1), 3: (4, 2), 4: (6, 0), 5: (6, 1),
              6: (9, 0), 7: (9, 1), 8: (9, 2), 9: (12, 0), 10: (12, 1),
              11: (12, 2), 12: (15, 0), 13: (15, 1)}
_FA_DSCRT = {1: (3, 0), 2: (3, 1), 3: (3, 2)}    # FA DSCRT1-3: DIH card 3
FA_UNIT0 = 4                    # FA k is crew unit 4 + k (yaGPC2 mdmdev.c)
# FCS CHANNEL 1-4 (C3): OVERRIDE / AUTO / OFF, lever-locked; only OVERRIDE
# has contacts -- three per channel, voted (slow triple bits 13-16).
FCS_CH_POS = ("OVERRIDE", "AUTO", "OFF")
FCS_CH_CONTACTS = (((2, 9, 0x8000), (1, 9, 0x8000), (3, 1, 0x4000)),
                   ((2, 1, 0x8000), (3, 1, 0x8000), (4, 1, 0x4000)),
                   ((4, 1, 0x8000), (1, 1, 0x8000), (2, 1, 0x4000)),
                   ((4, 9, 0x8000), (3, 9, 0x8000), (1, 1, 0x4000)))
DEFAULT_FCS_CH = "AUTO"
# OMS ENG LEFT / RIGHT (C3): ARM / ARM/PRESS / OFF, lever-locked.  Two
# contacts each, on the AFT MDMs' DSCRT2: L on FA3/FA1, R on FA4/FA2; bit 7
# ARM/PRESS, bit 8 ARM; OFF is neither.
OMS_SIDES = ("L", "R")
OMS_ENG_POS = ("ARM", "ARM/PRESS", "OFF")
OMS_ENG_UNITS = {"L": (FA_UNIT0 + 3, FA_UNIT0 + 1), "R": (FA_UNIT0 + 4, FA_UNIT0 + 2)}
OMS_ENG_BITS = {"ARM/PRESS": 0x0200, "ARM": 0x0100, "OFF": 0}
DEFAULT_OMS_ENG = "OFF"
# MASTER RCS CROSSFEED (O7): FEED FROM LEFT / OFF / FEED FROM RIGHT, thrown
# sideways, lever-locked.  FF1/2/3 DSCRT11 bit 2 from left, bit 3 from right
# (slow triple bits 19-20; both on holds the last valid value).
XFEED_POS = ("FROM LEFT", "OFF", "FROM RIGHT")    # left, middle, right
XFEED_BITS = {"FROM LEFT": 0x4000, "OFF": 0, "FROM RIGHT": 0x2000}
DEFAULT_XFEED = "OFF"
# TRIM RHC/PNL (F3, one at each end): ENABLE / INHIBIT.  The INHIBIT
# contact, two each: L on FF1/FF2, R on FF3/FF4, DSCRT10 bit 9.
TRIM_SIDES = ("L", "R")
TRIM_POS = ("ENABLE", "INHIBIT")
TRIM_UNITS = {"L": (1, 2), "R": (3, 4)}
TRIM_MASK = 0x0080
DEFAULT_TRIM = "ENABLE"
# BODY FLAP and SPD BK/THROT AUTO/MAN pushbuttons (F2 CDR, F4 PLT): split-
# legend PBIs, momentary, three contacts each.  In OPS 2 docking reuses them
# as post-contact-thrusting arm and activate (GC1ORB.hal 140-262).  Their
# lamps are FF DOH card 10 channel 0, SET bits: bit 5 BODY FLAP, bit 6 SPD
# BK; AUTO on FF1 (CDR) / FF3 (PLT), MAN on FF2 / FF4 (GC1ORB.hal 117-122,
# GPHSBT.hal 183-259, CGBOBF.hal 562-565).
AM_SIDES = ("L", "R")                        # F2 CDR, F4 PLT
AM_PANEL = {"L": "F2", "R": "F4"}
AM_PBS = ("BF", "SB")
AM_ORDER = {"L": ("BF", "SB"), "R": ("SB", "BF")}   # left to right, as printed
AM_CAPTION = {"BF": "BODY FLAP", "SB": "SPD BK/\nTHROT"}
AM_CONTACTS = {("L", "BF"): ((1, 2, 0x0001), (2, 2, 0x0001), (3, 2, 0x0001)),
               ("L", "SB"): ((1, 3, 0x8000), (2, 3, 0x8000), (3, 3, 0x8000)),
               ("R", "BF"): ((2, 10, 0x0001), (3, 10, 0x0001), (4, 10, 0x0001)),
               ("R", "SB"): ((2, 11, 0x8000), (3, 11, 0x8000), (4, 11, 0x8000))}
AM_LAMP = {"BF": 0x0800, "SB": 0x0400}       # card 10 channel 0
AM_LAMP_UNITS = {"L": (1, 2), "R": (3, 4)}   # (AUTO, MAN)
AM_HOLD_MS = 500
MF_NAMES = ("PL", "GNC", "SM", "ILLEGAL")       # MEDS2's major function values
LEFT_SEL_POS = ("1", "3")                       # left, right
RIGHT_SEL_POS = ("3", "2")                      # left, right
C2_IDPS = (1, 3, 2)                             # C2's sets, left to right
N_IDP_C2 = 3                                    # IDP 4's switches are on R11
N_IDP_SW = 4                                    # POWER and MAJ FUNC: C2's and R11's
N_IDP_LOAD = 4
IDP_BUS_OFFSET = 40
IDP_REPUBLISH_MS = 1000
ECHO_WINDOW_S = 0.5      # how long our own datagram's echo is waited for
TAG_SET_MAJOR_FUNC = 0x0001
TAG_IDP_LOAD = 0x0002
TAG_IDP_POWER = 0x0003
TAG_KYBD_SEL = 0x0004
DEFAULT_IDP_POWER = "OFF"
DEFAULT_LEFT_SEL = "1"
DEFAULT_RIGHT_SEL = "2"
MF_RING = "#c0201a"     # an ILLEGAL major function, as MEDS2's pane marks it


def feature_name(kind, index):
    """A control's name for the script's 'circle', from its hit (kind,
    index); crewscript.PANEL_FEATURE accepts exactly these."""
    side = {"L": "left", "R": "right"}
    seat = {"L": "cdr", "R": "plt"}
    if kind in ("power", "output", "mode", "ipl"):
        return "%s%d" % (kind, index + 1)
    if kind in ("fcs",):
        return "fcs%d" % (index + 1)
    simple = {"ipl_source": "iplsource", "bfc_display": "bfcdisplay",
              "bfc_select": "bfcselect", "bfc_disengage": "disengage",
              "xfeed": "xfeed", "sense": "sense"}
    if kind in simple:
        return simple[kind]
    if kind == "rhc":
        return "rhcengage-" + RHCS[index].lower()
    if kind == "kybd_sel":
        return "kybdsel-" + index
    if kind in ("idp_power", "idp_mf", "idp_load"):
        return {"idp_power": "idppower", "idp_mf": "majfunc",
                "idp_load": "idpload"}[kind] + str(index)
    if kind == "adi":
        return "adi-%s-%s" % (index[0].lower(), index[1])
    if kind == "attref":
        return "attref-" + ADI_STATIONS[index].lower()
    if kind == "dap":
        return "dap-%s-%s" % (DAP_PANEL[index[0]].lower(), index[1].lower())
    if kind == "oms":
        return "omseng-" + ("left", "right")[index]
    if kind == "trim":
        return "trim-" + side[index]
    if kind == "am":
        return "%s-%s" % ("bodyflap" if index[1] == "BF" else "spdbk", seat[index[0]])
    if kind == "ctl":
        return index
    return None


def mdm_name(u):
    """A crew unit's MDM: 1-4 are FF1-4, 5-8 FA1-4."""
    return "FA%d" % (u - FA_UNIT0) if u > FA_UNIT0 else "FF%d" % u


def default_major_func():
    """NSTS_MAJOR_FUNC, as MEDS2 reads it (0 PL, 1 GNC, 2 SM, 3 ILLEGAL);
    GNC without it."""
    v = os.environ.get("NSTS_MAJOR_FUNC", "")
    try:
        return int(v) & 3 if v.strip() else 1
    except ValueError:
        return 1


def idp_port(n):
    """IDP n's MDU <-> IDP bus, _IDPn."""
    return D.PORT_BASE + IDP_BUS_OFFSET + int(n)


# yaGPC2's SUB1 datagram (mdmdev.c subsys_publish): "SUB1" then these, big-endian
# doubles, for panel O3 (and MEDS2's OMS/MPS and SPI pages, which take the first 17)
SUBSYS_OFFSET = 110
SUB1_NAMES = ("t", "omsPcL", "omsPcR", "omsHeTKP_L", "omsHeTKP_R", "omsN2TKP_L", "omsN2TKP_R",
              "mpsPc_C", "mpsPc_L", "mpsPc_R", "elLOB", "elLIB", "elRIB", "elROB", "bodyFlapPc",
              "rudderDeg", "speedbrakePc", "aileronDeg", "gmt", "met",
              "rcsP_Lox", "rcsP_Lfu", "rcsP_Fox", "rcsP_Ffu", "rcsP_Rox", "rcsP_Rfu",
              "rcsHe_L", "rcsHe_F", "rcsHe_R", "omsP_Lox", "omsP_Lfu", "omsP_Rox", "omsP_Rfu",
              "qRcs_L", "qRcs_F", "qRcs_R", "qOms_L", "qOms_R")
O3_METER_MAX = 500.0


def sub1_receiver():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    except (AttributeError, OSError):
        pass
    s.bind(("", D.PORT_BASE + SUBSYS_OFFSET))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                 struct.pack("4s4s", socket.inet_aton(D.GROUP), socket.inet_aton(D.IFACE)))
    return s


def dhms(seconds):
    """DDD:HH:MM:SS, as panel O3's mission time and GMT display counts."""
    t = int(max(0.0, seconds))
    return "%03d:%02d:%02d:%02d" % (t // 86400, t % 86400 // 3600, t % 3600 // 60, t % 60)


def mdm_receiver(k):
    """A socket subscribed to FFk's hardware-side bus, for the lamps."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    except (AttributeError, OSError):
        pass
    s.bind(("", D.PORT_BASE + MDM_IO_OFFSET + k - 1))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                 struct.pack("4s4s", socket.inet_aton(D.GROUP),
                             socket.inet_aton(D.IFACE)))
    return s


def idp_receiver(n):
    """A socket subscribed to IDP n's bus, shared with MEDS2's own."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    except (AttributeError, OSError):
        pass
    s.bind(("", idp_port(n)))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                 struct.pack("4s4s", socket.inet_aton(D.GROUP),
                             socket.inet_aton(D.IFACE)))
    return s

# ---- GPC discrete inputs --------------------------------------------------
#
# The bus, wire format and bit map are discretePanel.py's and discretes.py's,
# which carry the reasoning for each field; this is where the controls on
# this panel land in them.  IBM bit numbering, from the most significant end
# of each 32-bit register.  The authority for which crew control drives
# which line is the BFS's own table of them, BFS.SRC/MLIB80/ENTRYS.asm
# ("DIA BIT 0=HALT CMD (FROM PANEL)" ... "13=I/O TERM B (FROM PANEL OR
# CNTLR)"), and for the BFC logic, DPS Familiarization Workbook (USA005351
# Rev C) sections 1.1.2, 8.2 and 13.2.
#
# Only the wired GPC's column is published.  The bus carries no GPC address,
# so every GPC listening on it reads the same lines; wiring a second one
# needs a protocol change, not just a second column.

# Register A.  The MODE switch is one field of three exclusive bits.  IPL is
# not a fourth position of it but a pushbutton that counts only in HALT.
MODE_BITS = {"HALT": 0, "STBY": 1, "RUN": 2}
IPL_BIT = 3
IPL_SOURCE_BITS = {"MMU 1": 4, "MMU 2": 5}       # OFF drives neither
MM_READY_BITS = (6, 7)                           # from the MMUs; observed
# I/O TERM A inhibits MIA channels 10-13 (PL1, PL2, LB1, LB2).  No crew
# control drives it: ENTRYS.asm has "12=I/O TERM A (FROM HDWR=0)" and
# "IO TERM A HARDWARE CONTROL (CLAMPED TO ZERO)", and PASS's self-test
# (MLIB80/STM0.asm) reports ERROR 129, "IOP TERMINATE SWITCH "A" IS ON", if
# it ever reads 1.  Held at 0; a --script can still set it.
TERM_A_BIT = 12
# I/O TERM B inhibits the flight-critical buses, channels 14-17 and 20-23.
# It is the BFC module's output, from this GPC's OUTPUT switch and the
# engage latches -- see PanelO6.term_b().
TERM_B_BIT = 13

# Register B.
GPC_ID_BITS = (0, 1, 2)                          # this GPC's ID, 1-5
BFS_ENGAGE_BITS = (3, 4, 5)                      # one field, all or none
# BFC CRT SELECT, a two-bit field with bit 6 the 2s place.  Workbook 8.2:
# with DISPLAY OFF "both discretes are off", so 0.  Each SELECT position sends
# the FIRST number of its legend: 1+2 sends 1, 2+3 sends 2, 3+1 sends 3.  The
# flight software says so twice.  ARAGPCSW.hal's ARAB_MASK_ARRAY, indexed by
# this value, hands BFS DK1/DK2/DK3 for 1/2/3 before engage and 1+2/2+3/3+1
# after; GPCIPL (GPCRTOPT.asm, CM4POLL) takes the value itself as the DEU to
# drive.  (A 2026-09-11 wiring of 2+3=1, 3+1=2, 1+2=3 is withdrawn.)
CRT_SELECT_BITS = (6, 7)
CRT_SELECT_VALUE = {"1+2": 1, "2+3": 2, "3+1": 3}


def _bits(bits):
    m = 0
    for b in bits:
        m |= D.bit_mask(b)
    return m


def _field(bits, value):
    """Mask for `value` in a field whose first bit is its most significant."""
    m = 0
    for i, b in enumerate(bits):
        if value & (1 << (len(bits) - 1 - i)):
            m |= D.bit_mask(b)
    return m


# Every bit this panel drives, re-asserted on each republish, 1 or 0.
OWNED_A = _bits(list(MODE_BITS.values()) + [IPL_BIT] +
                list(IPL_SOURCE_BITS.values()) + [TERM_A_BIT, TERM_B_BIT])
OWNED_B = _bits(GPC_ID_BITS + BFS_ENGAGE_BITS + CRT_SELECT_BITS)

# Aircraft-panel greys.  Overhead panels are light gull gray with black
# engraved legends, not the dark of a CRT bezel.
C_WINDOW = "#2a2a2a"
C_PANEL = "#c6c3b6"
C_PANEL_HI = "#dddaca"
C_PANEL_LO = "#8e8b7e"
C_INK = "#1b1b1b"
C_INK_DIM = "#3a3a3a"
# The legends of a control not yet connected to PASS (panelcontrols 'via'),
# greyed so that one knows not to heed it (owner, 2026-10-02).
C_INK_UNWIRED = "#8b8879"
# Annunciators lit (the C&W matrix's red and amber; white for the rest).
C_ANN = {"red": "#e8452f", "amber": "#f2a51f", "white": "#f4f0c8", "green": "#5ec85a",
         "blue": "#4f8fe8"}
C_GUARD = "#d9d6c9"
C_GUARD_LO = "#6a675c"
C_SLOT = "#242422"
C_PADDLE = "#eceadf"
C_PADDLE_LO = "#8a877c"
C_PADDLE_GROOVE = "#4a4a46"
C_WELL = "#d9d6cb"     # midway between the pane grey and the paddle cream
C_BEZEL = "#4a4840"
C_TB_GRAY = "#a3a39c"
C_TB_LEGEND = "#f2f0e6"
C_BTN = "#d5d2c6"
C_BTN_DOWN = "#8f8c80"
PBI_LAMP_H = 6                # the space the DAP lamp strip is given (sizes the button)
PBI_LAMP_DRAW_H = 18          # the lamp as drawn: three times that, grown UPWARD (owner, 2026-10-16, then 1.5x more 2026-10-17)
PBI_LAMP_DRAW_W = 2.0 / 3.0   # ... and this fraction of the old width, centred
C_PBI_DARK = "#8a8676"       # a DAP lamp unlit
C_PBI_LIT = "#f4f0c8"        # a DAP lamp lit (to be tuned against photographs)
# ACTIVITY lamps.  Unpowered is the pane grey, so a dark lamp is just its rim.
C_LAMP = {"OFF": C_PANEL, "READY": "#1fbf2a", "BUSY": "#e02418"}# Tk reports no cap height, and its "ascent" is not one (on X11 with
# Nimbus Sans it nearly equals the caps; with Arial it is 1/4 taller).
# Advance widths are reliable, and the Helvetica metric family (Helvetica,
# Arial, Nimbus Sans, Liberation Sans) shares them: every digit is 0.556
# em, and caps are about 0.72 em.  Menlo's digits are 0.602 em and its caps
# 0.730 (both bold faces measured with CoreText; the Helvetica figures come
# out exactly).  A family not listed is taken to be Helvetica's shape.
FONT_EM = {"helvetica": (0.556, 0.72), "menlo": (0.602, 0.730)}


def font_em(family):
    """(digit width, cap height) of family, in ems."""
    return FONT_EM.get(family.lower(), FONT_EM["helvetica"])

# Window margin on every side equals the original top inset.
MARGIN = 28
PANE_GAP = 16          # air between O6 and the C3/F6 stack
C3_W = 236
C2_W = 720             # the IDP column: panel C2 over the O6 IDP LOAD inset
R11_W = 5 + 230 + 5 + 4  # the R11 inset: C2's margins round a 230-wide set
# ENGAGE pushbuttons.  Smaller than IPL's 50: at 50 the pane leaves only
# ~5 px under the IPL SOURCE tab at some --size values; at 40, 15 or more.
PB_SIZE = 50           # EVERY pushbutton: IPL's size (owner, 2026-10-01)
RHC_BTN = PB_SIZE      # was 40; one pushbutton size throughout (owner)
O6_MAIN_RIGHT = 668    # right edge of the O6 main rectangle (IPL tab is below C3/F6)
ADI_COL_W = 340        # the ADI column, right of the IDP column: three full-size
                       # 3-position switches abreast, with their stacked legends
PANEL_TAG_COLOR = "#d0661a"   # the panel numbers in the panes' corners
DAP_COL_W = 470        # the ORBITAL DAP column: six pushbuttons abreast
REF_W = (O6_MAIN_RIGHT + PANE_GAP + C3_W + PANE_GAP + C2_W + PANE_GAP + ADI_COL_W
         + PANE_GAP + DAP_COL_W + MARGIN)   # 2526; 1684 before ADI and DAP
REF_H = 1300           # 1250 before the IPL-to-talkback gap was added
# TEXT SIZE ON macOS.  simulatePASS.py halves a Tk window's --size there,
# because macOS Tk measures in points (two physical pixels on a Retina
# screen) where Linux Tk measures physical pixels.  The text must not shrink
# with it, and the font sizes follow the halved drawing scale, so
# simulatePASS.py passes NSTS_TK_FONT_SCALE=2 to put them back; unset, as on
# Linux, it is 1.  Tk 9 then draws an N-point font at N times `tk scaling`
# (4/3) points, 2.67 physical pixels a point on a Retina screen -- the same
# as the Linux desktop's Xft.dpi 192.  (Tk 8.6 on macOS ignored tk scaling,
# which is what an earlier version of this note said.)
try:
    FONT_SCALE = float(os.environ.get("NSTS_TK_FONT_SCALE") or 1)
except ValueError:
    FONT_SCALE = 1.0
# macOS ROUNDS A WINDOW'S BOTTOM CORNERS -- by about 11 points on macOS 27 --
# and whatever is drawn under them is cut off.  There is no switching that off
# for a window with a title bar, so the drawing is kept clear of them with
# this much of the window's own colour below it.
BOTTOM_MARGIN = 12 if sys.platform == "darwin" else 0
# NSTS_PANEL_FITTRACE=1: log every canvas Configure and every scale, to see
# what a window manager does to the fit and the snug.
FIT_TRACE = bool(os.environ.get("NSTS_PANEL_FITTRACE"))
# THE LEGENDS' TYPEFACE.  Helvetica, except on macOS, where it is Menlo.
# macOS Tk places text only on whole points -- two physical pixels on a
# Retina screen -- and centres each letter on its width rounded up to a whole
# point.  Letters of different widths therefore land up to a pixel and a
# half apart, which shows in the stacked legends (STBY, NORMAL): measured,
# S and Y sat a pixel left of T and B.  A monospaced face gives every letter
# the same width and so the same rounding, and the stacks line up exactly;
# Menlo for every legend, since two faces on one panel would show.  Linux
# and Windows place text on single pixels and need no such thing.  --font, or
# NSTS_PANEL_FONT, names a family anywhere.
FONT_FAMILY = (os.environ.get("NSTS_PANEL_FONT")
               or ("Menlo" if sys.platform == "darwin" else "Helvetica"))
FULL_SIZE = 768        # --size units: 768 is the design (full) window

# Position legends (ON/OFF, BACKUP/NORMAL/TERMINATE, RUN/STBY/HALT,
# MMU 1/2).  Side captions and above/below captions share this size.
SETTING_SIZE = 8


_LOG_T0 = time.monotonic()


def log(msg):
    r"""Log with seconds since this process started.

    The panel's log is the record of what the CREW DID, and until now it
    carried no time -- so "the set voted GPC3 out after I halted it" could be
    asserted but not measured.  Stamped at the END of the line, like cam.py's:
    anything already matching these lines from the start keeps working.
    """
    print("panelO6: %s  [t=%.1f]" % (msg, time.monotonic() - _LOG_T0), flush=True)


# WHERE THE TK THREAD'S TIME GOES.  One thread draws every panel, republishes
# the lamps and runs every scripted release, so one slow callback freezes them
# all: the O3 clock stopped for 33 s, and a scripted button press never showed
# (f75a, the Tk tick 29166 ms late).  _Slow logs any step that takes more than
# NSTS_PANEL_SLOW_MS (default 200); and once a tick is more than
# NSTS_PANEL_STALL_DUMP_S (default 3, 0 = off) overdue, faulthandler writes
# every thread's stack to stdout, which shows what the Tk thread is stuck in.
SLOW_MS = float(os.environ.get("NSTS_PANEL_SLOW_MS", "200"))
STALL_DUMP_S = float(os.environ.get("NSTS_PANEL_STALL_DUMP_S", "3"))


# NSTS_PANEL_TCLTRACE=1: time every Tcl command the Tk thread runs, by command
# (create, font, update, winfo ...), and say where a slow step's time went.
# About a microsecond a call; off unless asked for.
_TCL_TIME = collections.defaultdict(lambda: [0, 0.0])


class _TclTimer(object):
    """Stands in for the interpreter (root.tk): times .call and passes the
    rest through."""

    def __init__(self, tk_):
        self._tk = tk_

    def __getattr__(self, name):
        return getattr(self._tk, name)

    def call(self, *args):
        t0 = time.perf_counter()
        try:
            return self._tk.call(*args)
        finally:
            key = " ".join(str(a) for a in args[:2] if isinstance(a, str))
            key = key if not key.startswith(".") else key.split(" ", 1)[-1] if " " in key else "widget"
            e = _TCL_TIME[key[:30]]
            e[0] += 1
            e[1] += time.perf_counter() - t0


class _Slow(object):
    def __init__(self, what):
        self.what = what

    def __enter__(self):
        self.t0 = time.monotonic()
        _TCL_TIME.clear()

    def __exit__(self, *exc):
        ms = (time.monotonic() - self.t0) * 1000.0
        if ms > SLOW_MS:
            log("SLOW %s: %.0f ms" % (self.what, ms))
            if _TCL_TIME:
                top = sorted(_TCL_TIME.items(), key=lambda kv: -kv[1][1])[:4]
                log("  in Tcl: " + "; ".join("%s x%d %.0f ms" % (k, n, t * 1000.0) for k, (n, t) in top))
        return False


def _active_window():
    try:
        out = subprocess.run(
            ["xprop", "-root", "_NET_ACTIVE_WINDOW"],
            capture_output=True, text=True, timeout=5,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    import re
    m = re.search(r"(0x[0-9a-fA-F]+)", out)
    return m.group(1) if m and int(m.group(1), 16) else None


def _dont_steal_focus(root, mapWindow=True):
    """Map without taking the keyboard.  Best-effort; see discretePanel.py.

    mapWindow=False never maps the window at all, which is what a scripted
    run wants: nobody is looking, and a window that is never mapped cannot
    take the keyboard even for the 400 ms the hand-back below needs.
    """

    def refuse(w):
        try:
            w.configure(takefocus=0)
        except tk.TclError:
            pass
        for child in w.winfo_children():
            refuse(child)

    refuse(root)
    root.bind("<Key>", lambda _e: "break")
    if not mapWindow:
        root.withdraw()
        return
    previous = _active_window()
    root.withdraw()
    root.update_idletasks()
    try:
        subprocess.run(
            ["xprop", "-id", str(root.winfo_id()),
             "-f", "_NET_WM_USER_TIME", "32c",
             "-set", "_NET_WM_USER_TIME", "0"],
            check=False, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        pass
    root.deiconify()

    def give_it_back():
        if not previous:
            return
        try:
            subprocess.run(
                ["wmctrl", "-i", "-a", previous],
                check=False, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            pass

    root.after(400, give_it_back)


def scaled_wh(w, h, size):
    """Pixel size at --size N, where FULL_SIZE (768) is the design window."""
    f = size / float(FULL_SIZE)
    return max(1, int(round(w * f))), max(1, int(round(h * f)))


# THE PANEL WINDOWS: (title, draw method, rough design size).  The design
# size is only where the fit starts; each window is fitted to what it draws.
PANEL_WINDOWS = (
    ("O6", "_draw_win_o6", (1300, 1180)),
    ("C2", "_draw_win_c2", (780, 500)),
    ("R11", "_draw_win_r11", (330, 360)),
    ("C3", "_draw_win_c3", (1050, 620)),
    ("F2", "_draw_win_f2", (260, 190)),
    ("F3", "_draw_win_f3", (250, 300)),
    ("F4", "_draw_win_f4", (260, 190)),
    ("F6", "_draw_win_f6", (660, 400)),
    ("F8", "_draw_win_f8", (400, 390)),
    ("A6U", "_draw_win_a6u", (900, 520)),
    ("O7", "_draw_win_o7", (480, 200)),
)
# WHICH PANELS EACH OPS NEEDS (owner, 2026-10-02): a panel window is shown
# while some display is in an OPS that reads a control on it -- from the
# 2026-10-02 survey of every crew control PASS reads, by load (G16 = OPS 1
# and 6, G2, G3, G8, G9, S2).  O6, C2 and R11 -- FCMBOOT, GPCIPL and OPS 0's
# -- are always up.  Panels not yet built are listed so that adding one is
# only adding its window.  O3 (RCS/OMS PRESS and PRPLT QTY, MISSION TIME) is up
# in every OPS but 9 (owner, 2026-10-11).
# F2 is the always-up MASTER ALARM (its CDR pushbutton; the forward station's), and the aft station has A7 instead:
# only the aft station adds BASE_AFT_PANELS.  A6U, the aft ADI/DAP, is NOT here: nothing reads it before a GNC OPS
# (owner, 2026-11-13), and OPS_PANELS lists it for each of those.
BASE_PANELS = ("O6", "C2", "R11", "F2")
BASE_AFT_PANELS = ("A7",)
OPS_PANELS = {
    ("GNC", 1): ("C3", "O3", "A6U", "F2", "F3", "F4", "F6", "F7", "F8", "O7", "L2", "R2"),
    ("GNC", 6): ("C3", "O3", "A6U", "F2", "F3", "F4", "F6", "F7", "F8", "O7", "L2", "R2"),
    ("GNC", 2): ("C3", "O3", "F2", "F3", "F4", "F6", "F7", "F8", "A6U", "A7L", "O7"),
    ("GNC", 3): ("C3", "O3", "A6U", "F2", "F3", "F4", "F6", "F7", "F8", "O7", "L2"),
    ("GNC", 8): ("C3", "O3", "F2", "F3", "F4", "F6", "F7", "F8", "A6U", "O7", "L2"),
    ("GNC", 9): ("C3", "F7", "L2"),
    ("SM", 2): ("C3", "O3", "F7", "L1", "R2", "R11U", "R13L", "A1R", "A1U", "A8U", "A8L",
                "L12U", "L12L", "L11U"),
    ("SM", 4): ("C3", "O3", "F7", "L1", "R2", "R11U", "R13L", "A1R", "A1U", "L12U", "L12L",
                "L11U"),
}
OPS_HOLD_S = 3.0       # a panel stays this long after its OPS leaves the screens
# THE TWO FLIGHT STATIONS (owner, 2026-10-09): every switch is always there
# and PASS reads them all, but a crew member sees one station's panels -- the
# forward station's, or the aft flight deck's, where rendezvous, docking and
# the RMS were flown.  The aft station's are the A panels and R11 (the aft
# keyboard's IDP/CRT 4 switches); the rest are forward.  The manager's
# STATION row sends 'station fwd|aft|all' (all: both, as before).
def aft_station_panel(name):
    return name.startswith("A") or name == "R11"
# AN OPS TRANSITION SHOWS AN OPS 0 PAGE while the new OPS loads from mass
# memory -- 13 s for OPS 1 -> 2, 30 s for OPS 9 -> 1 -- and following it
# blinked every panel but O6, C2 and R11 out of a recorded video (owner,
# 2026-10-05).  So when nothing but OPS 0 is on the displays and a real OPS
# was there within this long, its panels stay until the next OPS appears.
# Longer than this it is a real return to OPS 0, and the panels follow.
OPS_TRANSITION_S = 120.0
SCREEN_OPS = re.compile(r"^\s*(\d)\d{3}/")

IDP_LOAD_W = 420       # O6's IDP LOAD inset: four switches
R11_W = 300            # R11: IDP/CRT 4's POWER and MAJ FUNC


class PanelWin:
    """One numbered panel's window: its canvas, and the fit and size state
    that used to be the whole panel's.  PanelO6 draws into whichever is
    current (PanelO6.w) through the properties at the end of this file."""

    def __init__(self, app, name, top, draw, ref0, size):
        self.app, self.name, self.top, self.draw, self.ref0 = app, name, top, draw, ref0
        top.title(name)
        top.configure(bg=C_WINDOW)
        if top is not app.root:
            top.protocol("WM_DELETE_WINDOW", top.withdraw)
            import windowLayout
            windowLayout.claim(top)
        w, h = scaled_wh(ref0[0], ref0[1], size)
        self.cv = tk.Canvas(top, bg=C_WINDOW, highlightthickness=0, width=w, height=h)
        if sys.platform == "darwin":
            # AN EDGE DOWN EACH SIDE, in the title bar's colour (the system's,
            # so it follows dark mode): a macOS window has no border of its
            # own, and this one is dark to its edges.  Not along the bottom,
            # where macOS clips its rounded corners through any line.
            for side in ("left", "right"):
                tk.Frame(top, width=1, bg="systemWindowBackgroundColor"
                         ).pack(side=side, fill="y")
        if BOTTOM_MARGIN:
            # In the panes' colour, so the rounded corners cut into what reads
            # as the bottom of the panel, set off by the panes' dark gap.
            tk.Frame(top, height=BOTTOM_MARGIN, bg=C_PANEL).pack(side="bottom", fill="x")
            gap = max(1, int(round(PANE_GAP * size / float(FULL_SIZE))))
            tk.Frame(top, height=gap, bg=C_WINDOW).pack(side="bottom", fill="x")
        self.cv.pack(fill="both", expand=True)
        # A natural size, which the snug then fits to the content at the
        # scale --size gives; main() may replace O6's with --geometry.
        top.geometry("%dx%d" % (w, h))
        self.natural = (w, h)
        self._minsize = (max(80, w // 3), max(60, h // 3))
        top.minsize(*self._minsize)
        self.s, self.ox, self.oy = 1.0, 0.0, 0.0
        self._hits = []
        self._marks = []        # (feature, x1, y1, x2, y2): drawn, not clickable
        self._bp_cache = {}
        self._wh = (0, 0)
        self._fit_passes = 0
        self._fit_grow = 0
        self._fit_bracket = {}
        self._fit_need = {}
        self._fit_moved = False
        self._snugged = 0
        self._measured = False
        self.shown = True
        self.layout_placed = False
        self._snug_set = None
        self._snug_pending = None
        self._cursor_hits = False
        self.rot_geom = {}
        self._ref_w, self._ref_h = ref0
        for ev, fn in (("<ButtonPress-1>", app._on_press),
                       ("<ButtonRelease-1>", app._on_release),
                       ("<Motion>", app._on_motion),
                       ("<Configure>", app._on_configure),
                       ("<Leave>", app._on_leave)):
            self.cv.bind(ev, lambda e, fn=fn: app._in(self, fn, e))


class PanelO6:
    def __init__(self, root, size=FULL_SIZE, gpc_id=DEFAULT_GPC_ID):
        self.root = root
        self._size = size
        self.circle = None      # (feature, colour, diameter): a script's 'circle'
        # A SCRIPT'S 'autocircle': (seconds, colour, diameter) or None, and
        # the circles it has drawn -- {feature: (colour, diameter)} for the
        # controls it moved (each with its timer) and for what a wait is on.
        self.autocircle = None
        self.auto_circles, self._auto_timers, self.wait_circles = {}, {}, {}
        self._circle_missed = None

        self.power = list(DEFAULT_POWER)
        self.output = list(DEFAULT_OUTPUT)
        self.ipl = [False] * N_GPC
        self.mode = list(DEFAULT_MODE)
        self.ipl_source = DEFAULT_IPL_SOURCE
        self.bfc_display = DEFAULT_BFC_DISPLAY
        self.bfc_select = DEFAULT_BFC_SELECT
        self.bfc_disengage = DEFAULT_BFC_DISENGAGE
        self.activity = list(DEFAULT_ACTIVITY)
        self.rhc = [False] * len(RHCS)       # ENGAGE pushbuttons, held down
        self.adi = dict(DEFAULT_ADI)         # "L_att": "LVLH", ...
        self.sense = DEFAULT_SENSE
        self.attref = [False] * len(ADI_STATIONS)   # held down
        self.dap = {st: dict((k, False) for k in DAP_PB) for st in DAP_STATIONS}
        self.dap_lamp = {st: dict((k, False) for k in DAP_PB) for st in DAP_STATIONS}
        self.fcs_ch = [DEFAULT_FCS_CH] * len(FCS_CH_CONTACTS)
        self.oms_eng = dict((sd, DEFAULT_OMS_ENG) for sd in OMS_SIDES)
        self.xfeed = DEFAULT_XFEED
        self.trim_rhc = dict((sd, DEFAULT_TRIM) for sd in TRIM_SIDES)
        self.am = dict(((sd, k), False) for sd in AM_SIDES for k in AM_PBS)  # held
        self.am_lamp = dict(((sd, k), (False, False)) for sd in AM_SIDES for k in AM_PBS)
        # THE TABLE-DRIVEN CONTROLS (panelcontrols.py): switches and rotaries
        # by key -> position, saved and restored; buttons held by key; lamps.
        PC.check()
        self.ctl = dict((k, c["default"]) for k, c in PC.CONTROLS.items()
                        if PC.is_switch(k))
        self.ctl_held = dict((k, False) for k in PC.CONTROLS if PC.is_button(k))
        # A talkback following a switch LATCHES, as the payload would: set
        # by the switch's first position, cleared by its last, left alone
        # by a middle one -- so a momentary ON/-/OFF switch's flag stays up
        # after the switch springs back.
        self.tb_on = {}
        for k, c in PC.CONTROLS.items():
            f = c.get("follows") if c["kind"] == "tb" else None
            if f in PC.CONTROLS:
                self.tb_on[k] = PC.CONTROLS[f].get("default") == PC.positions_of(f)[0]
        # THE STAR TRACKER DOORS: 1.0 fully open, 0.0 fully closed.  Open
        # by default, as they are from post-insertion to deorbit prep.
        self.strk_door = {"y": 1.0, "z": 1.0}
        self._strk_t = None
        # the payload bay doors, closed until the crew's OPEN (instantly: no travel time yet); NSTS_PLBD=open starts them
        # open, for a run from a capture that predates the saved state and was taken on orbit
        self.plbd_door = os.environ.get("NSTS_PLBD", "").lower() == "open"
        self._plbd_n = 0
        self.ctl_lamp = dict((k, False) for k, c in PC.CONTROLS.items() if c.get("lamps"))
        self.ctl_lamp.update((k, (False,) * len(c["halves"]))
                             for k, c in PC.CONTROLS.items() if c.get("halves"))
        # Talkbacks driven by output bits ('states'), not by a switch: the
        # first state whose bits are set, else barberpole.
        # THE C&W ELECTRONICS UNIT'S LATCH AND TONES (panelcontrols.py,
        # MASTER ALARM; cwaudio.py): latched by a rising backup C&W bit,
        # cleared by either MASTER ALARM; the SM alert tone while PASS holds
        # its bit, unless MASTER ALARM was pressed since it rose.
        self.ma_latch = False
        self._cw_bit = self._alert_bit = False
        self.sm_silenced = False
        self.tone_cw = cwaudio.Tone("cw", log)
        self.tone_sm = cwaudio.Tone("sm", log)
        self.tb_state = dict((k, "BP") for k, c in PC.CONTROLS.items()
                             if c["kind"] == "tb" and c.get("states"))
        unconnected = collections.Counter(c["via"] for c in PC.CONTROLS.values()
                                          if c.get("via"))
        for via, n in sorted(unconnected.items()):
            log("%d panel controls are shown but not connected to PASS yet: via %s"
                % (n, via))
        self.latch = [False] * N_GPC         # each GPC's BFC engage latches
        self.term_a = False                  # hardware 0; --script only
        self.wired = gpc_id - 1              # the column that is published
        self._held = None                    # (kind, index) of a held button
        self._user_wait = None               # done() for a script's 'wait user'
        # The IDP controls, indexed by IDP number - 1.
        self.idp_power = [DEFAULT_IDP_POWER] * N_IDP_SW
        self.idp_mf = [default_major_func()] * N_IDP_SW
        self.kybd_sel = {"left": DEFAULT_LEFT_SEL, "right": DEFAULT_RIGHT_SEL}
        self.idp_load = [False] * N_IDP_LOAD
        # Each GPC's own discrete OUTPUT register, as yaGPC2 publishes it on
        # that GPC's channel: None until heard.  The O6 talkbacks are driven
        # from these bits -- see mode_tb().
        self.gpc_out = [None] * N_GPC
        self._tb_shown = ["BP"] * N_GPC
        self._out_tb_shown = ["BP"] * N_GPC

        self._font_cache = {}
        self._rot_columns = {}         # rotary key -> legends in columns
        self._dim = False              # drawing a control not yet connected
        self._ann_size = {}            # (panel, scale) -> an annunciator's size
        self._measure = {}             # (font, text) -> pixel width; (font, None) -> linespace
        # ONE WINDOW PER NUMBERED PANEL (owner, 2026-10-02): titled with the
        # panel's number alone -- O6, C3, F6 ... -- so no corner tag is
        # needed, each placed and sized by a layout under its own role, and
        # each an abstract of its real panel holding only what PASS reads.
        # One process, one switch state, one bus; every window drawn with
        # the same primitives, colours, fonts and control sizes.  O6 is the
        # Tk root: closing it ends the program; closing another hides it.
        self.wins = OrderedDict()
        listed = set(n for n, _d, _r in PANEL_WINDOWS)
        extra = tuple((n, "_draw_win_none", (400, 300)) for n in PC.PANES if n not in listed)
        for name, draw, ref0 in PANEL_WINDOWS + extra:
            top = root if name == "O6" else tk.Toplevel(root)
            self.wins[name] = PanelWin(self, name, top, getattr(self, draw), ref0, size)
        self.w = self.wins["O6"]
        self._placed = False
        # Which windows are up: "ops" follows the OPS on the displays, "all"
        # shows every one (for saving a layout, or looking).  may_map is
        # False for an unattended scripted run, which maps nothing.
        self.panel_mode = "ops"
        self.station = os.environ.get("NSTS_STATION", "all")
        self.may_map = True
        self.layout_path = None
        self._ops_seen = {}            # (major function, OPS) -> last seen
        # A RESTORED VEHICLE'S OPS, until its displays report their own: held
        # (simulatePASS --hold-start) the computer is not running, so no
        # display shows an OPS and only the base panels came up -- the very
        # windows the hold was for arranging were missing (owner,
        # 2026-10-09).  From the capture's panel.json, or NSTS_PANEL_OPS
        # ("GNC,2") for a capture made before it was recorded.
        self._restored_ops = []
        env_ops = os.environ.get("NSTS_PANEL_OPS", "")
        m_env = re.match(r"\s*(GNC|SM|PL)\s*,\s*(\d+)\s*$", env_ops)
        if m_env:
            self._restored_ops = [(m_env.group(1), int(m_env.group(2)))]
        self._real_ops_seen = False
        self._ops_shown = None

        # The startup report is printed by start_bus(), not here: --restore
        # runs between the two, and a report of the DEFAULTS followed by a
        # silent change is worse than no report at all.

        # The discrete bus.  Published on every change and re-asserted every
        # REPUBLISH_MS, because a discrete is a level and the bus is UDP with
        # no replay for a late joiner -- see discretes.py.
        self.sock = D.sender()
        self._published = None
        self._send_failed = False
        # THE BUS IS SERVED FROM ITS OWN THREAD.  The Tk thread waits on the X
        # server whenever it draws, and a saturated X server (Xorg pegged at a
        # full core) kept it from re-asserting for more than yaGPC2's 1.5 s
        # staleness limit -- which held every running GPC at once and broke
        # their common set (yaGPC2 ledger #147, run heldrep).  So the Tk side
        # only says WHAT to publish (_publish) and _pub_loop does ALL the
        # sending, which also keeps each RESET/SET pair in order.
        self._pub_lock = threading.Lock()
        self._pub_columns = None
        self._pub_crew = None
        self._crew_published = None
        self._pub_stu = None
        self._stu_published = None
        self._pub_wake = threading.Event()
        self._tick_last = None
        threading.Thread(target=self._pub_loop, daemon=True).start()
        # NSTS_PANEL_STALL=<start s>,<seconds>: A TEST OF _pub_loop.  One tick
        # holds the Tk thread that long, as a busy X server would.
        stall = os.environ.get("NSTS_PANEL_STALL", "")
        try:
            a, b = stall.split(",")
            self._stall = (time.monotonic() + float(a), float(b))
        except ValueError:
            self._stall = None
        log("publishing all %d GPCs' discretes on %s:%d-%d every %d ms"
            % (N_GPC, D.GROUP, D.gpc_port(1), D.gpc_port(N_GPC),
               D.REPUBLISH_MS))
        # Mass memory READY, heard by a listener thread and picked up on the
        # Tk side by _tick(): the last level per unit, or None if never.
        self._rx_lock = threading.Lock()
        self._mm_heard = [None] * len(MM_READY_BITS)
        threading.Thread(target=self._listen, daemon=True).start()
        threading.Thread(target=self._listen_out, daemon=True).start()
        # The IDP buses; see "The IDP buses" above.  What the listener hears
        # waits in _idp_rx for the Tk side; what we sent waits in _idp_sent
        # so that its own echo is not mistaken for someone else's command.
        self.idp_sock = D.sender()
        self._idp_rx = []
        self._idp_sent = []
        self._idp_send_failed = False
        log("IDP controls on %s:%d-%d, re-asserted every %d ms"
            % (D.GROUP, idp_port(1), idp_port(N_IDP_LOAD), IDP_REPUBLISH_MS))
        # Bound here, before the first publish, so that publish's own echo
        # is heard and struck off rather than left to eat a later command.
        self._idp_socks = {}
        for n in range(1, N_IDP_SW + 1):
            try:
                self._idp_socks[idp_receiver(n)] = n
            except OSError as e:
                log("cannot listen on IDP%d's bus: %s" % (n, e))
        threading.Thread(target=self._listen_idp, daemon=True).start()
        # The DAP lamps: what yaGPC2 says PASS wrote to FF1's and FF3's
        # output cards, waiting in _mdm_out for the Tk side.
        self._mdm_out = {}
        threading.Thread(target=self._listen_mdm, daemon=True).start()
        # Panel O3's values: the vehicle model's, from yaGPC2's SUB1 datagram
        self.sub1 = {}
        self._sub1_shown = None
        threading.Thread(target=self._listen_sub1, daemon=True).start()
        # NOTHING IS PUBLISHED YET -- see start_bus(), which main() calls.

    # ---- the BFC modules --------------------------------------------------
    #
    # Workbook 13.2.1.  The OUTPUT switches set two inputs of each GPC's BFC
    # module: BFC GPC SELECT and BFC SELECT OFF.  An ENGAGE pushbutton sets
    # the module's latches unless SELECT OFF or the F6 DISENGAGE switch is
    # clearing them; the latches are the GPC's three ENGAGE discretes, and
    # I/O TERM B is the latches EXCLUSIVE-OR BFC GPC SELECT.  So before an
    # engage a PASS GPC in NORMAL may transmit and the BFS in BACKUP may not,
    # after one it is the other way round, and a GPC in TERMINATE never may.
    # The workbook's three contacts per button and "3 of 3" voting guard
    # against failed electronics, which are not simulated, so one latch per
    # module stands for all six.

    def _backup_gpc(self):
        """Only the highest-numbered GPC in BACKUP is the BFS GPC."""
        for i in reversed(range(N_GPC)):
            if self.output[i] == "BACKUP":
                return i
        return None

    def _bfc_gpc_select(self, i):
        return self.output[i] == "TERMINATE" or i == self._backup_gpc()

    def _bfc_select_off(self, i):
        # "whenever all GPCs are in NORMAL or TERMINATE", and for a GPC in
        # TERMINATE -- so there is no engage with no BFS to engage.
        return self.output[i] == "TERMINATE" or self._backup_gpc() is None

    def _update_latches(self):
        before = list(self.latch)
        disengage = self.bfc_disengage == "RIGHT"
        pressed = any(self.rhc)
        for i in range(N_GPC):
            if disengage or self._bfc_select_off(i):
                self.latch[i] = False
            elif pressed:
                self.latch[i] = True
        if self.latch != before:
            on = [GPCS[i] for i in range(N_GPC) if self.latch[i]]
            log("BFC ENGAGE latches  %s" % (" ".join(on) if on else "clear"))

    def term_b(self, i):
        return self.latch[i] != self._bfc_gpc_select(i)

    # ---- talkbacks: driven by each GPC's discrete outputs ------------------

    def output_tb(self, i):
        """GRAY when the GPC can command the flight-critical buses, else BP.

        DPS Workbook (USA005350 Rev B) 2.x: "A discrete output from the GPC
        drives the talkback to gray if output is enabled, and the talkback
        goes barberpole (bp) if it is not (I/O TERM B set or the GPC not in
        RUN)."  That output is DO bit 7, I/O ACTIVE TALKBACK; yaGPC2 run
        verify-tb saw PASS set it 2.4 s after the switch reached RUN."""
        out = self.gpc_out[i]
        if out is not None and out & D.bit_mask(DO_IO_ACTIVE_TB_BIT):
            return "GRAY"
        return "BP"

    def _ipl_live(self, i):
        """The IPL pushbutton does something only in HALT."""
        return self.ipl[i] and self.mode[i] == "HALT"

    def mode_tb(self, i):
        """RUN, IPL or barberpole, driven by the GPC, not by the switch.

        DPS Workbook (USA005350 Rev B) 2.x: the OUTPUT and MODE talkbacks "are
        driven directly from GPC output discretes"; 3.x: "The MODE talkback
        goes to IPL while the initialization software is loaded ... When the
        talkback goes to RUN, the IPL is complete."  The bits are the GPC's DO
        register (SSSRC/BILDNEW5.asm): 9 RUN(READY) TALKBACK, which FCMSWMON
        sets when the load is complete, and 31 IPL (HDWR).  A GPC nobody has
        heard from is barberpole, as an unpowered one is."""
        out = self.gpc_out[i]
        if out is None:
            return "BP"
        if out & D.bit_mask(DO_IPL_TB_BIT):
            return "IPL"
        if out & D.bit_mask(DO_READY_TB_BIT):
            return "RUN"
        return "BP"

    def _dump_state(self, why):
        log(why)
        for i, name in enumerate(GPCS):
            log("  %s  POWER=%-3s  OUTPUT=%-9s  MODE=%-4s  IPL=%s  "
                "OUT-tb=%s  MODE-tb=%s%s"
                % (name, self.power[i], self.output[i], self.mode[i],
                   "ON" if self.ipl[i] else "OFF",
                   self.output_tb(i), self.mode_tb(i),
                   "  (primary)" if i == self.wired else ""))
        log("  IPL SOURCE=%s" % self.ipl_source)
        log("  BFC CRT DISPLAY=%s  SELECT=%s" %
            (self.bfc_display, self.bfc_select))
        log("  BFC DISENGAGE=%s" % self.bfc_disengage)
        log("  RHC BFC ENGAGE  %s" % "  ".join(
            "%s=%s" % (r, "ON" if h else "OFF") for r, h in zip(RHCS, self.rhc)))
        log("  ACTIVITY  %s" % "  ".join(
            "%s=%s" % (m, a) for m, a in zip(MMUS, self.activity)))
        for n in list(C2_IDPS) + [4]:
            log("  IDP/CRT %d  POWER=%s  MAJ FUNC=%s"
                % (n, self.idp_power[n - 1], MF_NAMES[self.idp_mf[n - 1]]))
        log("  IDP/CRT SEL  LEFT=%s  RIGHT=%s"
            % (self.kybd_sel["left"], self.kybd_sel["right"]))

    # ---- the discrete bus -------------------------------------------------

    def discretes(self, w=None):
        """Registers A and B as the GPC in column `w` should read them.

        Defaults to the highlighted column.  Each computer has its own
        discrete channel, so every column is published on its own -- the
        per-GPC state (mode, IPL, BFC latch, I/O TERMINATE B) differs by
        column, while the panel-wide switches (IPL SOURCE, I/O TERMINATE A,
        the BFC CRT select) are the same wire feeding all five.

        Only the OWNED_A / OWNED_B bits mean anything; the rest belong to
        other devices.
        """
        if w is None:
            w = self.wired
        a = D.bit_mask(MODE_BITS[self.mode[w]])
        if self._ipl_live(w):
            a |= D.bit_mask(IPL_BIT)
        if self.ipl_source in IPL_SOURCE_BITS:
            a |= D.bit_mask(IPL_SOURCE_BITS[self.ipl_source])
        if self.term_a:
            a |= D.bit_mask(TERM_A_BIT)
        if self.term_b(w):
            a |= D.bit_mask(TERM_B_BIT)
        b = _field(GPC_ID_BITS, w + 1)
        if self.latch[w]:
            b |= _field(BFS_ENGAGE_BITS, 0b111)
        b |= _field(CRT_SELECT_BITS, self.crt_value())
        return a, b

    def crt_value(self):
        if self.bfc_display != "ON":
            return 0
        return CRT_SELECT_VALUE[self.bfc_select]

    def start_bus(self):
        """Begin publishing: the first IDP assertion, the IDP re-assert timer,
        and the Tk tick that drives _publish.

        NOT CALLED FROM __init__, WHICH IS THE WHOLE POINT.  Constructing a
        panel used to put its DEFAULTS on the bus immediately -- every GPC
        POWER OFF and MODE HALT within one REPUBLISH_MS, every IDP POWER OFF
        within IDP_REPUBLISH_MS -- and _pub_loop then re-asserted them every
        250 ms.  Against a running vehicle that is not a stale reading, it is
        a command: it halts every computer and powers off every display,
        within a quarter second of the window appearing.

        It never showed before because a panel was only ever built at the
        start of a run, when OFF and HALT were the truth.  A restored
        simulation is the case where the panel comes up second, and there the
        constructor's defaults would destroy the machine it was meant to
        drive.  So construction is now silent, --restore seeds the switches
        from the snapshot, and only then does anything reach the bus.
        """
        self._dump_state("startup")
        self._idp_publish()
        self.root.after(IDP_REPUBLISH_MS, self._idp_tick)
        self.root.after(DOOR_TICK_MS, self._strk_tick)
        self._tick()

    def door_tb(self, sd):
        """A star tracker door's talkback: OP, CL, or barberpole between."""
        p = self.strk_door[sd]
        return "OP" if p >= 1.0 else "CL" if p <= 0.0 else "BP"

    def _plbd_send(self):
        try:
            self.sock.sendto(b"PLBD" + bytes([1 if self.plbd_door else 0]), (D.GROUP, D.PORT_BASE + PLBD_OFFSET))
        except OSError:
            pass

    def _strk_tick(self):
        """Tk tick: move the star tracker doors as their motors drive them."""
        self._plbd_n += 1
        if self._plbd_n % max(1, 1000 // DOOR_TICK_MS) == 0:
            self._plbd_send()
        now = time.monotonic()
        dt = 0.0 if self._strk_t is None else min(now - self._strk_t, 1.0)
        self._strk_t = now
        changed = False
        for sd in ("y", "z"):
            powered = self.ctl.get("strk_pwr_" + sd) == "ON"
            sys_pos = [self.ctl.get("strk_door_sys%d" % n) for n in (1, 2)]
            rate = DOOR_MOTOR_RATE * ((sum(p == "OPEN" for p in sys_pos) if powered else 0)
                                      - sum(p == "CLOSE" for p in sys_pos))
            if rate == 0.0:
                continue
            was = self.door_tb(sd)
            self.strk_door[sd] = min(1.0, max(0.0, self.strk_door[sd] + rate * dt))
            now_tb = self.door_tb(sd)
            if now_tb != was:
                log("STAR TRACKER -%s DOOR  %s -> %s" % (sd.upper(), was, now_tb))
                changed = True
        if changed:
            self._publish()
            self.redraw()
        self.root.after(DOOR_TICK_MS, self._strk_tick)

    def hw_word(self):
        """The hardwired word: every held button's 'hardwired' bit."""
        w = 0
        for key, c in PC.CONTROLS.items():
            hw = c.get("hardwired")
            if not hw:
                continue
            if isinstance(hw, dict):                     # a switch: its position's bits
                w |= hw.get(self.ctl.get(key), 0)
            elif self.ctl_held.get(key):                 # a button: while held
                w |= hw
        return w

    def apds_words(self):
        """A7L: (switches | 1, pushbuttons held) from the controls' 'apds' bits."""
        sw, pb = 0x0001, 0
        for key, c in PC.CONTROLS.items():
            a = c.get("apds")
            if a is None:
                continue
            if isinstance(a, dict):                      # a switch: its position's bits
                sw |= a.get(self.ctl.get(key), 0)
            elif self.ctl_held.get(key):                 # a button: while held
                pb |= a
        return sw, pb

    def ku_word(self):
        """The Ku-band radar's panel word: each A1U control's 'ku' bits."""
        w = 0
        for key, c in PC.CONTROLS.items():
            ku = c.get("ku")
            if ku:
                w |= ku.get(self.ctl.get(key), 0)
        return w

    def stu_words(self):
        """What the star trackers' hardwired side tells yaGPC2: (unit, word)."""
        return [(STU_UNIT[sd], (STU_POWERED if self.ctl.get("strk_pwr_" + sd) == "ON" else 0)
                 | (STU_DOOR_OPEN if self.strk_door[sd] >= 1.0 else 0))
                for sd in ("z", "y")]

    # The switch positions, and nothing else.  A panel is a set of switches;
    # everything else it shows is either momentary (IPL, the RHC ENGAGE
    # pushbuttons), derived (the BFC latches, from _update_latches), or heard
    # from the bus and therefore re-heard within a tick of coming up
    # (activity, gpc_out).  Saving those would restore a picture; saving
    # these restores the thing that DRIVES the vehicle.
    SWITCHES = ("power", "output", "mode", "ipl_source", "bfc_display",
                "bfc_select", "bfc_disengage", "idp_power", "idp_mf",
                "kybd_sel", "adi", "sense", "fcs_ch", "oms_eng", "xfeed",
                "trim_rhc", "ctl")

    # WHAT EACH SWITCH IS ALLOWED TO BE.  redraw() finds a control's position
    # with POS.index(value), so a value that is merely unexpected raises
    # ValueError from deep inside the drawing code -- "tuple.index(x): x not
    # in tuple", naming neither the switch nor the file it came from.  These
    # are the same tuples redraw() uses, checked at the point where the bad
    # value actually entered.
    CHOICES = {"power": POWER_POS, "output": OUTPUT_POS, "mode": MODE_POS,
               "ipl_source": IPL_SOURCE_POS, "bfc_display": BFC_DISPLAY_POS,
               "bfc_select": BFC_SELECT_POS, "bfc_disengage": BFC_DISENGAGE_POS,
               "idp_power": IDP_POWER_POS, "idp_mf": tuple(range(len(MF_NAMES))),
               "kybd_sel": {"left": LEFT_SEL_POS, "right": RIGHT_SEL_POS},
               "adi": dict(("%s_%s" % (st, f),
                            ADI_ATT_POS if f == "att" else ADI_LEVEL_POS)
                           for st in ADI_STATIONS for f in ADI_FIELDS),
               "sense": SENSE_POS, "fcs_ch": FCS_CH_POS,
               "oms_eng": dict((sd, OMS_ENG_POS) for sd in OMS_SIDES),
               "xfeed": XFEED_POS,
               "trim_rhc": dict((sd, TRIM_POS) for sd in TRIM_SIDES),
               "ctl": dict((k, PC.positions_of(k)) for k in PC.CONTROLS
                           if PC.is_switch(k))}

    @classmethod
    def _bad_value(cls, name, value, key=None):
        """None if the value is a legal position, else why it is not."""
        allowed = cls.CHOICES[name]
        if key is not None:
            allowed = allowed[key]
        if value in allowed:
            return None
        return "%s is %r, not one of %s" % (
            name if key is None else "%s[%r]" % (name, key),
            value, ", ".join(repr(a) for a in allowed))

    def snapshot(self):
        """The switch positions, as JSON-able plain data -- and the star
        tracker doors, which are where their motors left them."""
        out = {}
        for name in self.SWITCHES:
            v = getattr(self, name)
            out[name] = dict(v) if isinstance(v, dict) else (
                list(v) if isinstance(v, list) else v)
        out["strk_door"] = dict(self.strk_door)
        out["plbd_door"] = bool(self.plbd_door)
        # the OPS on the displays, for a restore to show their panels at once
        out["ops"] = sorted([list(k) for k in self._ops_on_screens() if k[1]])
        return out

    def restore(self, state):
        """Seed the switches from snapshot(), BEFORE start_bus().

        Unknown keys are ignored and missing ones keep their default, so a
        snapshot from a build with fewer switches still restores what it has
        rather than refusing outright.  A list is length-checked, because a
        short one would silently leave the last computers at their defaults
        -- which for mode means HALT.
        """
        if state.get("ops"):
            self._restored_ops = [tuple(k) for k in state["ops"]]
        for name in self.SWITCHES:
            if name not in state:
                continue
            cur, new = getattr(self, name), state[name]
            if isinstance(cur, list):
                if not isinstance(new, list) or len(new) != len(cur):
                    log("--restore: %s is %r, wanted %d entries -- keeping the "
                        "default" % (name, new, len(cur)))
                    continue
                bad = [self._bad_value(name, v) for v in new]
                bad = [b for b in bad if b]
                if bad:
                    raise ValueError("; ".join(bad))
                setattr(self, name, list(new))
            elif isinstance(cur, dict):
                if not isinstance(new, dict):
                    log("--restore: %s is %r, wanted an object -- keeping the "
                        "default" % (name, new))
                    continue
                for k, v in new.items():
                    if k not in cur:
                        log("--restore: %s has no %r -- ignored" % (name, k))
                        continue
                    bad = self._bad_value(name, v, k)
                    if bad:
                        raise ValueError(bad)
                    cur[k] = v
            else:
                bad = self._bad_value(name, new)
                if bad:
                    raise ValueError(bad)
                setattr(self, name, new)
        if "plbd_door" in state:
            self.plbd_door = bool(state["plbd_door"])
        doors = state.get("strk_door")
        if isinstance(doors, dict):
            for sd, v in doors.items():
                if sd in self.strk_door and isinstance(v, (int, float)):
                    self.strk_door[sd] = min(1.0, max(0.0, float(v)))
        # The BFC latches follow from the switches; they are not saved.
        self._update_latches()
        self.redraw()

    def crew_fields(self):
        """The forward-MDM crew contacts, as (unit, card, channel, field mask,
        bits) -- one per switch field, so that a field never disturbs the
        other bits of the word it shares."""
        out = []
        for i, st in enumerate(ADI_STATIONS):
            u = ADI_UNIT[st]
            for f in ADI_FIELDS:
                bits = ADI_BITS[f]
                mask = 0
                for b in bits.values():
                    mask |= b
                out.append((u, 4, 1, mask, bits[self.adi["%s_%s" % (st, f)]]))
            out.append((u, 12, 2, ATT_REF_BITS,
                        ATT_REF_BITS if self.attref[i] else 0))
        for u in (1, 2, 3):
            out.append((u, 9, 1, 0x6000, SENSE_BITS[self.sense]))
        # The DAP pushbuttons, one record per contact.
        for st in DAP_STATIONS:
            ua, ub, uc = DAP_UNITS[st]
            for k, (_leg, word, mask, cc) in DAP_PB.items():
                down = self.dap[st][k]
                card, ch = _DSCRT_CC[word]
                for u in (ua, ub):
                    out.append((u, card, ch, mask, mask if down else 0))
                if cc is not None:
                    cw, cm = cc
                    card, ch = _DSCRT_CC[cw]
                    out.append((uc, card, ch, cm, cm if down else 0))
        # Section D.
        def contact(u, dscrt, mask, on):
            card, ch = (_FA_DSCRT if u > FA_UNIT0 else _DSCRT_ALL)[dscrt]
            out.append((u, card, ch, mask, mask if on else 0))
        for i, contacts in enumerate(FCS_CH_CONTACTS):
            for u, d, m in contacts:
                contact(u, d, m, self.fcs_ch[i] == "OVERRIDE")
        mask = OMS_ENG_BITS["ARM/PRESS"] | OMS_ENG_BITS["ARM"]
        for sd in OMS_SIDES:
            for u in OMS_ENG_UNITS[sd]:
                card, ch = _FA_DSCRT[2]
                out.append((u, card, ch, mask, OMS_ENG_BITS[self.oms_eng[sd]]))
        mask = XFEED_BITS["FROM LEFT"] | XFEED_BITS["FROM RIGHT"]
        for u in (1, 2, 3):
            card, ch = _DSCRT_ALL[11]
            out.append((u, card, ch, mask, XFEED_BITS[self.xfeed]))
        for sd in TRIM_SIDES:
            for u in TRIM_UNITS[sd]:
                contact(u, 10, TRIM_MASK, self.trim_rhc[sd] == "INHIBIT")
        for key, contacts in AM_CONTACTS.items():
            for u, d, m in contacts:
                contact(u, d, m, self.am[key])
        # The -Y star tracker door's limit switches, as its talkback shows.
        tb = self.door_tb("y")
        contact(*STRK_Y_DOOR_OP, tb == "OP")
        contact(*STRK_Y_DOOR_CL, tb == "CL")
        # The table-driven controls: each contact closed in its position(s),
        # or while its button is held.  One record per (word, bit) owned.
        for key, c in PC.CONTROLS.items():
            if PC.is_button(key):
                for u, d, m in c.get("contacts") or ():
                    contact(u, d, m, self.ctl_held[key])
            elif PC.is_switch(key):
                gate = c.get("while_held")
                live = gate is None or self.ctl_held.get(gate, False)
                for pos, cs in (c.get("contacts") or {}).items():
                    for u, d, m in cs:
                        contact(u, d, m, live and self.ctl[key] == pos)
        return out

    def _publish(self):
        """Hand every column's discretes to _pub_loop, and wake it."""
        columns = [self.discretes(w) for w in range(N_GPC)]
        crew = self.crew_fields()
        stu = self.stu_words()
        hw = self.hw_word()
        apds = self.apds_words()
        if apds != getattr(self, "_apds_published", None):
            log("A7L  switches %04x  held %04x" % apds)
            self._apds_published = apds
        ku = self.ku_word()
        if ku != getattr(self, "_ku_published", None):
            log("Ku-band radar panel  %04x" % ku)
            self._ku_published = ku
        if hw != getattr(self, "_hw_published", 0):
            log("hardwired  %04x" % hw)
            self._hw_published = hw
        with self._pub_lock:
            self._pub_columns = columns
            self._pub_crew = crew
            self._pub_stu = stu
            self._pub_hw = hw
            self._pub_ku = ku
            self._pub_apds = apds
        if stu != self._stu_published:
            log("star trackers  " + "  ".join(
                "%s %s, door %s" % ("-Z" if u == 1 else "-Y", "ON" if w & STU_POWERED else "OFF",
                                    "open" if w & STU_DOOR_OPEN else "NOT open")
                for u, w in stu))
            self._stu_published = stu
        if crew != self._crew_published:
            log("MDM crew contacts  " + "  ".join(
                "%s %d/%d=%04x" % (mdm_name(u), c, ch, b) for u, c, ch, m, b in crew))
            self._crew_published = crew
        self._pub_wake.set()
        if columns != self._published:
            for w, (a, b) in enumerate(columns):
                if self._published is None or self._published[w] != (a, b):
                    log("%s discretes  A=%08x  B=%08x"
                        % (GPCS[w], a & OWNED_A, b & OWNED_B))
            self._published = columns

    def _pub_loop(self):
        """Thread: assert every owned bit, one RESET then one SET per register,
        at once on a change and every REPUBLISH_MS regardless.

        Break before make, as discretePanel.py's _sendField: a field changing
        value passes through "no bit set", which the hardware does too, and
        never through a value it did not hold.
        """
        period = D.REPUBLISH_MS / 1000.0
        while True:
            self._pub_wake.wait(period)
            self._pub_wake.clear()
            with self._pub_lock:
                columns = self._pub_columns
                crew = self._pub_crew
                stu = self._pub_stu
                hw = getattr(self, "_pub_hw", 0)
                ku = getattr(self, "_pub_ku", 0)
                apds = getattr(self, "_pub_apds", (0x0001, 0))
            if columns is None:
                continue
            try:
                for u, card, ch, mask, bits in crew or ():
                    port = D.PORT_BASE + MDM_IO_OFFSET + u - 1
                    for op, w in ((MDM_OP_RESET, mask & ~bits), (MDM_OP_SET, bits)):
                        if w:
                            self.sock.sendto(struct.pack(
                                ">HHHHH", op, MDM_TYPE_DIH, (card << 8) | ch, 1, w),
                                (D.GROUP, port))
                for u, w in stu or ():
                    self.sock.sendto(struct.pack(">HHHHH", MDM_OP_VALUE, MDM_TYPE_STU,
                                                 (3 << 8) | 2, 1, w),
                                     (D.GROUP, D.PORT_BASE + MDM_IO_OFFSET + u - 1))
                self.sock.sendto(struct.pack(">HHHHH", MDM_OP_VALUE, MDM_TYPE_HW, 0, 1, hw),
                                 (D.GROUP, D.PORT_BASE + MDM_IO_OFFSET))
                self.sock.sendto(struct.pack(">HHHHH", MDM_OP_VALUE, MDM_TYPE_KU, (3 << 8) | 3, 1, ku),
                                 (D.GROUP, D.PORT_BASE + MDM_IO_OFFSET + KU_UNIT - 1))
                self.sock.sendto(struct.pack(">HHHHHH", MDM_OP_VALUE, MDM_TYPE_APDS, 0, 2, *apds),
                                 (D.GROUP, D.PORT_BASE + MDM_IO_OFFSET))
            except OSError as e:
                if not self._send_failed:
                    log("cannot publish the MDM crew contacts: %s" % e)
            try:
                for w, (a, b) in enumerate(columns):
                    port = D.gpc_port(w + 1)
                    for reg, owned, value in ((D.REG_A, OWNED_A, a),
                                              (D.REG_B, OWNED_B, b)):
                        if owned & ~value:
                            D.publish(self.sock, D.RESET, reg, owned & ~value,
                                      port=port)
                        if owned & value:
                            D.publish(self.sock, D.SET, reg, owned & value,
                                      port=port)
                self._send_failed = False
            except OSError as e:
                if not self._send_failed:
                    log("cannot publish on the discrete bus: %s" % e)
                self._send_failed = True

    def _listen(self):
        """Thread: note every MM READY level anybody publishes."""
        try:
            sock = D.receiver()
        except OSError as e:
            log("cannot listen on the discrete bus: %s" % e)
            return
        while True:
            try:
                data, _ = sock.recvfrom(2048)
            except OSError:
                return
            msg = D.decode(data)
            if msg is None or msg["reg"] != D.REG_A:
                continue
            with self._rx_lock:
                for u, bit in enumerate(MM_READY_BITS):
                    if msg["mask"] & D.bit_mask(bit):
                        self._mm_heard[u] = msg["op"] == D.SET

    def _listen_out(self):
        """Thread: every GPC's discrete OUTPUT register, on its own channel.

        The panel's own channel hears only the primary GPC, and _listen keeps
        only register A, so the talkbacks need a socket per computer.  A
        REQUEST asks each GPC for its whole register, so a panel started after
        the computers still shows what they are driving."""
        socks = {}
        for n in range(1, N_GPC + 1):
            port = D.gpc_port(n)
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM,
                                  socket.IPPROTO_UDP)
                D.share_port(s)
                s.bind(("", port))
                s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                             struct.pack("4s4s", socket.inet_aton(D.GROUP),
                                         socket.inet_aton(D.IFACE)))
            except OSError as e:
                log("cannot listen for GPC%d's discrete outputs: %s" % (n, e))
                continue
            socks[s] = n - 1
            try:
                D.publish(self.sock, D.REQUEST, D.REG_OUT, 0, port=port)
            except OSError:
                pass
        while socks:
            try:
                ready, _, _ = select.select(list(socks), [], [], 1.0)
            except (OSError, ValueError):
                return
            for s in ready:
                try:
                    data, _ = s.recvfrom(2048)
                except OSError:
                    continue
                msg = D.decode(data)
                if (msg is None or msg["reg"] != D.REG_OUT
                        or msg["op"] == D.REQUEST):
                    continue
                i = socks[s]
                with self._rx_lock:
                    self.gpc_out[i] = D.apply(self.gpc_out[i] or 0, msg)

    def _talkbacks_follow(self):
        """Tk side: log and redraw a talkback when its GPC moves it."""
        changed = False
        for i in range(N_GPC):
            now = self.mode_tb(i)
            if now != self._tb_shown[i]:
                log("%s MODE tb  %s -> %s" % (GPCS[i], self._tb_shown[i], now))
                self._tb_shown[i] = now
                changed = True
            now = self.output_tb(i)
            if now != self._out_tb_shown[i]:
                log("%s OUTPUT tb  %s -> %s" % (GPCS[i], self._out_tb_shown[i], now))
                self._out_tb_shown[i] = now
                changed = True
        if changed:
            self.redraw()

    def _listen_mdm(self):
        """Thread: VALUE records of the forward MDMs' output cards."""
        socks = {}
        units = set(DAP_LAMP_UNIT.values())
        for pair in AM_LAMP_UNITS.values():
            units.update(pair)
        for c in PC.CONTROLS.values():
            units.update(l[0] for l in c.get("lamps") or ())
            for h in c.get("halves") or ():
                units.update(l[0] for l in h[1])
            for _w, ls in c.get("states") or ():
                units.update(l[0] for l in ls)
        # The vehicle's records (unit 0) come on FF1's bus: no socket of
        # their own -- mdm_receiver(0) would be base + 99, the uplink's.
        if PC.VEH_UNIT in units:
            units.discard(PC.VEH_UNIT)
            units.add(1)
        for k in sorted(units):
            try:
                socks[mdm_receiver(k)] = k
            except OSError as e:
                log("cannot listen on FF%d's hardware side: %s" % (k, e))
        if not socks:
            return
        while True:
            try:
                ready, _, _ = select.select(list(socks), [], [], 1.0)
            except (OSError, ValueError):
                return
            for sk in ready:
                try:
                    data = sk.recv(65536)
                except OSError:
                    continue
                if len(data) < 8:
                    continue
                op, typ, addr, cnt = struct.unpack(">HHHH", data[:8])
                if op != MDM_OP_VALUE or typ not in (MDM_TYPE_DOH, MDM_TYPE_VEH):
                    continue           # our own contacts, or not an output
                card, ch = addr >> 8, addr & 0xff
                n = min(cnt, (len(data) - 8) // 2)
                words = struct.unpack(">%dH" % n, data[8:8 + 2 * n])
                unit = PC.VEH_UNIT if typ == MDM_TYPE_VEH else socks[sk]
                with self._rx_lock:
                    for i, w in enumerate(words):
                        self._mdm_out[(unit, card, ch + i)] = w

    MA_KEYS = ("master_alarm", "master_alarm_p", "master_alarm_a7")

    def _cw_unit(self, out):
        """The C&W electronics unit, from PASS's FF DOH card 10 channel 2:
        backup C&W 0x1000 (FF3/FF4 continuous, FF1/FF2 pulsed) latches the
        master alarm and its tone; the alert-tone bit 0x0800 sounds the SM tone
        for as long as PASS holds it.  Writes the latch into 'out' as unit 0
        card 1 so the MASTER ALARM lamps follow it."""
        cw = any(out.get((u, 10, 2), 0) & 0x1000 for u in (1, 2, 3, 4))
        alert = any(out.get((u, 10, 2), 0) & 0x0800 for u in (1, 2, 3, 4))
        if cw and not self._cw_bit and not self.ma_latch:
            self.ma_latch = True
            log("MASTER ALARM: backup C&W from PASS -- C&W tone")
        if alert and not self._alert_bit:
            self.sm_silenced = False
            log("SM alert tone (PASS)")
        self._cw_bit, self._alert_bit = cw, alert
        if self.ma_latch:
            self.tone_cw.start()
        else:
            self.tone_cw.stop()
        if alert and not self.sm_silenced:
            self.tone_sm.start()
        else:
            self.tone_sm.stop()
        w = 0x8000 if self.ma_latch else 0
        out[(PC.VEH_UNIT, 1, 0)] = w
        with self._rx_lock:
            self._mdm_out[(PC.VEH_UNIT, 1, 0)] = w

    def _master_alarm_pressed(self):
        if self.ma_latch or self.tone_sm.on:
            log("MASTER ALARM pressed: tones reset")
        self.ma_latch = False
        self.sm_silenced = True
        self.tone_cw.stop()
        self.tone_sm.stop()
        with self._rx_lock:
            self._mdm_out[(PC.VEH_UNIT, 1, 0)] = 0
        self._lamps_follow()

    def _listen_sub1(self):
        """Thread: the latest SUB1 datagram, for panel O3."""
        try:
            s = sub1_receiver()
        except OSError as e:
            log("cannot listen for the subsystem sensors (panel O3): %s" % e)
            return
        n = len(SUB1_NAMES)
        while True:
            try:
                data = s.recv(4096)
            except OSError:
                return
            if data[:4] != b"SUB1" or (len(data) - 4) % 8 or (len(data) - 4) // 8 < 20:
                continue
            m = (len(data) - 4) // 8
            v = struct.unpack(">%dd" % m, data[4:])
            with self._rx_lock:
                self.sub1 = dict(zip(SUB1_NAMES[:n], v))

    def _sub1_follow(self):
        """Tk side: redraw panel O3 when what it shows has changed."""
        with self._rx_lock:
            d = dict(self.sub1)
        if not d:
            return
        shown = tuple(int(d.get(k, 0)) for k in ("met", "gmt")) + tuple(
            int(round(d.get(k, 0))) for k in SUB1_NAMES[20:])
        if shown != self._sub1_shown:
            self._sub1_shown = shown
            self.redraw()

    def o3_meter(self, key):
        """(value, normal band) for one of panel O3's meters, or (None, None)
        where the selected system has none (FWD with OMS PRPLT)."""
        d = self.sub1
        _p, sys_, fl = key.split("_")[1:]            # o3_p_l_ox
        S = sys_.upper()
        sel = self.ctl["o3_press_sel"]
        if sel == "RCS He X10":
            v = d.get("rcsHe_" + S)
            return (None if v is None else v / 10.0), None
        if sel == "OMS PRPLT":
            if S == "F":
                return None, None
            v = d.get("omsP_%s%s" % (S, fl))
            return v, (245.0, 255.0)
        return d.get("rcsP_%s%s" % (S, fl)), (235.0, 255.0)

    def o3_width(self, key):
        """A readout's box: wide enough for its widest text in this host's font."""
        widest = "000:00:00:00" if key == "o3_met" else "100"
        return max(self.RO_MET_W if key == "o3_met" else self.RO_W,
                   self._tw(widest, self.RO_SIZE) + 28)

    def o3_text(self, key):
        d = self.sub1
        if key == "o3_met":
            if "gmt" not in d:
                return "---:--:--:--"
            return dhms(d["gmt"] if self.ctl["o3_time_sel"] == "GMT" else d.get("met", 0.0))
        S = key.split("_")[2].upper()               # o3_q_l
        sel = self.ctl["o3_qty_sel"]
        if sel.startswith("OMS"):
            v = None if S == "F" else d.get("qOms_" + S)
        else:
            v = d.get("qRcs_" + S)
        return "---" if v is None else "%3d" % int(round(max(0.0, min(100.0, v))))

    def _lamps_follow(self):
        """Light the DAP buttons from the output words heard."""
        with self._rx_lock:
            out = dict(self._mdm_out)
        if not out:
            return
        self._cw_unit(out)
        changed = False
        for st, k in DAP_LAMP_UNIT.items():
            for name, (card, ch, mask) in DAP_LAMP.items():
                w = out.get((k, card, ch))
                lit = bool(w is not None and (w & mask))
                if lit != self.dap_lamp[st][name]:
                    self.dap_lamp[st][name] = lit
                    changed = True
        if changed:
            log("DAP lamps  C3: %s  A6U: %s" % tuple(
                " ".join(n for n in DAP_PB if self.dap_lamp[st][n]) or "-"
                for st in DAP_STATIONS))
        am_changed = False
        for (sd, k) in self.am_lamp:
            lit = []
            for u in AM_LAMP_UNITS[sd]:
                w = out.get((u, 10, 0))
                lit.append(bool(w is not None and (w & AM_LAMP[k])))
            if tuple(lit) != self.am_lamp[(sd, k)]:
                self.am_lamp[(sd, k)] = tuple(lit)
                am_changed = True
        if am_changed:
            log("AUTO/MAN lamps  " + "  ".join(
                "%s %s %s" % (AM_PANEL[sd], k, "/".join(
                    n for n, on in zip(("AUTO", "MAN"), self.am_lamp[(sd, k)]) if on) or "-")
                for sd in AM_SIDES for k in AM_PBS))
        for key in self.ctl_lamp:
            c = PC.CONTROLS[key]
            if c.get("halves"):
                lit = tuple(any(out.get((u, card, ch), 0) & m for u, card, ch, m in h[1])
                            for h in c["halves"])
            else:
                lit = any(out.get((u, card, ch), 0) & m for u, card, ch, m in c["lamps"])
            if lit != self.ctl_lamp[key]:
                self.ctl_lamp[key] = lit
                am_changed = True
                log("lamp %s %s" % (key, lit if isinstance(lit, tuple) else
                                    ("lit" if lit else "out")))
        for key in self.tb_state:
            st = "BP"
            for word, lamps in PC.CONTROLS[key]["states"]:
                if any(out.get((u, card, ch), 0) & m for u, card, ch, m in lamps):
                    st = word
                    break
            if st != self.tb_state[key]:
                self.tb_state[key] = st
                am_changed = True
                log("talkback %s %s" % (key, st))
        if changed or am_changed:
            self.redraw()

    def _tick(self):
        """Every REPUBLISH_MS: re-assert our bits, refresh the lamps.

        A lamp is OFF until its unit's READY is first heard, and READY or
        BUSY from then on -- a unit that goes quiet keeps its last state.
        """
        # How late is the Tk thread?  Only a tick well past its period is
        # logged; _pub_loop keeps the bus up meanwhile.
        now = time.monotonic()
        if self._tick_last is not None:
            late = (now - self._tick_last) * 1000.0 - D.REPUBLISH_MS
            if late > 200:
                log("Tk tick %.0f ms late (the discrete bus is republished "
                    "by its own thread)" % late)
        if self._stall is not None and now >= self._stall[0]:
            log("NSTS_PANEL_STALL: holding the Tk thread %.1f s" % self._stall[1])
            time.sleep(self._stall[1])
            self._stall = None
            now = time.monotonic()
        self._tick_last = now
        if STALL_DUMP_S > 0:          # re-armed every tick: it fires only if this one never comes
            try:
                faulthandler.dump_traceback_later(STALL_DUMP_S, file=sys.stdout)
            except (ValueError, OSError, AttributeError):
                pass
        for step in ("_panels_follow", "_talkbacks_follow", "_idp_adopt",
                     "_lamps_follow", "_sub1_follow"):
            with _Slow("tick " + step):
                getattr(self, step)()
        self.tone_cw.poll()                  # a player at the end of its file starts again
        self.tone_sm.poll()
        with self._rx_lock:
            heard = list(self._mm_heard)
        for u, h in enumerate(heard):
            if h is None:
                state = "OFF"
            else:
                state = "READY" if h else "BUSY"
            if state != self.activity[u]:
                self.set_activity(u, state)
        self._publish()
        self.root.after(D.REPUBLISH_MS, self._tick)

    def _changed(self):
        """After any control moves: BFC logic, bus, picture."""
        self._update_latches()
        self._publish()
        self.redraw()

    def _announce(self, what, old, new):
        if old == new:
            return
        self._audio_change = what if "(ignored:" not in str(new) else None
        log("%s  %s -> %s" % (what, old, new))

    # ---- geometry -------------------------------------------------------

    def _tkfont(self, size, bold=True):
        # Tk: positive size is points.  Used only for metrics; _font() is
        # what create_text gets, and must stay in the same units.
        pts = max(1, int(round(size * self.s * FONT_SCALE)))
        key = (pts, bold)
        font = self._font_cache.get(key)
        if font is None:
            font = tkfont.Font(family=FONT_FAMILY, size=pts,
                               weight="bold" if bold else "normal")
            self._font_cache[key] = font
        return font

    def _font(self, size, bold=True):
        pts = max(1, int(round(size * self.s * FONT_SCALE)))
        return (FONT_FAMILY, pts, "bold" if bold else "normal")

    def _th(self, size):
        """Half-height of a centre-anchored caption, in reference coords.

        Layout y values are the centres of the glyphs.  Neighbouring
        objects have to clear this plus PAD, or the ink collides.
        """
        ls = float(helvetica.linespace(self._tkfont(size)))
        return 0.5 * ls / max(self.s, 0.01)

    def _on_configure(self, event):
        if event.widget is not self.cv:
            return
        if (event.width, event.height) == self._wh:
            return
        if event.width < 40 or event.height < 40:
            return
        self._wh = (event.width, event.height)
        # The snug's new design size, on the FIRST Configure after it,
        # whatever that reports: on macOS (BOTTOM_MARGIN and side frames
        # around the canvas) waiting for the exact predicted size left the
        # drawing cropped at the top with a band below (Mac-integrate,
        # 2026-10-01).  A canvas a little off the prediction only moves the
        # scale a little, and the fit corrects that.
        pending, self._snug_pending = getattr(self, "_snug_pending", None), None
        if pending:
            for attr, v in pending[1].items():
                setattr(self, attr, v)
            if sys.platform == "darwin":
                self._nudge_height()
        if FIT_TRACE:
            r = self.w.top
            log("fittrace: Configure canvas %dx%d (winfo %dx%d, predicted %s), "
                "root %dx%d%s" % (event.width, event.height, self.cv.winfo_width(),
                                  self.cv.winfo_height(), pending[0] if pending else "-",
                                  r.winfo_width(), r.winfo_height(),
                                  ", snug applied" if pending else ""))
        self._fit_passes = 0
        self._fit_grow = 0
        self._fit_bracket = {}
        self._redraw_win(self.w)

    def _nudge_height(self):
        """macOS: after a programmatic height shrink, Tk's content view keeps
        its old origin -- Cocoa's y runs upward -- so the whole drawing sat
        shifted UP by the shrink, the pane tops cut off and a band below,
        though every size Tk reported was right.  Moving the window does not
        cure it; a height change of one point and back does (Mac-integrate,
        2026-10-01)."""
        r = self.w.top
        w, h = r.winfo_width(), r.winfo_height()

        def back():
            r.geometry("%dx%d" % (w, h))

        def up():
            r.geometry("%dx%d" % (w, h + 1))
            r.update_idletasks()
            r.after(50, back)

        r.after(50, up)

    def _in(self, win, fn, event):
        """An event in one window's canvas, handled with that window current."""
        prev = self.w
        self.w = win
        try:
            return fn(event)
        finally:
            self.w = prev

    def _scale(self):
        # The size the last Configure reported, which is the canvas's as
        # drawn: winfo can still give the previous size while the window
        # manager settles one.
        cw, ch = self._wh if self._wh[0] >= 40 else (self.cv.winfo_width(),
                                                     self.cv.winfo_height())
        cw, ch = max(cw, 40), max(ch, 40)
        ref_h = getattr(self, "_ref_h", REF_H)
        ref_w = getattr(self, "_ref_w", REF_W)
        self.s = min(cw / float(ref_w), ch / float(ref_h))
        self.ox = (cw - ref_w * self.s) / 2.0
        self.oy = (ch - ref_h * self.s) / 2.0
        if FIT_TRACE:
            log("fittrace: scale canvas %dx%d design %.0fx%.0f s=%.4f ox=%.1f oy=%.1f"
                % (cw, ch, ref_w, ref_h, self.s, self.ox, self.oy))

    def X(self, x):
        return self.ox + x * self.s

    def Y(self, y):
        return self.oy + y * self.s

    def xy(self, x, y):
        return (self.X(x), self.Y(y))

    # ---- primitives -----------------------------------------------------

    def _line(self, x1, y1, x2, y2, **kw):
        self.cv.create_line(self.X(x1), self.Y(y1), self.X(x2), self.Y(y2),
                            **kw)

    def _text(self, x, y, text, size=11, fill=C_INK, bold=True, anchor="c"):
        if fill == C_INK and self._dim:
            fill = C_INK_UNWIRED
        # helvetica.lift: nothing on Linux or macOS; see helvetica.py.
        lift = helvetica.lift(self._tkfont(size, bold), anchor)
        self.cv.create_text(self.X(x), self.Y(y) - lift, text=text, fill=fill,
                            font=self._font(size, bold), anchor=anchor)

    def _vtext(self, x, y, text, size=SETTING_SIZE, fill=C_INK):
        if fill == C_INK and self._dim:
            fill = C_INK_UNWIRED
        """Stacked caption.  Ascent plus a 2 px gutter — about 20% of the
        previous extra leading, so the letters stay separate without a
        large hole between them."""
        font = self._font(size)
        ascent = int(helvetica.ascent(self._tkfont(size)))
        fh = ascent + 2
        # A space between words is a gap of a bit more than half a letter:
        # dropped, "LO GAIN" read LOGAIN (owner, 2026-10-02).
        steps = [(0.6 if ch.isspace() else 1.0) for ch in text.strip()]
        total = sum(steps) * fh or fh
        y = self.Y(y) - total / 2.0 - helvetica.lift(self._tkfont(size))
        cx = self.X(x)
        for ch, step in zip(text.strip(), steps):
            if not ch.isspace():
                self.cv.create_text(cx, y + fh / 2.0, text=ch, fill=fill,
                                    font=font, anchor="c")
            y += step * fh

    def _rect(self, x1, y1, x2, y2, **kw):
        return self.cv.create_rectangle(
            self.X(x1), self.Y(y1), self.X(x2), self.Y(y2), **kw)

    def _panel_tag(self, x0, y0, text):
        """The crew panel a pane comes from -- O6, C3, F6 ... -- in its upper
        left corner: small and orange, so it is never read as one of the
        panel's own captions (owner, 2026-10-01)."""
        # On a patch of the pane's own colour: in C2 and R11 the inner box
        # of an IDP/CRT set has its corner just there, and its lines ran
        # through the label (Mac-integrate, 2026-10-01).
        w = self._tw(text) + 4
        h = self._linespace(SETTING_SIZE) / max(self.s, 0.01)
        self._rect(x0 + 3, y0 + 2, x0 + 3 + w, y0 + 3 + h, fill=C_PANEL, outline="")
        self._text(x0 + 5, y0 + 3, text, size=SETTING_SIZE, fill=PANEL_TAG_COLOR,
                   anchor="nw")

    def _rect_panel(self, x0, y0, x1, y1):
        """A rectangular crew-panel body, same surface as O6."""
        ow = max(2, int(2 * self.s))
        self._poly([(x0 + 5, y0 + 6), (x1 + 5, y0 + 6),
                    (x1 + 5, y1 + 6), (x0 + 5, y1 + 6)],
                   fill="#1a1a1a", outline="", width=0)
        self._rect(x0, y0, x1, y1, fill=C_PANEL, outline=C_INK, width=ow)
        self._line(x0, y0, x1, y0, fill=C_PANEL_HI, width=ow)
        self._line(x0, y0, x0, y1, fill=C_PANEL_HI, width=ow)
        self._line(x0, y1, x1, y1, fill=C_PANEL_LO, width=ow)
        self._line(x1, y0, x1, y1, fill=C_PANEL_LO, width=ow)

    def _poly(self, pts, **kw):
        flat = []
        for x, y in pts:
            flat.extend(self.xy(x, y))
        return self.cv.create_polygon(flat, **kw)

    def _oval(self, x1, y1, x2, y2, **kw):
        return self.cv.create_oval(
            self.X(x1), self.Y(y1), self.X(x2), self.Y(y2), **kw)

    def _barberpole(self, x1, y1, x2, y2):
        px1, py1 = self.xy(x1, y1)
        px2, py2 = self.xy(x2, y2)
        w = max(2, int(abs(px2 - px1)))
        h = max(2, int(abs(py2 - py1)))
        key = (w, h)
        img = self._bp_cache.get(key)
        if img is None:
            img = tk.PhotoImage(width=w, height=h)
            pitch = max(4, w // 5)
            c1, c2 = "#f4f4f0", "#1a1a1a"
            for y in range(h):
                row = []
                for x in range(w):
                    row.append(c1 if ((x + y) // pitch) % 2 == 0 else c2)
                img.put("{" + " ".join(row) + "}", to=(0, y))
            self._bp_cache[key] = img
        self.cv.create_image(min(px1, px2), min(py1, py2),
                             image=img, anchor="nw")

    def _hit(self, kind, index, x1, y1, x2, y2):
        self._hits.append((kind, index,
                           self.X(x1), self.Y(y1),
                           self.X(x2), self.Y(y2)))

    def _mark(self, name, x1, y1, x2, y2):
        """Something a circle can find that a click cannot: a talkback.  Not
        a hit, so it neither takes a press nor turns the cursor into a hand."""
        self._marks.append((name, self.X(x1), self.Y(y1), self.X(x2), self.Y(y2)))

    # ---- the panel ------------------------------------------------------

    def _layout(self):
        """Vertical rhythm from glyph bounds, not from centre-to-centre
        steps.  PAD is empty air above and below every caption; without
        it the linespace is the whole gap and the letters sit on the
        controls (the OUTPUT 1..5 row was the worst case)."""
        pad = 10
        bezel = 4          # talkback/button outline outside the content box
        th13 = self._th(13)
        th12 = self._th(12)
        th11 = self._th(11)
        th10 = self._th(10)
        ths = self._th(SETTING_SIZE)
        L = {}
        y = 28 + pad

        y += th13
        L["title"] = y
        y += th13 + pad
        L["title_line"] = y
        y += pad

        y += th10
        L["power_title"] = y
        y += th10 + pad
        y += th12
        L["power_nums"] = y
        y += th12 + pad
        y += ths
        L["power_on"] = y
        y += ths + pad
        L["power_sw"] = y
        y += 124 + pad
        y += ths
        L["power_off"] = y
        y += ths + pad

        y += pad
        L["out_line"] = y
        y += pad
        y += th10
        L["out_title"] = y
        y += th10 + pad
        L["out_tb"] = y
        y += 34 + bezel + pad
        y += th11
        L["out_nums"] = y
        y += th11 + pad
        y += ths
        L["out_backup"] = y
        y += ths + pad
        L["out_sw"] = y
        y += 136 + pad
        y += ths
        L["out_term"] = y
        y += ths + pad

        y += pad
        L["ipl_line"] = y
        y += pad
        y += th10
        L["ipl_title"] = y
        y += th10 + pad
        L["ipl_btn"] = y
        y += self.pb + bezel + pad
        # About one pushbutton's height of air before the MODE talkbacks
        # (owner, 2026-09-15): they report what the GPC is doing, not the
        # state of the IPL button above them, and sat too close to read so.
        y += IPL_TO_MODE_TB_GAP

        L["mode_tb"] = y
        y += 34 + bezel + pad
        y += pad
        L["mode_line"] = y
        y += pad
        y += th10
        L["mode_title"] = y
        y += th10 + pad
        y += th12
        L["mode_nums"] = y
        y += th12 + pad
        y += ths
        L["mode_run"] = y
        y += ths + pad
        L["mode_sw"] = y
        y += 136 + pad
        y += ths
        L["mode_halt"] = y
        return L

    # WHAT EACH WINDOW DRAWS FROM.  A whole redraw of every window took
    # 460 ms at 192 dpi, and every switch move asked for one; so redraw()
    # repaints only the windows whose state has changed.  (A resize or a fit
    # pass repaints its own window directly.)
    WIN_STATE = {
        "O6": ("power", "output", "ipl", "mode", "ipl_source", "gpc_out", "_tb_shown",
               "_out_tb_shown", "latch", "term_a", "idp_load", "rhc", "activity", "wired",
               "bfc_display", "bfc_select", "bfc_disengage"),
        "O3": ("_sub1_shown",),       # the sensor values panel O3 draws
        "C2": ("idp_power", "idp_mf", "kybd_sel"),
        "R11": ("idp_power", "idp_mf"),
        "C3": ("bfc_display", "bfc_select", "dap", "dap_lamp", "fcs_ch", "oms_eng"),
        "F6": ("bfc_disengage", "adi", "attref"),
        "F8": ("adi", "attref"),
        "A6U": ("adi", "attref", "sense", "dap", "dap_lamp"),
        "F2": ("am", "am_lamp"), "F4": ("am", "am_lamp"),
        "F3": ("trim_rhc",), "O7": ("xfeed",),
    }

    def _win_sig(self, win):
        own = [k for k, c in PC.CONTROLS.items() if c["panel"] == win.name]
        return repr([getattr(self, a, None) for a in self.WIN_STATE.get(win.name, ())]
                    + [self.circle, sorted(self.auto_circles.items()),
                       sorted(self.wait_circles.items())]
                    + [(self.ctl.get(k), self.ctl_held.get(k), self.ctl_lamp.get(k),
                        self.tb_on.get(k), self.tb_state.get(k)) for k in own])

    def redraw(self):
        """The panel windows whose state has changed, each drawn by its own
        function in its own canvas, at its own scale."""
        for win in self.wins.values():
            if self._win_sig(win) != getattr(win, "_sig", None):
                self._redraw_win(win)

    def _redraw_win(self, win):
        with _Slow("redraw " + win.name):
            self._redraw_win_untimed(win)

    def _redraw_win_untimed(self, win):
        prev = self.__dict__.get("w")
        self.w = win
        win._sig = self._win_sig(win)
        # MEASURED ONCE AT THE SCALE --size GIVES.  A window still at its
        # natural size is drawn at exactly size/FULL_SIZE and then made the
        # size of what it drew -- no fit loop: inferring the scale from the
        # window, with whole-point fonts, bounced the small panels 20-30
        # times each and held Tk 11 s at startup.
        measuring = win.natural is not None and not win._measured
        old_items = ()
        try:
            if measuring:
                self.s = self._size / float(FULL_SIZE)
                self.ox = self.oy = 0.0
            else:
                self._scale()
            # The old items go AFTER the new ones are drawn: Tk keeps a colour, font
            # or GC only while an item uses it, so deleting first made every redraw
            # fetch them all again, a round trip to the X server each -- 4 ms an
            # idle display, 300 ms with the server busy (a screen recorder), a
            # whole O3 redraw a second.  Drawn over the old, the new items find
            # them still held.
            old_items = self.cv.find_all()
            self._hits = []
            self._marks = []
            self._bp_cache = {}
            self.pb = self._pb_size()
            self._placed_panes = set()
            right, bottom = win.draw()
            right, bottom = self._draw_ctl_panes(win.name, right, bottom)
            self._draw_circle()
            if measuring:
                self._size_to_content(win, right + MARGIN, bottom + MARGIN)
                if not self._placed and all(x._measured or x.natural is None
                                            for x in self.wins.values()):
                    self._placed = True
                    # NOT PLACED AUTOMATICALLY (owner, 2026-10-12): it was
                    # slow, wrong and confusing.  A --layout places windows;
                    # NSTS_AUTO_PLACE=1 (simulatePASS --auto-place) brings the
                    # old tiling back.
                    if os.environ.get("NSTS_AUTO_PLACE", "") not in ("", "0"):
                        self.root.after(600, self._auto_place)
                return
            # A WINDOW SOMEONE HAS SIZED is fitted to: the design size
            # follows what was laid out, in this host's fonts.
            self._fit_moved = False
            self._fit("_ref_w", win.ref0[0], right + MARGIN)
            self._fit("_ref_h", win.ref0[1], bottom + MARGIN)
        finally:
            if old_items:
                self.cv.delete(*old_items)
            if prev is not None:
                self.w = prev

    # WHERE THE WINDOWS GO WITHOUT A LAYOUT: O6 where it was put, the rest in
    # this order flowing to its right and wrapping at the screen's edge.  A
    # first guess, done once; a layout restored afterwards moves them all.
    PLACE_ORDER = ("C3", "F6", "F8", "A6U", "F2", "F3", "F4", "O7", "C2", "R11")
    PLACE_GAP = 8          # between windows, real pixels
    PLACE_TITLE = 32       # allowance for a title bar

    @staticmethod
    def _x_monitors():
        """[(x, width)] of each monitor, asked of the X server itself through
        libXrandr's XRRGetMonitors -- no xrandr program needed (a default WSL
        Ubuntu has none, though Xwayland reports both of WSLg's monitors:
        WSL-integration).  [] without X11 or RandR, as on macOS and Windows."""
        import ctypes
        import ctypes.util

        class MonitorInfo(ctypes.Structure):
            _fields_ = [("name", ctypes.c_ulong), ("primary", ctypes.c_int),
                        ("automatic", ctypes.c_int), ("noutput", ctypes.c_int),
                        ("x", ctypes.c_int), ("y", ctypes.c_int),
                        ("width", ctypes.c_int), ("height", ctypes.c_int),
                        ("mwidth", ctypes.c_int), ("mheight", ctypes.c_int),
                        ("outputs", ctypes.c_void_p)]
        try:
            x11 = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
            xrr = ctypes.CDLL(ctypes.util.find_library("Xrandr") or "libXrandr.so.2")
        except OSError:
            return []
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XDefaultRootWindow.restype = ctypes.c_ulong
        x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        xrr.XRRGetMonitors.restype = ctypes.POINTER(MonitorInfo)
        xrr.XRRGetMonitors.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int,
                                       ctypes.POINTER(ctypes.c_int)]
        xrr.XRRFreeMonitors.argtypes = [ctypes.POINTER(MonitorInfo)]
        dpy = x11.XOpenDisplay(None)
        if not dpy:
            return []
        try:
            n = ctypes.c_int(0)
            mons = xrr.XRRGetMonitors(dpy, x11.XDefaultRootWindow(dpy), 1, ctypes.byref(n))
            if not mons:
                return []
            out = [(mons[i].x, mons[i].y, mons[i].width, mons[i].height)
                   for i in range(n.value)]
            xrr.XRRFreeMonitors(mons)
            return out
        finally:
            x11.XCloseDisplay(dpy)

    @staticmethod
    def _win_monitors():
        """[(x, y, w, h)] of each monitor's WORK AREA (the taskbar left out),
        from Windows' EnumDisplayMonitors; [] elsewhere.  Tk on Windows
        reports only the primary monitor's size (Win11-native)."""
        import ctypes
        try:
            user32 = ctypes.windll.user32
        except AttributeError:
            return []
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
        out = []
        PROC = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
                                  ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

        def each(hmon, hdc, rect, data):
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                r = mi.rcWork
                out.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
            return 1
        user32.EnumDisplayMonitors(None, None, PROC(each), 0)
        return out

    @staticmethod
    def _weston_workareas():
        """WSLg's work areas, the taskbar left out: RandR has none and Weston
        keeps no _NET_WORKAREA, but its log records each as "Translated
        workarea:(x0,y0)-(x1,y1) at rdp-N" (the last for each name is
        current) -- WSL-integration.  [] elsewhere."""
        try:
            with open("/mnt/wslg/weston.log", errors="replace") as fh:
                text = fh.read()
        except OSError:
            return []
        last = {}
        for m in re.finditer(r"Translated workarea:\((-?\d+),(-?\d+)\)-\((-?\d+),(-?\d+)\)"
                             r" at (\S+?)[:\s]", text):
            x0, y0, x1, y1 = map(int, m.groups()[:4])
            last[m.group(5)] = (x0, y0, x1 - x0, y1 - y0)
        return list(last.values())

    @classmethod
    def _monitors(cls, sw, sh):
        """[(x, y, w, h)] of the monitors, left to right: Windows' work areas,
        else the X server's RandR monitors (libXrandr, or xrandr as the
        fallback -- by geometry, not name: WSLg's are rdp-N), else the one
        screen Tk knows.  Tk alone knows only the whole desktop on X11 and
        only the primary monitor on Windows, so rows straddled the join or
        never reached the second monitor (WSL-integration, Win11-native)."""
        mons = []
        try:
            mons = cls._win_monitors()
        except Exception:
            mons = []
        WORK, FULL = 8, 80      # bottom margin: a work area known, or not
        if mons:
            mons = [(x, y, w, h - WORK) for x, y, w, h in mons]
        if not mons:
            try:
                xm = cls._x_monitors()
            except Exception:
                xm = []
            areas = cls._weston_workareas() if xm else []
            for x, y, w, h in xm:
                wa = [a for a in areas if a[0] <= x + w // 2 < a[0] + a[2]]
                if wa:
                    ax, ay, aw, ah = wa[0]
                    mons.append((ax, ay, aw, ah - WORK))
                else:
                    mons.append((x, y, w, h - FULL))
        if not mons:
            import subprocess
            try:
                out = subprocess.run(["xrandr", "--listmonitors"], capture_output=True,
                                     text=True, timeout=3).stdout
            except (OSError, subprocess.SubprocessError):
                out = ""
            for m in re.finditer(r"\s(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)", out):
                mons.append((int(m.group(3)), int(m.group(4)), int(m.group(1)),
                             int(m.group(2)) - FULL))
        if not mons:
            mons = [(0, 0, sw, sh - FULL)]
        return sorted(mons)

    @staticmethod
    def _frame_offsets(root):
        """How far the client area sits inside the window's frame, left and
        top.  Under WSLg Tk's winfo_x equals winfo_rootx, and the frame shows
        only in wm geometry: client 506,427 for a geometry of +468+368, the
        38 and 59 of Weston's _NET_FRAME_EXTENTS (WSL-integration).  The
        larger of the two differences, so either way of reporting serves."""
        rx, ry = root.winfo_rootx(), root.winfo_rooty()
        left, top = rx - root.winfo_x(), ry - root.winfo_y()
        m = re.match(r"^\d+x\d+([+-]-?\d+)([+-]-?\d+)$", root.wm_geometry())
        if m:
            gx, gy = int(m.group(1).replace("+-", "-").lstrip("+")), \
                     int(m.group(2).replace("+-", "-").lstrip("+"))
            left, top = max(left, rx - gx), max(top, ry - gy)
        return max(0, left), max(0, top)

    def _auto_place(self):
        root = self.root
        root.update_idletasks()
        x0 = root.winfo_x() + root.winfo_width() + self.PLACE_GAP
        y0 = max(0, root.winfo_y())
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        # Not a window the run's layout places: that goes where it says.
        laid = set()
        if self.layout_path:
            try:
                import windowLayout
                laid = set(windowLayout.roles_in(self.layout_path))
            except (OSError, ValueError, KeyError):
                pass
        order = list(self.PLACE_ORDER) + [n for n in self.wins
                                           if n not in self.PLACE_ORDER and n != "O6"]
        # FIRST THE ROWS, THEN WHERE THEY GO.  Each window was once clamped
        # onto the screen by itself, which pushed a row up into the one above
        # it -- A8U over C3 on a WSLg desktop where O6 had landed low
        # (WSL-integration, 2026-10-02).  Now the rows are laid out whole,
        # each as tall as its tallest window; a row below O6 starts at O6's
        # left edge rather than its right, using the room under it; and the
        # block starts level with O6, or failing that at the top of the
        # screen.  Only if it cannot fit even then are windows pulled up onto
        # the screen, overlapping -- better than lost.
        items = []
        for name in order:
            win = self.wins.get(name)
            if win is None or "panel_" + name.lower() in laid:
                continue
            # Requested, not current: a window not yet up has never been
            # mapped, and measures 1x1.
            items.append((win, max(win.top.winfo_width(), win.top.winfo_reqwidth()),
                          max(win.top.winfo_height(), win.top.winfo_reqheight())))
        # THE FRAME, MEASURED: a fixed allowance for the title bar was 7 px
        # short at Windows' 150% scaling, and every row overlapped the one
        # above by that much (Win11-native).
        left, top = self._frame_offsets(root)
        shadow = 32 if os.path.isdir("/mnt/wslg") and left >= 32 else 0
        deco = max(self.PLACE_TITLE, top - shadow + 8)
        mons = self._monitors(sw, sh)
        ox, oy = root.winfo_x(), root.winfo_y()
        ow, oh = root.winfo_width(), root.winfo_height()

        def home(m):
            return m[0] <= ox + ow // 2 < m[0] + m[2] and m[1] <= oy + oh // 2 < m[1] + m[3]
        # O6's own monitor first, then the rest left to right
        order_m = [m for m in mons if home(m)] + [m for m in mons if not home(m)]
        if not order_m:
            order_m = mons
        # O6 TO ITS MONITOR'S TOP LEFT, unless someone placed it (--geometry,
        # or a layout that names it): packed around wherever the window
        # manager first dropped it, the space to its left went unused, and at
        # full size the rest piled up (WSL-integration, O6 at 1058,249).
        if not getattr(self, "o6_placed", False) and "panel_o6" not in laid:
            mx, my = order_m[0][0], order_m[0][1]
            root.geometry("+%d+%d" % (mx, my))
            ox, oy = mx, my
        BOTTOM = 0              # the monitors' rectangles already leave it
        G = self.PLACE_GAP
        # AND THE SIDE BORDERS: neighbours side by side need the gap plus
        # each one's visible border.  Under WSLg Weston's frame is 38 px a
        # side, 32 of it an invisible shadow, so 6 px shows -- and with only
        # the 8-px gap every pair overlapped by 4 (WSL-integration, for Ron).
        side = max(0, left - shadow)
        GX = G + 2 * side

        # A SKYLINE PER MONITOR, packed bottom-left: each window at the lowest
        # then leftmost place it fits, tallest first.  Plain rows wasted the
        # space beside short windows and under O6, and at full size most of
        # the panels ran off the screen (Win11-native, 2 x 3840x2088 at 150%).
        def skyline(m):
            mx, my, mw, mh = m
            if home(m):
                # O6 is already there: nothing above or beside it to its left
                # is offered (a first guess, not a puzzle), the space under
                # it is
                o_l, o_r = max(mx, ox), min(mx + mw, ox + ow + GX)
                segs = []
                if o_l > mx:
                    segs.append([mx, o_l - mx, max(my, oy)])
                segs.append([o_l, o_r - o_l, oy + oh + deco + G])
                if o_r < mx + mw:
                    segs.append([o_r, mx + mw - o_r, max(my, oy)])
                return segs
            return [[mx, mw, my]]

        def fit(segs, m, w, h):
            mx, my, mw, mh = m
            best = None
            for i, (sx, _, _) in enumerate(segs):
                if sx + w > mx + mw:
                    break
                top, cover, j = 0, 0, i
                while cover < w and j < len(segs):
                    top = max(top, segs[j][2])
                    cover += segs[j][1]
                    j += 1
                if cover < w or top + h > my + mh - BOTTOM:
                    continue
                if best is None or (top, sx) < (best[1], best[0]):
                    best = (sx, top)
            return best

        def occupy(segs, x, w, ybot):
            new = []
            for sx, sw_, sy in segs:
                if sx + sw_ <= x or sx >= x + w:
                    new.append([sx, sw_, sy])
                    continue
                if sx < x:
                    new.append([sx, x - sx, sy])
                if sx + sw_ > x + w:
                    new.append([x + w, sx + sw_ - (x + w), sy])
            new.append([x, w, ybot])
            new.sort()
            merged = []
            for sgm in new:
                if merged and merged[-1][2] == sgm[2] and merged[-1][0] + merged[-1][1] == sgm[0]:
                    merged[-1][1] += sgm[1]
                else:
                    merged.append(sgm)
            return merged

        lines = [skyline(m) for m in order_m]
        # every rectangle taken, for the gap search below: O6 first
        taken = [(ox, oy, ow + GX, oh + deco + G)]
        rest = []
        for win, w, h in sorted(items, key=lambda it: -it[2]):
            hh = h + deco
            for k, m in enumerate(order_m):
                spot = fit(lines[k], m, w + GX, hh + G)
                if spot is not None:
                    x, y = spot
                    win.top.geometry("+%d+%d" % (x, y))
                    lines[k] = occupy(lines[k], x, w + GX, y + hh + G)
                    taken.append((x, y, w + GX, hh + G))
                    break
            else:
                rest.append((win, w, h))

        # THE GAPS THE SKYLINE CANNOT SEE.  It knows only each monitor's
        # lowest free edge, so holes under its overhangs went unused while
        # windows that fitted them cascaded (WSL-integration, --size 768 on
        # two 4K monitors).  What is left tries every corner made by a
        # monitor's edges and the windows placed -- lowest, then leftmost --
        # before anything is cascaded.
        def clear(x, y, w, h):
            return all(x + w <= tx or tx + tw <= x or y + h <= ty or ty + th <= y
                       for tx, ty, tw, th in taken)

        still = []
        for win, w, h in rest:
            ww, hh = w + GX, h + deco + G
            spot = None
            for mx, my, mw, mh in order_m:
                xs = {mx} | {tx + tw for tx, ty, tw, th in taken if mx <= tx + tw < mx + mw}
                ys = {my} | {ty + th for tx, ty, tw, th in taken if my <= ty + th < my + mh}
                for y in sorted(ys):
                    for x in sorted(xs):
                        if x + ww <= mx + mw and y + hh <= my + mh and clear(x, y, ww, hh):
                            spot = (x, y)
                            break
                    if spot:
                        break
                if spot:
                    break
            if spot:
                win.top.geometry("+%d+%d" % spot)
                taken.append((spot[0], spot[1], ww, hh))
            else:
                still.append((win, w, h))
        rest = still
        if rest:
            # TOO MANY FOR THE SCREENS: cascade the rest down the last
            # monitor, overlapping -- better than lost.
            mx, my, mw, mh = order_m[-1]
            for j, (win, w, h) in enumerate(rest):
                xx = min(mx + 40 * (j + 1), mx + max(0, mw - w))
                yy = min(my + 40 * (j + 1), my + max(0, mh - h - deco - BOTTOM))
                win.top.geometry("+%d+%d" % (xx, yy))
        log("placed the panel windows to the right of O6 (no layout yet)")

    def _darwin_nudge(self, win):
        """macOS: after a programmatic resize Tk's content view keeps its old
        origin (Cocoa's y runs upward), so the drawing sat shifted -- O6
        cropped with a blank band above it at startup (Mac-integrate,
        2026-10-02).  One point of height and back cures it; see
        _nudge_height.  Only for a window that is up."""
        top = win.top
        if not top.winfo_ismapped():
            return
        w, h = top.winfo_width(), top.winfo_height()
        if w <= 1 or h <= 1:
            return
        top.geometry("%dx%d" % (w, h + 1))
        top.update_idletasks()
        top.after(50, lambda: top.geometry("%dx%d" % (w, h)))

    def _size_to_content(self, win, need_w, need_h):
        """The window the size of its content at size/FULL_SIZE, capped by
        the screen (which is logged); the design size is the need."""
        st = self._size / float(FULL_SIZE)
        win._ref_w, win._ref_h = need_w * 1.003, need_h * 1.003
        top = win.top
        cap = min(1.0, (top.winfo_screenwidth() - 24) / (win._ref_w * st),
                  (top.winfo_screenheight() - 120) / (win._ref_h * st))
        # Rounded down, so the scale can only fall a hair, never round a
        # font up.
        w = int(math.floor(win._ref_w * st * cap))
        h = int(math.floor(win._ref_h * st * cap))
        win._measured = True
        win.natural = None
        win._wh = (w, h)
        self.cv.configure(width=w, height=h)
        top.geometry("")                  # the window follows its canvas
        # THE CONTENT SIZE IS THE FLOOR.  Panel controls never shrink (owner):
        # a layout saved on another display, whose fonts measured smaller,
        # used to set this window below its content, and the fit then drew
        # every control at two-thirds size -- F2, F4 and F7 at 0.65 on the
        # owner's screen from an Xvfb-made layout (2026-10-06).  w and h are
        # already capped by the screen, so this never asks for more than it
        # holds; a window can still be made LARGER.
        top.minsize(w, h)
        if sys.platform == "darwin":
            self.root.after(400, lambda: self._darwin_nudge(win))
        log("size: %s %dx%d, the content at scale %.3f%s"
            % (win.name, w, h, st * cap,
               "" if cap >= 1.0 else " -- the screen holds only %.0f%%" % (100 * cap)))

    def _ops_on_screens(self):
        """{(major function, OPS)} on the displays now, from the title lines
        MEDS2 announces; an MDU named crtN is IDP N, whose MAJ FUNC switch
        says GNC, SM or PL.  The IPL program's own display is OPS 0."""
        screens = getattr(self, "screens", None)
        found = set()
        if screens is None:
            return found
        for name, (text, _key) in screens.all().items():
            m = SCREEN_OPS.match(text)
            if not m:
                continue
            mf = "GNC"
            n = re.match(r"crt(\d)$", name)
            if n and 1 <= int(n.group(1)) <= N_IDP_SW:
                mf = MF_NAMES[self.idp_mf[int(n.group(1)) - 1] & 3]
            found.add((mf, int(m.group(1))))
        return found

    def _panels_follow(self):
        """Show the panel windows the OPS on the displays need, hide the rest
        -- held OPS_HOLD_S after an OPS leaves, so a transition does not
        flicker -- or show all of them in "all" mode."""
        now = time.monotonic()
        for key in self._ops_on_screens():
            self._ops_seen[key] = now
            if key[1]:
                self._real_ops_seen = True
        ops = sorted(k for k, t in self._ops_seen.items() if now - t <= OPS_HOLD_S)
        if not self._real_ops_seen and self._restored_ops:
            ops = sorted(set(ops) | set(self._restored_ops))
        held = ""
        if not any(k[1] for k in ops):
            # Only OPS 0, or nothing: an OPS transition, if a real OPS was
            # on the displays a moment ago (OPS_TRANSITION_S) -- keep it.
            real = [(t, k) for k, t in self._ops_seen.items()
                    if k[1] and now - t <= OPS_TRANSITION_S]
            if real:
                last = max(t for t, _ in real)
                keep = sorted(k for t, k in real if last - t <= OPS_HOLD_S)
                ops = sorted(set(ops) | set(keep))
                held = " (transition: keeping %s)" % ", ".join("%s OPS %d" % k for k in keep)
        want = set(BASE_PANELS)
        if self.station == "aft":
            want.update(BASE_AFT_PANELS)
        for k in ops:
            want.update(OPS_PANELS.get(k, ()))
        if self.panel_mode == "all":
            want = set(self.wins)
        if self.station in ("fwd", "aft"):
            want = {n for n in want if aft_station_panel(n) == (self.station == "aft")}
        shown = tuple(n for n in self.wins if n in want)
        if (shown, tuple(ops)) != self._ops_shown:
            log("panels: %s -- showing %s"
                % (", ".join("%s OPS %d" % k for k in ops) or "no OPS on the displays",
                   " ".join(shown)) + (" (all)" if self.panel_mode == "all" else "") + held)
            self._ops_shown = (shown, tuple(ops))
        if not self.may_map:
            return
        for name, win in self.wins.items():
            up = name in want
            if up and not win.shown:
                win.top.deiconify()
                win.shown = True
                # A WINDOW MINIMIZED WHEN IT WENT (by the layout or by hand) comes
                # back minimized, not restored (owner, 2026-10-12)
                if getattr(win, "was_iconic", False):
                    self.root.after(250, win.top.iconify)
                if sys.platform == "darwin":
                    self.root.after(300, lambda w=win: self._darwin_nudge(w))
                if not win.layout_placed:
                    win.layout_placed = True
                    self._place_from_layout(win)
                elif getattr(win, "home", None) is not None:
                    self.root.after(300, lambda w=win: self._return_home(w))
            elif not up and win.shown:
                # WHERE IT IS, kept for when it comes back: withdrawn and
                # mapped again, a window the layout (or its user) had moved
                # came back somewhere else -- C3, L2 and F7, up for OPS 9 and
                # placed then, were never in place in OPS 1 (owner,
                # 2026-10-05).  The content's corner on the screen, since that
                # is the one thing every window manager agrees on.
                win.top.update_idletasks()
                win.was_iconic = (win.top.state() == "iconic")
                win.home = (win.top.winfo_rootx(), win.top.winfo_rooty())
                win.top.withdraw()
                win.shown = False

    def _return_home(self, win, tries=3):
        """A panel window shown again: back to where it was when it was
        hidden (_panels_follow).  Moved by the difference between where its
        content is and where it was, because what a geometry's +X+Y means
        -- the frame's corner or the content's -- differs between window
        managers, and a difference is the same in either."""
        if not win.shown or win.home is None:
            return
        win.top.update_idletasks()
        dx = win.home[0] - win.top.winfo_rootx()
        dy = win.home[1] - win.top.winfo_rooty()
        if abs(dx) <= 1 and abs(dy) <= 1:
            return
        # "WxH+X+Y", X and Y from the left and top ("+-5" is 5 off the left)
        m = re.match(r"\d+x\d+\+(-?\d+)\+(-?\d+)$", win.top.geometry())
        if not m:
            return
        win.top.geometry("+%d+%d" % (int(m.group(1)) + dx, int(m.group(2)) + dy))
        if tries > 1:                     # and look again once it has moved
            self.root.after(300, lambda: self._return_home(win, tries - 1))

    def _place_from_layout(self, win):
        """A panel window appearing for the first time goes where the run's
        layout says, if it names it -- so it is placed even though it was
        not up when the layout was restored."""
        path = self.layout_path
        if not path:
            return
        role = "panel_" + win.name.lower()
        try:
            import windowLayout
            if role not in windowLayout.roles_in(path):
                return
        except (OSError, ValueError, KeyError):
            return

        def work():
            try:
                windowLayout.restore_layout(path, log=lambda _t: None,
                                            only_roles={role}, only_pids={os.getpid()})
            except Exception as e:
                log("cannot place %s from %s: %s" % (win.name, path, e))
        # Off this thread: on macOS the placing goes through Accessibility,
        # which asks this very application (see manager.py _window_work).
        self.root.after(500, lambda: threading.Thread(target=work, daemon=True).start())

    def set_panel_mode(self, mode):
        self.panel_mode = mode
        log("panels: %s" % ("every window" if mode == "all" else "following the OPS"))
        self._panels_follow()

    def _draw_win_o6(self):
        """O6: the GPC panel, its IDP LOAD inset, and two things that are not
        O6's but have nowhere better -- RHC BFC ENGAGE (on the hand
        controllers' grips) and the simulator's ACTIVITY lamps."""
        L = self._layout()
        self.L = L

        # --- L-shaped outline, matching the SCOM figure ---
        # Main rectangle, plus a right-hand tab holding IPL SOURCE.
        mx0, my0 = MARGIN, MARGIN
        mx1 = O6_MAIN_RIGHT
        my1 = L["mode_halt"] + 24
        # THE DESIGN HEIGHT FITS WHAT WAS LAID OUT.  O6's vertical rhythm is
        # built from measured text, so a larger font scale makes it taller:
        # under macOS's NSTS_TK_FONT_SCALE=2 the panes ended at 1313 units
        # (1319 with their shadow) against REF_H's 1300, and ACTIVITY was cut
        # off at the bottom (Mac-integrate, 2026-10-01).  If they overrun,
        # the design height grows to hold them and the picture is redrawn at
        # the scale that fits.  It only grows, so it cannot oscillate; at
        # Linux's sizes the panes end near 1100 and nothing changes.
        # (The design height is fitted further down, once the ADI and DAP
        # columns are laid out: O6 or those columns, whichever is taller.)
        ex1 = 790
        ey0 = L["out_backup"] - 10
        ey1 = L["mode_line"] + 4
        # THE RIGHT-HAND COLUMN CLOSE BESIDE THE GPC PANEL (owner,
        # 2026-10-02: it stood beyond the IPL SOURCE tongue, wasting the
        # space beside the panel).  IDP LOAD at the top, RHC BFC ENGAGE and
        # ACTIVITY at the bottom (ACTIVITY's bottom on O6's), and the tongue
        # moved up between them as far as it must to leave a pane's gap
        # above RHC BFC ENGAGE.
        pad = 10
        th10 = self._th(10)
        x0 = mx1 + PANE_GAP
        col_w = max(IDP_LOAD_W, self._tw("RHC BFC ENGAGE", 10) + 2 * 16,
                    self._tw("INTEGRATED DISPLAY PROCESSOR", 10) + 2 * 24)
        idp_y1 = self._draw_idp_load(x0, my0, x0 + col_w)
        act_y1 = my1
        act_y0 = act_y1 - (3 * pad + 4 * th10)
        rhc_y1 = act_y0 - PANE_GAP
        rhc_y0 = rhc_y1 - (4 * pad + 4 * th10 + self.pb)
        up = max(0.0, ey1 + PANE_GAP - rhc_y0)
        ey0 = max(idp_y1 + PANE_GAP, ey0 - up)
        ey1 = ey1 - up

        outline = [
            (mx0, my0), (mx1, my0), (mx1, ey0), (ex1, ey0),
            (ex1, ey1), (mx1, ey1), (mx1, my1), (mx0, my1),
        ]
        # Drop shadow
        shadow = [(x + 5, y + 6) for x, y in outline]
        self._poly(shadow, fill="#1a1a1a", outline="", width=0)
        self._poly(outline, fill=C_PANEL, outline=C_INK, width=max(2, int(2 * self.s)))
        # Bevel: light on top/left, dark on bottom/right.
        self._line(mx0, my0, mx1, my0, fill=C_PANEL_HI, width=max(2, int(2 * self.s)))
        self._line(mx0, my0, mx0, my1, fill=C_PANEL_HI, width=max(2, int(2 * self.s)))
        self._line(mx0, my1, mx1, my1, fill=C_PANEL_LO, width=max(2, int(2 * self.s)))
        self._line(mx1, ey1, mx1, my1, fill=C_PANEL_LO, width=max(1, int(self.s)))
        self._line(ex1, ey0, ex1, ey1, fill=C_PANEL_LO, width=max(2, int(2 * self.s)))
        self._line(mx1, ey1, ex1, ey1, fill=C_PANEL_LO, width=max(2, int(2 * self.s)))

        # Column centres for GPC 1..5 inside the main rectangle.
        inner_l, inner_r = 86, 630
        self.col = [inner_l + (inner_r - inner_l) * (i + 0.5) / N_GPC
                    for i in range(N_GPC)]
        self.col_w = (inner_r - inner_l) / N_GPC
        self.mid = self.col[2]          # GPC3, where setting captions sit
        # Side captions sit the same distance from the control as on the
        # right: 14 px past the guard edge, not against the panel rail.
        self.side_l_out = self.col[0] - 29 - 14
        self.side_r_out = self.col[-1] + 29 + 14

        self._draw_title()
        self._draw_power()
        self._draw_output_talkbacks()
        self._draw_output_switches()
        self._draw_ipl()
        self._draw_mode_talkbacks()
        self._draw_mode_switches()
        self._draw_ipl_source(mx1, ex1, ey0, ey1)

        self._draw_rhc(x0, rhc_y0, x0 + col_w, rhc_y1)
        self._draw_activity(x0, act_y0, x0 + col_w, act_y1)
        return x0 + col_w, my1 + 6

    def _c3_bfc_h(self):
        pad, th10, ths = 10, self._th(10), self._th(SETTING_SIZE)
        return 5 * pad + 2 * th10 + 6 * ths + 136     # follows _draw_c3

    def _draw_win_c3(self):
        """C3: OMS ENG beside BFC CRT, as on the real panel, FCS CHANNEL
        below them, and the ORBITAL DAP block to the right."""
        x0 = y0 = MARGIN
        ow, oh = self._draw_oms(0, 0, 0, measure=True)
        row_h = max(oh, self._c3_bfc_h())
        self._draw_oms(x0, y0, x0 + ow, h=row_h)
        bx0 = x0 + ow + PANE_GAP
        self._draw_c3(bx0, y0, bx0 + C3_W, y0 + row_h)
        row_w = ow + PANE_GAP + C3_W
        fw, fh = self._draw_fcs(0, 0, 0, measure=True)
        left_w = max(row_w, fw)
        fy0 = y0 + row_h + PANE_GAP
        self._draw_fcs(x0, fy0, x0 + left_w)
        left_bottom = fy0 + fh
        dx0 = x0 + left_w + PANE_GAP
        dw = max(DAP_COL_W, self._dap_width())
        dy1 = self._draw_dap(dx0, y0, dx0 + dw, "FWD")
        # The table's panes (owner, 2026-10-02): SEPARATION and the PLT's
        # flap and trims down the right; S-BAND PM and MAIN ENGINE, in that
        # order, along the bottom under FCS CHANNEL and the DAP block, where
        # a column of all four had left a hole.
        rx0 = dx0 + dw + PANE_GAP
        sw, sh = self._pane("C3", "SEPARATION", 0, 0, measure=True)
        pw, ph = self._pane("C3", "PLT", 0, 0, measure=True)
        mw, mh = self._pane("C3", "MAIN ENGINE", 0, 0, measure=True)
        bw, bh = self._pane("C3", "S-BAND PM", 0, 0, measure=True)
        col_w = max(sw, pw)
        self._pane("C3", "SEPARATION", rx0, y0)
        self._pane("C3", "PLT", rx0, y0 + sh + PANE_GAP)
        by0 = max(left_bottom, dy1) + PANE_GAP
        row_h = max(mh, bh)
        self._pane("C3", "S-BAND PM", x0, by0, h=row_h)
        self._pane("C3", "MAIN ENGINE", x0 + bw + PANE_GAP, by0, h=row_h)
        return (max(rx0 + col_w, x0 + bw + PANE_GAP + mw),
                max(by0 + row_h, y0 + sh + ph + PANE_GAP))

    def _draw_win_f6(self):
        """F6 (owner, 2026-10-02): ADI at the left; across the top to its
        right BFC DISENGAGE and DISPLAY SELECT; below those, ABORT beside
        RCS COMMAND."""
        x0 = y0 = MARGIN
        pad, th10 = 10, self._th(10)
        aw = max(ADI_COL_W, self._adi_width())
        adi_y1 = self._draw_adi(x0, y0, x0 + aw, 0, "L")
        dw, dh = self._pane("F6", "DISPLAY SELECT", 0, 0, measure=True)
        bh = max(4 * pad + 4 * th10 + 58, dh)
        bx0 = x0 + aw + PANE_GAP
        self._draw_f6(bx0, y0, bx0 + C3_W, y0 + bh)
        dx0 = bx0 + C3_W + PANE_GAP
        self._pane("F6", "DISPLAY SELECT", dx0, y0, h=bh)
        top_right = dx0 + dw
        y2 = y0 + bh + PANE_GAP
        aw2, ah = self._pane("F6", "ABORT", 0, 0, measure=True)
        rw, rh = self._pane("F6", "RCS COMMAND", 0, 0, measure=True)
        h2 = max(ah, rh)
        self._pane("F6", "ABORT", bx0, y2, h=h2)
        self._pane("F6", "RCS COMMAND", bx0 + aw2 + PANE_GAP, y2, h=h2)
        right = max(top_right, bx0 + aw2 + PANE_GAP + rw)
        return right, max(adi_y1, y2 + h2)

    def _draw_win_f8(self):
        x0 = y0 = MARGIN
        aw = max(ADI_COL_W, self._adi_width())
        return x0 + aw, self._draw_adi(x0, y0, x0 + aw, 1, "R")

    def _draw_win_a6u(self):
        """A6U: the aft ADI switches with SENSE, and the aft DAP block."""
        x0 = y0 = MARGIN
        aw = max(ADI_COL_W, self._adi_width())
        y1 = self._draw_adi(x0, y0, x0 + aw, 2, "A")
        dx0 = x0 + aw + PANE_GAP
        dw = max(DAP_COL_W, self._dap_width())
        y2 = self._draw_dap(dx0, y0, dx0 + dw, "AFT")
        return dx0 + dw, max(y1, y2)

    def _draw_win_c2(self):
        x0 = y0 = MARGIN
        w = max(C2_W, 3 * (2 * self._idp_hw() + 10))     # three sets, as wide as they need
        return x0 + w, self._draw_c2(x0, y0, x0 + w)

    def _draw_win_r11(self):
        x0 = y0 = MARGIN
        y1 = self._draw_r11(x0, y0, x0 + R11_W)
        return x0 + 5 + 2 * self._idp_hw() + 5 + 4, y1

    def _draw_win_none(self):
        """A panel window holding only table-driven panes."""
        return MARGIN - PANE_GAP, MARGIN

    # ---- the table-driven controls (panelcontrols.py) -----------------------

    TGL_W, TGL3_H, TGL2_H = 58, 136, 124      # the panel's paddle guards
    TB_W, TB_H = 50, 34                       # O6's talkback window
    CB_D = 34                                 # a circuit breaker's knob
    METER_W = 30                              # panel O3's meters and numeric indicators
    METER_H = 120
    RO_W = 120                                # a quantity's digits; the mission time is wider
    RO_H = 50
    RO_MET_W = 210
    RO_SIZE = SETTING_SIZE + 10               # the digits
    ANN_W, ANN_H = 84, 40                     # an annunciator of the C&W matrix
    ROT_D = 64                                # a rotary's knob
    CTL_GAP = 28           # between controls in a row: legends of neighbours
                           # nearly met at 18 (Mac-integrate, 2026-10-02)

    def _vtext_h(self, text, size=SETTING_SIZE):
        """A stacked legend's height in design units (see _vtext)."""
        fh = int(helvetica.ascent(self._tkfont(size))) + 2
        return sum(0.6 if ch.isspace() else 1.0 for ch in text.strip()) * fh / max(self.s, 0.01)

    def _t3_excess(self, key):
        """How much a three-position switch's stacked middle legend overruns
        its body: the top and bottom legends move apart by this much, half
        each way (L2's LO GAIN met NO Y JET, Mac-integrate 2026-10-02)."""
        c = PC.CONTROLS[key]
        if c["kind"] != "t3":
            return 0.0
        ls = self._linespace(SETTING_SIZE) / max(self.s, 0.01)
        return max(0.0, self._vtext_h(c["positions"][1]) + ls * 0.6 - self.TGL3_H)

    def _ctl_lines(self, text):
        return [l for l in (text or "").split("\n") if l]

    def _ctl_size(self, key):
        """(width, height above the body's top, body height, height below)."""
        c = PC.CONTROLS[key]
        ls = self._linespace(SETTING_SIZE) / max(self.s, 0.01)
        cap = self._ctl_lines(c.get("caption"))
        cap_w = max([self._tw(l) for l in cap] or [0])
        # A gap under the caption, so it does not read as one block with the
        # top legend below it; and room for a pushbutton's guard.
        above = len(cap) * ls + (ls * 0.4 if cap else 0)
        k = c["kind"]
        if k == "pb" and c.get("guarded"):
            above += 8
        if k in ("t2", "t3"):
            pos = c["positions"]
            body = self.TGL3_H if k == "t3" else self.TGL2_H
            side = self._tw("M") + 14 if k == "t3" else 0
            w = max(self.TGL_W * 1.08 + 2 * side, cap_w,
                    self._tw(pos[0]), self._tw(pos[-1]))
            ex = self._t3_excess(key) / 2.0
            return w, above + ls + ex, body, ls + ex
        if k == "h3":
            pos = c["positions"]
            lw = max(self._tw(pos[0]), self._tw(pos[-1]))
            w = max(cap_w, self.TGL3_H + 2 * (lw + 12))
            return w, above + ls, self.TGL_W, 0
        if k == "meter":
            return max(cap_w, self.METER_W + 8), above, self.METER_H, ls * 1.3
        if k == "readout":
            return max(cap_w, self.o3_width(key)), above, self.RO_H, 0
        if k == "tb":
            return max(cap_w, self.TB_W + 8), above, self.TB_H, 0
        if k == "ann":
            # One size for every annunciator on the panel, the matrix being
            # a grid of equal lights: as wide and tall as its widest and
            # tallest legend needs.
            # (Measured once per panel and scale: done per light it took
            # nine seconds to draw F7.)
            ck = (c["panel"], round(self.s, 5))
            wh = self._ann_size.get(ck)
            if wh is None:
                ls_ = self._linespace(SETTING_SIZE) / max(self.s, 0.01)
                peers = [self._ctl_lines(o.get("legend")) for o in PC.CONTROLS.values()
                         if o["kind"] == "ann" and o["panel"] == c["panel"]]
                wh = (max([self.ANN_W] + [self._tw(l) + 12 for ls in peers for l in ls]),
                      max([self.ANN_H] + [len(ls) * ls_ + 8 for ls in peers]))
                self._ann_size[ck] = wh
            return max(cap_w, wh[0]), above, wh[1], 0
        if k == "cb":
            return max(cap_w, self.CB_D + 8), above, self.CB_D, 0
        if k == "blank":
            return self.TGL_W, 0, 0, 0
        if k == "lamp" and c.get("halves"):
            # A split-legend light: the panel's pushbutton size, halved
            # side by side or one over the other.
            return max(cap_w, self.pb), above, self.pb, 0
        if k == "lamp":
            lines = self._ctl_lines(c.get("legend"))
            return (max(cap_w, self.pb, max([self._tw(l) for l in lines] or [0]) + 12),
                    above, self.pb * 0.6, 0)
        if k == "rot":
            x0, y0, x1, y1 = self._rot_bbox(key)
            w = max(cap_w, 2 * max(-x0, x1) + 8)
            # The body is the knob; the legends above and below it count as
            # space above and below.
            r = self.ROT_D / 2.0
            return w, above + max(0.0, -y0 - r) + 4, self.ROT_D, max(0.0, y1 - r) + 4
        # pb / pbi
        bw, bh = self._pb_wh(c)
        return max(cap_w, bw), above, bh, 0

    def _pb_wh(self, c):
        """A pushbutton's face: the panel's button size, or larger where its
        legend needs it (A7L's two-line legends -- "APDS CIRC / PROT OFF" --
        ran off a square sized for "SEP")."""
        if c.get("halves"):
            return self.pb, self.pb
        lines = self._ctl_lines(c.get("legend"))
        ls = self._linespace(SETTING_SIZE) / max(self.s, 0.01)
        return (max(self.pb, max([self._tw(l) for l in lines] or [0]) + 12),
                max(self.pb, len(lines) * ls + 8))

    def _draw_ctl_item(self, key, cx, top):
        """Draw one control centred on cx, its caption starting at top --
        its legends greyed if it is not connected to PASS yet."""
        self._dim = bool(PC.CONTROLS[key].get("via"))
        try:
            self._draw_ctl_item_(key, cx, top)
        finally:
            self._dim = False

    def _draw_ctl_item_(self, key, cx, top):
        c = PC.CONTROLS[key]
        ls = self._linespace(SETTING_SIZE) / max(self.s, 0.01)
        w, above, body, below = self._ctl_size(key)
        cap = self._ctl_lines(c.get("caption"))
        for j, l in enumerate(cap):
            self._text(cx, top + ls * (j + 0.5), l, size=SETTING_SIZE)
        y = top + above                      # the body's top
        k = c["kind"]
        if k in ("t2", "t3"):
            pos = c["positions"]
            leg = c.get("legends") or pos           # as printed
            gw = self.TGL_W
            ex = self._t3_excess(key) / 2.0
            self._text(cx, y - ls * 0.5 - ex, leg[0], size=SETTING_SIZE)
            p = pos.index(self.ctl[key])
            self._guarded_toggle(cx - gw / 2, y, cx + gw / 2, y + body, p, npos=len(pos))
            self._hit("ctl", key, cx - gw / 2, y, cx + gw / 2, y + body)
            if k == "t3" and leg[1].strip("- "):
                self._vtext(cx + gw / 2 + 14 + self._tw("M") / 2.0, y + body / 2.0, leg[1])
            self._text(cx, y + body + ls * 0.5 + ex, leg[-1], size=SETTING_SIZE)
        elif k == "h3":
            pos = c["positions"]
            gw, gh = self.TGL3_H, self.TGL_W
            p = pos.index(self.ctl[key])
            self._guarded_toggle_h(cx - gw / 2, y, cx + gw / 2, y + gh, p, npos=3)
            self._hit("ctl", key, cx - gw / 2, y, cx + gw / 2, y + gh)
            self._text(cx, y - ls * 0.5, pos[1], size=SETTING_SIZE)
            self._text(cx - gw / 2 - 6 - self._tw(pos[0]) / 2.0, y + gh / 2.0, pos[0],
                       size=SETTING_SIZE)
            self._text(cx + gw / 2 + 6 + self._tw(pos[-1]) / 2.0, y + gh / 2.0, pos[-1],
                       size=SETTING_SIZE)
        elif k == "blank":
            pass
        elif k == "meter":
            v, band = self.o3_meter(key)
            x1, x2, h = cx - self.METER_W / 2.0, cx + self.METER_W / 2.0, self.METER_H
            self._rect(x1, y, x2, y + h, fill="#0e0e0c", outline=C_BEZEL, width=max(1, int(self.s)))
            Y = lambda val: y + h - h * max(0.0, min(O3_METER_MAX, val)) / O3_METER_MAX
            if band:
                self._rect(x1 + 2, Y(band[1]), x2 - 2, Y(band[0]), fill="#2f7d38", outline="")
            for tick in (0, 100, 200, 300, 400, 500):
                self._rect(x1, Y(tick), x1 + 5, Y(tick) + 1, fill="#d8d6c8", outline="")
            if v is not None:
                self._rect(x1 + 6, Y(v), x2 - 3, y + h - 1, fill="#d8d6c8", outline="")
            self._text(cx, y + h + ls * 0.65, "---" if v is None else "%d" % int(round(v)),
                       size=SETTING_SIZE)
        elif k == "readout":
            rw = self.o3_width(key)
            self._rect(cx - rw / 2.0, y, cx + rw / 2.0, y + body,
                       fill="#140605", outline=C_BEZEL, width=max(1, int(self.s)))
            # centred on the DIGITS: the canvas centres the line, descender
            # space and all, which put them high
            drop = 0.12 * self._linespace(self.RO_SIZE) / max(self.s, 0.01)
            self._text(cx, y + body / 2.0 + drop, self.o3_text(key), size=self.RO_SIZE,
                       fill="#ff5a3c")
        elif k == "ann":
            w, _a, body, _b = self._ctl_size(key)
            lit = self.ctl_lamp.get(key, False)
            self._rect(cx - w / 2.0, y, cx + w / 2.0, y + body,
                       fill=C_ANN[c["color"]] if lit else C_BTN, outline=C_BEZEL,
                       width=max(1, int(self.s)))
            self._mark(key, cx - w / 2.0, y, cx + w / 2.0, y + body)
            lines = self._ctl_lines(c.get("legend"))
            for j, l in enumerate(lines):
                self._text(cx, y + body / 2.0 + ls * (j - (len(lines) - 1) / 2.0), l,
                           size=SETTING_SIZE)
        elif k == "tb":
            pos = c["positions"]
            state = (self.door_tb(c["door"]) if c.get("door")
                     else self.tb_state.get(key, "BP") if c.get("states")
                     else pos[0] if self.tb_on.get(key) else pos[-1])
            self._talkback(cx - self.TB_W / 2.0, y, cx + self.TB_W / 2.0, y + self.TB_H,
                           state.upper() if state.upper() in ("GRAY", "BP") else state)
            self._mark(key, cx - self.TB_W / 2.0, y, cx + self.TB_W / 2.0, y + self.TB_H)
        elif k == "cb":
            d = self.CB_D
            out = self.ctl[key] == "OUT"
            ow = max(1, int(self.s))
            if out:
                # Pulled: the white band on its shank shows.
                self._oval(cx - d / 2, y, cx + d / 2, y + d, fill=C_PADDLE, outline=C_INK, width=ow)
                k2 = d * 0.36
                self._oval(cx - k2, y + d / 2 - k2, cx + k2, y + d / 2 + k2, fill=C_BEZEL,
                           outline=C_INK, width=ow)
            else:
                self._oval(cx - d / 2, y, cx + d / 2, y + d, fill=C_BEZEL, outline=C_INK, width=ow)
                k2 = d * 0.30
                self._oval(cx - k2, y + d / 2 - k2, cx + k2, y + d / 2 + k2, fill="#5a584f",
                           outline=C_INK_DIM, width=ow)
            self._hit("ctl", key, cx - d / 2 - 4, y - 4, cx + d / 2 + 4, y + d + 4)
        elif k == "lamp" and c.get("halves"):
            b = self.pb
            x1, x2 = cx - b / 2.0, cx + b / 2.0
            self._rect(x1, y, x2, y + b, fill=C_GUARD, outline=C_GUARD_LO,
                       width=max(2, int(1.5 * self.s)))
            self._mark(key, x1, y, x2, y + b)
            m = 6
            fx1, fy1, fx2, fy2 = x1 + m, y + m, x2 - m, y + b - m
            lit = self.ctl_lamp.get(key) or (False, False)
            if c.get("split") == "v":
                mid = (fy1 + fy2) / 2.0
                parts = ((fx1, fy1, fx2, mid), (fx1, mid, fx2, fy2))
            else:
                mid = (fx1 + fx2) / 2.0
                parts = ((fx1, fy1, mid, fy2), (mid, fy1, fx2, fy2))
            for (a1, b1, a2, b2), half, on in zip(parts, c["halves"], lit):
                leg = half[0]
                lit_fill = C_ANN[half[2]] if len(half) > 2 else C_PBI_LIT
                self._rect(a1, b1, a2, b2, fill=lit_fill if on else C_BTN,
                           outline=C_PADDLE_LO, width=1)
                self._text((a1 + a2) / 2.0, (b1 + b2) / 2.0, leg, size=SETTING_SIZE)
        elif k == "lamp":
            lw = max(self.pb, max([self._tw(l) for l in self._ctl_lines(c.get("legend"))]
                                  or [0]) + 12)
            lit = self.ctl_lamp.get(key, False)
            self._rect(cx - lw / 2, y, cx + lw / 2, y + body, fill=C_PBI_LIT if lit else C_BTN,
                       outline=C_BEZEL, width=max(1, int(self.s)))
            self._mark(key, cx - lw / 2, y, cx + lw / 2, y + body)
            lines = self._ctl_lines(c.get("legend"))
            for j, l in enumerate(lines):
                self._text(cx, y + body / 2.0 + ls * (j - (len(lines) - 1) / 2.0), l,
                           size=SETTING_SIZE)
        elif k == "rot":
            self._rotary(key, cx, y + body / 2.0)
        else:
            bw, bh = self._pb_wh(c)
            held = self.ctl_held[key]
            if k == "pbi":
                if c.get("guarded"):
                    g = 5
                    self._rect(cx - bw / 2 - g, y - g, cx + bw / 2 + g, y + bh + g, fill="",
                               outline=C_GUARD_LO, width=max(2, int(2 * self.s)))
                if c.get("halves"):
                    self._pbi_halves(cx - bw / 2, y, cx + bw / 2, y + bh, c, held,
                                     self.ctl_lamp.get(key) or (False,) * len(c["halves"]))
                else:
                    self._pbi(cx - bw / 2, y, cx + bw / 2, y + bh, c.get("legend", ""), held,
                              self.ctl_lamp.get(key, False), c.get("color"))
            else:
                if c.get("guarded"):
                    g = 5
                    self._rect(cx - bw / 2 - g, y - g, cx + bw / 2 + g, y + bh + g, fill="",
                               outline=C_GUARD_LO, width=max(2, int(2 * self.s)))
                self._legend_pb(cx - bw / 2, y, cx + bw / 2, y + bh, c.get("legend", ""), held)
            self._hit("ctl", key, cx - bw / 2, y, cx + bw / 2, y + bh)

    def _rot_legends(self, key):
        """[(legend, dx, dy, angle)] of a rotary's positions about its centre:
        over the top half for a few, round to 300 degrees for many, so that
        neighbouring legends clear each other."""
        pos = PC.CONTROLS[key]["positions"]
        n = len(pos)
        r = self.ROT_D / 2.0
        ls = self._linespace(SETTING_SIZE) / max(self.s, 0.01)
        out = []
        if n <= 5:
            span = min(170.0, 50.0 * (n - 1))
            for i, p in enumerate(pos):
                a = 90 + span / 2.0 - i * span / max(1, n - 1)
                t = math.radians(a)
                out.append((p, (r + 15 + self._tw(p) / 2.0) * math.cos(t),
                            -(r + 6 + ls * 0.8) * math.sin(t), a))
            # Round the top only if the legends clear each other and the
            # knob; long ones (KU-BAND's GPC DESIG, AUTO TRACK) overprinted
            # (WSL-integration, Mac-integrate, 2026-10-02), and go to columns.
            boxes = [(dx - self._tw(p) / 2.0 - 2, dy - ls / 2.0, dx + self._tw(p) / 2.0 + 2,
                      dy + ls / 2.0) for p, dx, dy, _a in out]
            boxes.append((-r, -r, r, r))
            clash = any(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
                        for i, a in enumerate(boxes) for b in boxes[i + 1:])
            if not clash:
                self._rot_columns[key] = False
                return out
            out = []
        # MANY POSITIONS (the RMS's 8 and 12), OR LONG LEGENDS: round an arc
        # they cannot all be read, so they stand in two columns beside the
        # knob -- the first
        # half on the left, rising, the rest on the right, falling -- each
        # joined to its tick by a leader (drawn in _rotary).
        # Each legend starts level with its detent and the column is then
        # spread to a legible spacing, so the legends fan out from the dial
        # and the leaders slant to them -- they bunched up when spaced only
        # by count (owner, 2026-10-02).
        self._rot_columns[key] = True
        span = 300.0
        half = (n + 1) // 2
        R = r + ls
        gap = ls * 1.25
        angles = [90 + span / 2.0 - i * span / (n - 1) for i in range(n)]
        cols = (list(range(half)), list(range(half, n)))
        ys = {}
        for col in cols:
            if not col:
                continue
            want = sorted(col, key=lambda i: -math.sin(math.radians(angles[i])))
            y = [-R * math.sin(math.radians(angles[i])) for i in want]
            for j in range(1, len(y)):                       # push apart, downwards
                y[j] = max(y[j], y[j - 1] + gap)
            shift = (sum(-R * math.sin(math.radians(angles[i])) for i in want) - sum(y)) / len(y)
            for i, yy in zip(want, y):
                ys[i] = yy + shift                           # and re-centred
        for i, p in enumerate(pos):
            side = -1 if i < half else 1
            x = side * (r + 30 + self._tw(p) / 2.0)
            out.append((p, x, ys[i], angles[i]))
        return out

    def _rot_pick(self, key, x, y):
        """The position a click or drag at canvas (x, y) asks for: the legend
        under it, or else the detent nearest its direction from the knob."""
        geom = self.w.rot_geom.get(key)
        if not geom:
            return None
        cx, cy, legends = geom
        for p, (x0, y0, x1, y1), _a in legends:
            if x0 <= x <= x1 and y0 <= y <= y1:
                return p
        if abs(x - cx) < 2 and abs(y - cy) < 2:
            return None
        ang = math.degrees(math.atan2(cy - y, x - cx))
        return min(legends, key=lambda l: abs((ang - l[2] + 180) % 360 - 180))[0]

    def _rot_bbox(self, key):
        ls = self._linespace(SETTING_SIZE) / max(self.s, 0.01)
        r = self.ROT_D / 2.0
        xs, ys = [-r, r], [-r, r]
        for p, dx, dy, _a in self._rot_legends(key):
            xs += [dx - self._tw(p) / 2.0, dx + self._tw(p) / 2.0]
            ys += [dy - ls / 2.0, dy + ls / 2.0]
        return min(xs), min(ys), max(xs), max(ys)

    def _rotary(self, key, cx, cy):
        """A rotary switch: a knob with a pointer, its positions round it,
        first to last clockwise; clicked left or right of centre it turns."""
        c = PC.CONTROLS[key]
        pos = c["positions"]
        n = len(pos)
        r = self.ROT_D / 2.0
        legends = self._rot_legends(key)          # see there for the spread
        angs = [a for _p, _x, _y, a in legends]
        ls = self._linespace(SETTING_SIZE) / max(self.s, 0.01)
        # Where it is on the canvas, for _rot_pick: the knob's centre and
        # each legend's box, in this window's canvas pixels.
        self.w.rot_geom[key] = (self.X(cx), self.Y(cy), [
            (p, (self.X(cx + dx - self._tw(p) / 2.0 - 3), self.Y(cy + dy - ls / 2.0),
                 self.X(cx + dx + self._tw(p) / 2.0 + 3), self.Y(cy + dy + ls / 2.0)), a)
            for p, dx, dy, a in legends])
        # Each column's legends from top to bottom, for where its leader ends.
        rank = {}
        for side in (-1, 1):
            col = sorted((dy, p) for p, dx, dy, _a in legends if (dx < 0) == (side < 0))
            for j, (_dy, p) in enumerate(col):
                rank[p] = j / float(max(1, len(col) - 1))
        for p, dx, dy, a in legends:
            self._text(cx + dx, cy + dy, p, size=SETTING_SIZE)
            t = math.radians(a)
            if not self._rot_columns.get(key):
                # A short tick at each detent (owner, 2026-10-02).
                self._line(cx + r * math.cos(t), cy - r * math.sin(t),
                           cx + (r + 5) * math.cos(t), cy - (r + 5) * math.sin(t),
                           fill=C_INK_DIM, width=max(1, int(self.s)))
            if self._rot_columns.get(key):
                inner = dx + (self._tw(p) / 2.0 + 3) * (1 if dx < 0 else -1)
                # Ending on the caps' middle, a little low on the top legend
                # of a column and a little high on the bottom one, pro rata:
                # ending on the line's centre, they all pointed below their
                # legends (owner, 2026-10-02).
                end = dy - ls * 0.08 + (0.5 - rank.get(p, 0.5)) * ls * 0.34
                self._line(cx + r * math.cos(t), cy - r * math.sin(t), cx + inner, cy + end,
                           fill=C_INK_DIM, width=1)
        self._oval(cx - r, cy - r, cx + r, cy + r, fill=C_BEZEL, outline=C_INK,
                   width=max(1, int(self.s)))
        k = r * 0.72
        self._oval(cx - k, cy - k, cx + k, cy + k, fill=C_PADDLE, outline=C_PADDLE_LO,
                   width=max(1, int(self.s)))
        t = math.radians(angs[pos.index(self.ctl[key])])
        self._line(cx, cy, cx + k * math.cos(t), cy - k * math.sin(t),
                   fill=C_INK, width=max(2, int(3 * self.s)))
        # The whole rotary takes a click, legends and all.
        bx0, by0, bx1, by1 = self._rot_bbox(key)
        self._hit("ctl", key, cx + bx0 - 4, cy + by0 - 4, cx + bx1 + 4, cy + by1 + 4)

    def _legend_pb(self, x1, y1, x2, y2, legend, down):
        """A momentary pushbutton with its legend on the face."""
        self._pushbutton(x1, y1, x2, y2, "", down=down)
        dx = 2 if down else 0
        lines = self._ctl_lines(legend)
        ls = self._linespace(SETTING_SIZE) / max(self.s, 0.01)
        mid = (y1 + y2) / 2.0 + dx
        for j, l in enumerate(lines):
            self._text((x1 + x2) / 2.0 + dx, mid + ls * (j - (len(lines) - 1) / 2.0),
                       l, size=SETTING_SIZE)

    def _draw_ctl_pane(self, x0, y0, title, rows, measure=False, h=None, opts=None, w=None):
        """A titled pane of table-driven controls in rows.  Returns (w, h).
        opts {"grid": True}: columns line up from row to row (a talkback
        over its switch)."""
        opts = opts or {}
        pad, gap = 10, self.CTL_GAP
        th10 = self._th(10)
        title_h = (pad + 2 * th10) if title else pad
        # A string row is a group legend: one line of text across the pane.
        legend = lambda row: isinstance(row, str)
        sizes = [[(self._tw(row, SETTING_SIZE), 2 * self._th(SETTING_SIZE) + 8, 0, 0)] if legend(row)
                 else [self._ctl_size(k) for k in row] for row in rows]
        if opts.get("grid"):
            ncol = max(len(r) for r in sizes)
            colw = [max(r[j][0] for r in sizes if j < len(r)) for j in range(ncol)]
            sizes = [[(colw[j],) + sz[1:] for j, sz in enumerate(r)] for r in sizes]
        widths = [sum(s[0] for s in row) + gap * (len(row) - 1) for row in sizes]
        width = max(widths + [self._tw(title, 10) + 24 if title else 0]) + 2 * 24
        width = max(width, w or 0)
        # Aligned on their bodies, so a row is as tall as its tallest
        # caption-and-legend above plus its tallest body-and-legend below
        # (the ABORT button, with no caption, hung out of its pane).
        heights = [max(s[1] for s in row) + max(s[2] + s[3] for s in row) for row in sizes]
        height = title_h + sum(heights) + pad * (len(rows) + 1)
        if measure:
            return width, height
        self._rect_panel(x0, y0, x0 + width, y0 + max(height, h or 0))
        if title:
            keys = [k for row in rows if not legend(row) for k in row
                    if PC.CONTROLS[k]["kind"] != "blank"]
            self._dim = bool(keys) and all(PC.CONTROLS[k].get("via") for k in keys)
            self._text(x0 + width / 2.0, y0 + pad + th10, title, size=10)
            self._dim = False
        y = y0 + title_h + pad
        for row, sz, rw, rh in zip(rows, sizes, widths, heights):
            if legend(row):
                # in the lower part of its row: clear of the controls above
                self._text(x0 + width / 2.0, y + rh - self._th(SETTING_SIZE) - 2, row,
                           size=SETTING_SIZE)
                y += rh + pad
                continue
            x = x0 + (width - rw) / 2.0
            tops = max(s[1] for s in sz)        # align the bodies along the row
            for k, (w, above, body, below) in zip(row, sz):
                self._draw_ctl_item(k, x + w / 2.0, y + tops - above)
                x += w + gap
            y += rh + pad
        return width, height

    def _pane(self, panel, title, x0, y0, measure=False, h=None):
        """One of the table's panes placed by a window's own layout (so the
        column of the rest leaves it out).  Returns (w, h)."""
        rows = dict((t, r) for t, r, *_o in PC.PANES[panel])[title]
        if not measure:
            self._placed_panes.add(title)
        return self._draw_ctl_pane(x0, y0, title, rows, measure=measure, h=h)

    def _draw_ctl_panes(self, panel, right, bottom):
        """The table's panes for this window, in a column to the right of
        what it drew already.  Returns the new (right, bottom)."""
        panes = [(t, r, (o[0] if o else {})) for t, r, *o in PC.PANES.get(panel, ())
                 if not (t and t in self._placed_panes)]
        if not panes:
            return right, bottom
        x0 = right + PANE_GAP
        sizes = [self._draw_ctl_pane(0, 0, t, r, measure=True, opts=o) for t, r, o in panes]
        if any(o.get("grid") for _t, _r, o in panes) and len(panes) == 4:
            # THE SSP's FOUR QUADRANTS, two over two, as the panel has them.
            cw = [max(sizes[0][0], sizes[2][0]), max(sizes[1][0], sizes[3][0])]
            rh = [max(sizes[0][1], sizes[1][1]), max(sizes[2][1], sizes[3][1])]
            for i, (title, rows, o) in enumerate(panes):
                col, row = i % 2, i // 2
                self._draw_ctl_pane(x0 + (cw[0] + PANE_GAP if col else 0),
                                    MARGIN + (rh[0] + PANE_GAP if row else 0),
                                    title, rows, opts=o, h=rh[row], w=cw[col])
            return x0 + cw[0] + PANE_GAP + cw[1], max(bottom, MARGIN + rh[0] + PANE_GAP + rh[1])
        col_w = max(w for w, _h in sizes)
        y = MARGIN
        for (title, rows, o), (w, hh) in zip(panes, sizes):
            if o.get("full"):                # as wide as the widest, edge to edge
                self._draw_ctl_pane(x0, y, title, rows, opts=o, w=col_w)
            else:
                self._draw_ctl_pane(x0 + (col_w - w) / 2.0, y, title, rows, opts=o)
            y += hh + PANE_GAP
        return x0 + col_w, max(bottom, y - PANE_GAP)

    def _set_ctl(self, key, value):
        old = self.ctl_held[key] if PC.is_button(key) else self.ctl[key]
        if PC.is_button(key):
            self.ctl_held[key] = bool(value)
            new = "ON" if value else "OFF"
            old = "ON" if old else "OFF"
            if value and key in self.MA_KEYS:
                self._master_alarm_pressed()
        else:
            self.ctl[key] = value
            new = value
            if key == "plbd" and value in ("OPEN", "CLOSE"):    # STOP leaves the doors where they are
                self.plbd_door = value == "OPEN"
                log("PAYLOAD BAY DOORS  %s" % ("OPEN" if self.plbd_door else "CLOSED"))
                self._plbd_send()
            pos = PC.positions_of(key)
            for tb, c in PC.CONTROLS.items():
                if c["kind"] == "tb" and c.get("follows") == key:
                    if value == pos[0]:
                        self.tb_on[tb] = True
                    elif value == pos[-1]:
                        self.tb_on[tb] = False
        self._announce("%s %s" % (PC.CONTROLS[key]["panel"],
                                  " ".join(self._ctl_lines(PC.CONTROLS[key].get("caption")
                                                           or PC.CONTROLS[key].get("legend")
                                                           or key))), old, new)
        self._changed()

    def _draw_one(self, fn, *a):
        x0 = y0 = MARGIN
        w, h = fn(0, 0, 0, *a, measure=True)
        fn(x0, y0, x0 + w, *a)
        return x0 + w, y0 + h

    def _draw_win_f2(self):
        return self._draw_one(self._draw_am, "L")

    def _draw_win_f4(self):
        return self._draw_one(self._draw_am, "R")

    def _draw_win_f3(self):
        return self._draw_one(self._draw_trim)

    def _draw_win_o7(self):
        return self._draw_one(self._draw_xfeed)

    CIRCLE_PX = 2          # its stroke: real pixels, whatever --size

    def _draw_circle(self):
        """A script's circles -- its 'circle', and autocircle's -- on top of
        everything, each centred on the named control, DIAMETER pushbuttons
        across, clipped by the window as the canvas clips anything."""
        want = ([self.circle] if self.circle is not None else []) \
            + [(n, c, d) for n, (c, d) in self.auto_circles.items()] \
            + [(n, c, d) for n, (c, d) in self.wait_circles.items()]
        if not want:
            return
        where = {}
        for kind, index, x1, y1, x2, y2 in self._hits:
            where.setdefault(feature_name(kind, index), (x1, y1, x2, y2))
        for name, x1, y1, x2, y2 in self._marks:
            where.setdefault(name, (x1, y1, x2, y2))
        for name, colour, diam in want:
            if name not in where:
                continue
            x1, y1, x2, y2 = where[name]
            cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
            r = diam * self.pb * self.s / 2.0
            self.cv.create_oval(cx - r, cy - r, cx + r, cy + r, outline=colour,
                                width=self.CIRCLE_PX, tags=("circle",))

    def _has_feature(self, name):
        return any(feature_name(k, i) == name for win in self.wins.values()
                   for k, i, *_ in win._hits) or \
            any(m[0] == name for win in self.wins.values() for m in win._marks)

    def set_circle(self, name, colour="yellow", diameter=2.0):
        self.circle = None if name is None else (name, colour, float(diameter))
        log("circle: %s" % ("none" if name is None else
                            "%s, %s, %g pushbuttons" % (name, colour, diameter)))
        self.redraw()
        if name is not None and not self._has_feature(name):
            log("circle: no feature %r in any panel window" % name)

    def set_autocircle(self, seconds, colour="yellow", diameter=2.0):
        """A script's 'autocircle': circle each control it moves from now on,
        for SECONDS, and whatever a wait is on until the wait ends; 0 turns
        it off and takes away the circles it drew."""
        if seconds <= 0:
            self.autocircle = None
            for t in self._auto_timers.values():
                self.root.after_cancel(t)
            self.auto_circles, self._auto_timers, self.wait_circles = {}, {}, {}
            log("autocircle: off")
        else:
            self.autocircle = (float(seconds), colour, float(diameter))
            log("autocircle: %g s, %s, %g pushbuttons" % (seconds, colour, diameter))
        self.redraw()

    def auto_circle(self, name):
        """A control the script just moved: circle it for autocircle's
        SECONDS, starting again if it is moved again before they are up."""
        if self.autocircle is None or name is None:
            return
        seconds, colour, diam = self.autocircle
        if name in self._auto_timers:
            self.root.after_cancel(self._auto_timers.pop(name))
        colour, diam = self.auto_circles.get(name, (colour, diam))   # the lead's own
        self.auto_circles[name] = (colour, diam)

        def expire(name=name):
            self._auto_timers.pop(name, None)
            self.auto_circles.pop(name, None)
            self.redraw()
        self._auto_timers[name] = self.root.after(int(seconds * 1000), expire)
        self.redraw()
        if not self._has_feature(name):
            log("autocircle: no feature %r in any panel window" % name)

    # A lead circle whose control has not moved by then (a script stopped
    # in between) goes away on its own after this long.
    LEAD_HOLD_S = 5.0

    def lead_circle(self, items):
        """Circles put up AHEAD of a scripted move (crewscript
        AUTOCIRCLE_LEAD_S): [(feature, colour, diameter), ...].  The move
        itself (auto_circle) then gives each its SECONDS."""
        for name, colour, diam in items:
            if name in self._auto_timers:
                self.root.after_cancel(self._auto_timers.pop(name))
            self.auto_circles[name] = (colour, diam)

            def expire(name=name):
                self._auto_timers.pop(name, None)
                self.auto_circles.pop(name, None)
                self.redraw()
            self._auto_timers[name] = self.root.after(int(self.LEAD_HOLD_S * 1000), expire)
        self.redraw()

    def wait_circle(self, name, on):
        """What a wait is on: circled while it waits, if autocircle is on."""
        if on and self.autocircle is not None:
            self.wait_circles[name] = self.autocircle[1:]
        elif not on:
            self.wait_circles.pop(name, None)
        self.redraw()

    def _snug(self):
        """ONCE, when the fit has settled: give a window still at its natural
        size the fitted content's shape AT THE SCALE --size ASKS FOR.

        THE CONTROLS KEEP A USABLE SIZE (owner, 2026-10-01).  The natural
        size came from REF_W x REF_H, so each column added to the panel was
        drawn smaller in the same window -- at --size 384 everything was
        0.42 of full, and "when they shrink they become unusable".  Now the
        window takes the content's measured size times size/FULL_SIZE,
        growing or shrinking to suit, so text and controls stay the size
        --size gives them however many there are.  Only the screen limits
        it, and a cap is logged.  Never a window given a --geometry size or
        already resized by a layout or the user."""
        if self.natural is None or self._snugged >= 2:
            return
        if getattr(self, "_snug_pending", None):
            return                        # its Configure has yet to come
        root = self.w.top
        size = (root.winfo_width(), root.winfo_height())
        if size[0] <= 1:
            return                        # not mapped yet
        # A SECOND PASS, once, from the size the first one set: the need
        # measured at the new scale can differ -- whole-point fonts, Menlo on
        # macOS -- and the fit then drew 3-6% under size/FULL_SIZE with dead
        # band beside (Mac-integrate, 2026-10-01).  Measured at that scale,
        # the second lands on it.
        expect = self.natural if self._snugged == 0 else self._snug_set
        self._snugged += 1
        if size != expect:
            self._snugged = 2             # a layout or the user has it now
            return
        # TO WHAT THE CONTENT MEASURED, not to the fitted design size, which
        # keeps the slack of whole-point font steps (WSL-integration,
        # 2026-10-01): the design size becomes the need.
        cw, ch = self.cv.winfo_width(), self.cv.winfo_height()
        want = dict((a, self._fit_need.get(a, getattr(self, a, d)) * 1.003)
                    for a, d in (("_ref_w", REF_W), ("_ref_h", REF_H)))
        st = self._size / float(FULL_SIZE)
        tw, th = want["_ref_w"] * st, want["_ref_h"] * st
        # The screen is the one limit: the window's frame and the desktop's
        # bars are allowed for roughly.
        frame_w, frame_h = size[0] - cw, size[1] - ch
        max_w = root.winfo_screenwidth() - frame_w - 16
        max_h = root.winfo_screenheight() - frame_h - 96
        cap = min(1.0, max_w / tw, max_h / th)
        if cap < 1.0:
            log("snug: the screen holds only %.0f%% of the size --size %d asks for"
                % (100 * cap, self._size))
        # Rounded DOWN, so the scale can only fall a hair, never round a
        # font up.
        tw, th = int(math.floor(tw * cap)), int(math.floor(th * cap))
        if abs(tw - cw) < 0.01 * cw and abs(th - ch) < 0.01 * ch:
            return
        # The new design size is applied on the Configure that follows.
        self._snug_pending = ((tw, th), want)
        w, h = size[0] + tw - cw, size[1] + th - ch
        root.minsize(w, h)              # never below the content: see _size_to_content
        self._snug_set = (w, h)
        # ON THE SCREEN: the cap limits the size, but a window placed toward
        # the right went off the edge (Mac-integrate: x 87 + 1904 on a 1920
        # screen).  Moved back on if it would be.
        x, y = root.winfo_x(), root.winfo_y()
        nx = max(0, min(x, root.winfo_screenwidth() - w - frame_w - 8))
        ny = max(0, min(y, root.winfo_screenheight() - h - frame_h - 48))
        log("snug: %s window %dx%d -> %dx%d, the content at scale %.3f%s"
            % ((self.w.name,) + size + (w, h, st * cap)
               + ((", moved to %d,%d to stay on the screen" % (nx, ny))
                  if (nx, ny) != (x, y) else "",)))
        if (nx, ny) != (x, y):
            root.geometry("%dx%d+%d+%d" % (w, h, nx, ny))
        else:
            root.geometry("%dx%d" % (w, h))

    FIT_PASSES = 16         # refits after one resize, growing or bisecting
    FIT_GROW_PASSES = 12    # extra growing refits: content is never clipped
    FIT_GROW_MARGIN = 1.02  # overshoot when growing past the largest tried
    FIT_TOL = 0.01          # bisection stops when the bracket is this tight

    def _fit(self, attr, default, need):
        """Make the design width or height (attr) hold the laid-out content.

        CLIPPING IS NEVER THE ANSWER.  Text-driven widths do not scale
        linearly with the drawing scale -- font sizes are whole points, so
        the need JUMPS as the scale crosses a rounding boundary.  Growing in
        2% steps left 8-9% empty (Mac-integrate, 2026-10-01); trimming once
        to the need raised the scale, a font rounded up, and it grew back
        LARGER (reproduced here at 96 dpi, NSTS_TK_FONT_SCALE=2, --size 192:
        w 2870 -> 2755 -> 2965).  So each dimension is BISECTED between the
        largest size found too small (lo) and the smallest found to fit
        (hi), and always finishes on one that fits.  Before a bracket
        exists it grows 2% past the need, or trims to the need."""
        cur = getattr(self, attr, default)
        self._fit_need[attr] = need
        br = self._fit_bracket.setdefault(attr, [None, None])   # [lo, hi]
        if need > cur * 1.005:
            br[0] = cur if br[0] is None else max(br[0], cur)
        else:
            br[1] = cur if br[1] is None else min(br[1], cur)
        lo, hi = br
        passes = self._fit_passes
        if need > cur * 1.005:
            if hi is not None and hi > lo and passes < self.FIT_PASSES:
                new = hi if (hi - lo) <= hi * self.FIT_TOL else (lo + hi) / 2.0
            else:
                grows = self._fit_grow
                if grows >= self.FIT_GROW_PASSES:
                    log("fit: %s wants %.0f, has %.0f, scale %.4f -- out of growing passes"
                        % (attr[5:], need, cur, self.s))
                    return
                self._fit_grow = grows + 1
                new = (hi if hi is not None and hi > cur
                       else max(need, cur) * self.FIT_GROW_MARGIN)
        elif need < cur * 0.99 and passes < self.FIT_PASSES:
            if lo is None:
                new = need * 1.005
            elif (cur - lo) <= cur * self.FIT_TOL:
                return                    # bracket tight; cur fits
            else:
                new = (lo + cur) / 2.0
        else:
            return
        self._fit_passes = passes + 1
        log("fit: %s %s %.0f -> %.0f at scale %.4f" % (self.w.name, attr[5:], cur, new, self.s))
        setattr(self, attr, new)
        self._fit_moved = True
        win = self.w
        self.root.after_idle(lambda: self._redraw_win(win))

    def _gpc_numbers(self, y):
        for i, cx in enumerate(self.col):
            self._text(cx, y, str(i + 1), size=12)

    def _draw_title(self):
        L = self.L
        self._text(347, L["title"], "GENERAL PURPOSE COMPUTER", size=13)
        self._line(70, L["title_line"], 624, L["title_line"],
                   fill=C_INK, width=max(1, int(self.s)))

    def _draw_power(self):
        L = self.L
        self._text(347, L["power_title"], "POWER", size=10)
        self._gpc_numbers(L["power_nums"])
        self._text(self.mid, L["power_on"], "ON", size=SETTING_SIZE)

        guard_w, guard_h = 58, 124
        y1 = L["power_sw"]
        for i, cx in enumerate(self.col):
            x1, x2 = cx - guard_w / 2, cx + guard_w / 2
            y2 = y1 + guard_h
            pos = 0 if self.power[i] == "ON" else 1
            self._guarded_toggle(x1, y1, x2, y2, pos, npos=2)
            self._hit("power", i, x1, y1, x2, y2)

        self._text(self.mid, L["power_off"], "OFF", size=SETTING_SIZE)

    def _draw_output_talkbacks(self):
        L = self.L
        self._line(70, L["out_line"], 624, L["out_line"],
                   fill=C_INK_DIM, width=1)
        self._text(347, L["out_title"], "OUTPUT", size=10)
        win_w, win_h = 50, 34
        y1 = L["out_tb"]
        for i, cx in enumerate(self.col):
            x1, x2 = cx - win_w / 2, cx + win_w / 2
            self._talkback(x1, y1, x2, y1 + win_h, self.output_tb(i))
            self._mark("outputtb%d" % (i + 1), x1, y1, x2, y1 + win_h)
            self._text(cx, L["out_nums"], str(i + 1), size=11)

    def _draw_output_switches(self):
        L = self.L
        self._text(self.mid, L["out_backup"], "BACKUP", size=SETTING_SIZE)
        cy = L["out_sw"] + 68
        self._vtext(self.side_l_out, cy, "NORMAL")
        self._vtext(self.side_r_out, cy, "NORMAL")

        guard_w, guard_h = 58, 136
        y1 = L["out_sw"]
        for i, cx in enumerate(self.col):
            x1, x2 = cx - guard_w / 2, cx + guard_w / 2
            y2 = y1 + guard_h
            pos = OUTPUT_POS.index(self.output[i])
            self._guarded_toggle(x1, y1, x2, y2, pos, npos=3)
            self._hit("output", i, x1, y1, x2, y2)

        self._text(self.mid, L["out_term"], "TERMINATE", size=SETTING_SIZE)

    def _draw_ipl(self):
        L = self.L
        self._line(70, L["ipl_line"], 624, L["ipl_line"],
                   fill=C_INK_DIM, width=1)
        self._text(347, L["ipl_title"], "INITIAL PROGRAM LOAD", size=10)
        btn = self.pb
        y1 = L["ipl_btn"]
        for i, cx in enumerate(self.col):
            x1, x2 = cx - btn / 2, cx + btn / 2
            self._pushbutton(x1, y1, x2, y1 + btn, str(i + 1), down=self.ipl[i])
            self._hit("ipl", i, x1, y1, x2, y1 + btn)

    def _draw_mode_talkbacks(self):
        L = self.L
        win_w, win_h = 50, 34
        y1 = L["mode_tb"]
        for i, cx in enumerate(self.col):
            x1, x2 = cx - win_w / 2, cx + win_w / 2
            self._talkback(x1, y1, x2, y1 + win_h, self.mode_tb(i),
                           legend_always="RUN")
            self._mark("modetb%d" % (i + 1), x1, y1, x2, y1 + win_h)

    def _draw_mode_switches(self):
        L = self.L
        self._line(70, L["mode_line"], 624, L["mode_line"],
                   fill=C_INK_DIM, width=1)
        self._text(347, L["mode_title"], "MODE", size=10)
        self._gpc_numbers(L["mode_nums"])
        self._text(self.mid, L["mode_run"], "RUN", size=SETTING_SIZE)

        guard_w, guard_h = 58, 136
        y1 = L["mode_sw"]
        cy = y1 + guard_h / 2.0
        self._vtext(self.side_l_out, cy, "STBY")
        self._vtext(self.side_r_out, cy, "STBY")
        for i, cx in enumerate(self.col):
            x1, x2 = cx - guard_w / 2, cx + guard_w / 2
            y2 = y1 + guard_h
            pos = MODE_POS.index(self.mode[i])
            self._guarded_toggle(x1, y1, x2, y2, pos, npos=3)
            self._hit("mode", i, x1, y1, x2, y2)

        self._text(self.mid, L["mode_halt"], "HALT", size=SETTING_SIZE)

    def _draw_ipl_source(self, mx1, ex1, ey0, ey1):
        cx = (mx1 + ex1) / 2.0
        pad = 10
        th9 = self._th(9)
        ths = self._th(SETTING_SIZE)
        gw, gh = 56, 140
        # Whole cluster centred in the tab: IPL / SOURCE, then MMU 1,
        # the switch, MMU 2, with OFF on the right of the switch.
        block = (th9 + pad + th9 + pad + ths + pad + gh + pad + ths)
        top = ey0 + max(pad, (ey1 - ey0 - block) / 2.0)
        y = top + th9
        self._text(cx, y, "IPL", size=9)
        y += th9 + pad + th9
        self._text(cx, y, "SOURCE", size=9)
        y += th9 + pad + ths
        self._text(cx, y, "MMU 1", size=SETTING_SIZE)
        y1 = y + ths + pad
        x1, x2 = cx - gw / 2, cx + gw / 2
        y2 = y1 + gh
        pos = IPL_SOURCE_POS.index(self.ipl_source)
        self._guarded_toggle(x1, y1, x2, y2, pos, npos=3)
        self._hit("ipl_source", None, x1, y1, x2, y2)
        self._text(cx, y2 + pad + ths, "MMU 2", size=SETTING_SIZE)
        self._vtext(x2 + 14, (y1 + y2) / 2.0, "OFF")

    def _draw_c3(self, x0, y0, x1, y1):
        """BFC CRT DISPLAY and SELECT, the highlighted inset on panel C3."""
        self._rect_panel(x0, y0, x1, y1)
        pad = 10
        th10 = self._th(10)
        ths = self._th(SETTING_SIZE)
        gw, gh = 58, 136
        cx = (x0 + x1) / 2.0
        y = y0 + pad + th10
        self._text(cx, y, "BFC CRT", size=10)

        disp_cx = x0 + 28 + gw / 2
        sel_cx = disp_cx + gw + 50
        y = y + th10 + pad + ths
        self._text(disp_cx, y, "DISPLAY", size=SETTING_SIZE)
        self._text(sel_cx, y, "SELECT", size=SETTING_SIZE)
        y = y + ths + pad + ths
        self._text(disp_cx, y, "ON", size=SETTING_SIZE)
        self._text(sel_cx, y, "1+2", size=SETTING_SIZE)
        sw_top = y + ths + pad
        box_x0 = disp_cx - gw / 2 - 8
        box_x1 = sel_cx + gw / 2 + 8
        self._rect(box_x0, sw_top - 6, box_x1, sw_top + gh + 6,
                   fill="", outline=C_GUARD_LO, width=max(1, int(self.s)))
        mid_x = (disp_cx + sel_cx) / 2.0
        self._line(mid_x, sw_top - 6, mid_x, sw_top + gh + 6,
                   fill=C_GUARD_LO, width=max(1, int(self.s)))

        dpos = BFC_DISPLAY_POS.index(self.bfc_display)
        spos = BFC_SELECT_POS.index(self.bfc_select)
        dx1, dx2 = disp_cx - gw / 2, disp_cx + gw / 2
        sx1, sx2 = sel_cx - gw / 2, sel_cx + gw / 2
        self._guarded_toggle(dx1, sw_top, dx2, sw_top + gh, dpos, npos=2)
        self._guarded_toggle(sx1, sw_top, sx2, sw_top + gh, spos, npos=3)
        self._hit("bfc_display", None, dx1, sw_top, dx2, sw_top + gh)
        self._hit("bfc_select", None, sx1, sw_top, sx2, sw_top + gh)

        self._vtext(sx2 + 14 + SETTING_SIZE * 2 / 3.0,
                    sw_top + gh / 2.0, "2+3")
        y_bot = sw_top + gh + pad + ths
        self._text(disp_cx, y_bot, "OFF", size=SETTING_SIZE)
        self._text(sel_cx, y_bot, "3+1", size=SETTING_SIZE)

    def _draw_f6(self, x0, y0, x1, y1):
        """BFC DISENGAGE, the highlighted inset on panel F6."""
        self._rect_panel(x0, y0, x1, y1)
        pad = 10
        th10 = self._th(10)
        cx = (x0 + x1) / 2.0
        y = y0 + pad + th10
        self._text(cx, y, "BFC", size=10)
        y += th10 + pad + th10
        self._text(cx, y, "DISENGAGE", size=10)
        y += th10 + pad
        gw, gh = 124, 58
        sx1, sy1 = cx - gw / 2, y
        sx2, sy2 = cx + gw / 2, y + gh
        pos = BFC_DISENGAGE_POS.index(self.bfc_disengage)
        self._guarded_toggle_h(sx1, sy1, sx2, sy2, pos, npos=2)
        self._hit("bfc_disengage", None, sx1, sy1, sx2, sy2)

    def _draw_rhc(self, x0, y0, x1, y1):
        """BFS ENGAGE pushbuttons from the tops of the two RHCs."""
        self._rect_panel(x0, y0, x1, y1)
        pad = 10
        th10 = self._th(10)
        cx = (x0 + x1) / 2.0
        # One line: it fits, and the line saved is what made room for
        # pushbuttons of IPL's size.
        y = y0 + pad + th10
        self._text(cx, y, "RHC BFC ENGAGE", size=10)
        y += th10 + pad + th10
        quarter = (x1 - x0) / 4.0
        top = y + th10 + pad
        for i, (name, down) in enumerate(zip(RHCS, self.rhc)):
            bx = cx + (2 * i - 1) * quarter
            self._text(bx, y, name, size=10)
            bx1, bx2 = bx - self.pb / 2.0, bx + self.pb / 2.0
            # IPL's grey, not the vehicle's red: the ACTIVITY lamps are the
            # only colour on the panel, so they are what the eye goes to.
            self._pushbutton(bx1, top, bx2, top + self.pb, "", down=down)
            self._hit("rhc", i, bx1, top, bx2, top + self.pb)

    def _draw_activity(self, x0, y0, x1, y1):
        """MM1 / MM2 ACTIVITY lamps, each captioned on its left."""
        self._rect_panel(x0, y0, x1, y1)
        pad = 10
        th10 = self._th(10)
        cx = (x0 + x1) / 2.0
        y = y0 + pad + th10
        self._text(cx, y, "ACTIVITY", size=10)
        # One caption line below the title, as close as the other titles.
        row_y = y + th10 + pad + th10
        quarter = (x1 - x0) / 4.0
        for i, (name, state) in enumerate(zip(MMUS, self.activity)):
            self._lamp(cx + (2 * i - 1) * quarter, row_y, name, state,
                       mark="activity-" + name.lower())

    def _draw_c2(self, x0, y0, x1):
        """Panel C2: POWER and MAJ FUNC for IDP/CRT 1, 3, 2, and the two
        IDP/CRT SEL switches.  Returns the inset's bottom edge."""
        pad = 10
        th10 = self._th(10)
        ths = self._th(SETTING_SIZE)
        pw, ph = 58, 124        # POWER: O6 POWER's guard
        mw, mh = 58, 136        # MAJ FUNC: O6 OUTPUT's 3-position guard
        sw, sh = 124, 58        # SEL: F6 DISENGAGE's horizontal guard
        # The vertical rhythm first, so the body can be drawn behind it.
        y_idp = y0 + 2 * pad + th10
        y_crt = y_idp + th10 + pad + th10
        y_names = y_crt + th10 + pad + ths
        y_up = y_names + ths + pad + ths
        sw_top = y_up + ths + pad
        y_down = sw_top + mh + pad + ths
        box_y0 = y_idp - th10 - pad / 2.0
        box_y1 = y_down + ths + pad / 2.0
        y_sel = box_y1 + 2 * pad + th10
        y_selcrt = y_sel + th10 + pad + ths
        sel_top = y_selcrt + ths + pad
        y1 = sel_top + sh + 2 * pad
        self._rect_panel(x0, y0, x1, y1)

        width = x1 - x0
        centres = [x0 + width * (2 * k + 1) / 6.0 for k in range(3)]
        rows = (y_idp, y_crt, y_names, y_up, sw_top, y_down, box_y0, box_y1)
        for scx, n in zip(centres, C2_IDPS):
            self._idp_set(scx, n, rows)

        for side, title, scx, positions in (
                ("left", "LEFT IDP/CRT SEL", x0 + width / 4.0, LEFT_SEL_POS),
                ("right", "RIGHT IDP/CRT SEL", x0 + width * 3 / 4.0, RIGHT_SEL_POS)):
            self._text(scx, y_sel, title, size=10)
            self._text(scx, y_selcrt, "CRT", size=SETTING_SIZE)
            sx1, sx2 = scx - sw / 2, scx + sw / 2
            pos = positions.index(self.kybd_sel[side])
            self._guarded_toggle_h(sx1, sel_top, sx2, sel_top + sh, pos, npos=2)
            self._hit("kybd_sel", side, sx1, sel_top, sx2, sel_top + sh)
            cy = sel_top + sh / 2.0
            self._text(sx1 - 12, cy, positions[0], size=10)
            self._text(sx2 + 12, cy, positions[1], size=10)
        return y1

    def _idp_rows(self, y0):
        """The vertical rhythm of one IDP/CRT set, from the inset's top."""
        pad = 10
        th10 = self._th(10)
        ths = self._th(SETTING_SIZE)
        mh = 136
        y_idp = y0 + 2 * pad + th10
        y_crt = y_idp + th10 + pad + th10
        y_names = y_crt + th10 + pad + ths
        y_up = y_names + ths + pad + ths
        sw_top = y_up + ths + pad
        y_down = sw_top + mh + pad + ths
        box_y0 = y_idp - th10 - pad / 2.0
        box_y1 = y_down + ths + pad / 2.0
        return (y_idp, y_crt, y_names, y_up, sw_top, y_down, box_y0, box_y1)

    def _idp_hw(self):
        """Half the width of an IDP/CRT set's frame: 115, or what this host's
        captions need -- with macOS's fonts MAJ FUNC reached the frame
        (Mac-integrate, 2026-10-02)."""
        return max(115.0, 55 + self._tw("POWER") / 2.0 + 8,
                   55 + self._tw("MAJ FUNC") / 2.0 + 8,
                   55 + 29 + 14 + self._tw("M") + 8)

    def _idp_set(self, scx, n, rows):
        """One IDP/CRT set, POWER and MAJ FUNC, centred on scx."""
        y_idp, y_crt, y_names, y_up, sw_top, y_down, box_y0, box_y1 = rows
        pw, ph = 58, 124        # POWER: O6 POWER's guard
        mw, mh = 58, 136        # MAJ FUNC: O6 OUTPUT's 3-position guard
        ow = max(1, int(self.s))
        hw = self._idp_hw()
        self._rect(scx - hw, box_y0, scx + hw, box_y1,
                   fill="", outline=C_GUARD_LO, width=ow)
        self._text(scx, y_idp, "IDP/", size=10)
        self._text(scx, y_crt, "CRT %d" % n, size=10)
        pcx, mcx = scx - 55, scx + 55
        self._text(pcx, y_names, "POWER", size=SETTING_SIZE)
        self._text(mcx, y_names, "MAJ FUNC", size=SETTING_SIZE)
        self._text(pcx, y_up, "ON", size=SETTING_SIZE)
        self._text(mcx, y_up, "GNC", size=SETTING_SIZE)
        ptop = sw_top + (mh - ph) / 2.0
        pos = IDP_POWER_POS.index(self.idp_power[n - 1])
        self._guarded_toggle(pcx - pw / 2, ptop, pcx + pw / 2, ptop + ph,
                             pos, npos=2)
        self._hit("idp_power", n, pcx - pw / 2, ptop, pcx + pw / 2, ptop + ph)
        mf = self.idp_mf[n - 1]
        mx1, mx2 = mcx - mw / 2, mcx + mw / 2
        if mf == 3:
            # ILLEGAL is not a place the paddle can be: end-on, ringed
            # in red, as MEDS2's pane shows it.
            self._guarded_toggle(mx1, sw_top, mx2, sw_top + mh, 1, npos=3)
            r = mw * 0.60
            cy = sw_top + mh / 2.0
            self._oval(mcx - r, cy - r, mcx + r, cy + r, fill="",
                       outline=MF_RING, width=max(2, int(3 * self.s)))
        else:
            self._guarded_toggle(mx1, sw_top, mx2, sw_top + mh,
                                 MAJ_FUNC_POS.index(MF_NAMES[mf]), npos=3)
        self._hit("idp_mf", n, mx1, sw_top, mx2, sw_top + mh)
        self._vtext(mx2 + 14 + SETTING_SIZE * 2 / 3.0,
                    sw_top + mh / 2.0, "SM")
        self._text(pcx, y_down, "OFF", size=SETTING_SIZE)
        self._text(mcx, y_down, "PL", size=SETTING_SIZE)

    def _draw_r11(self, x0, y0, x1):
        """IDP/CRT 4's POWER and MAJ FUNC, which in the orbiter sit beside the
        aft keyboard on panel R11 (Crew Software Interface figure 2-3).  It
        has no IDP/CRT SEL: the aft keyboard reaches only IDP 4.  Returns the
        inset's bottom edge."""
        # C2's margins: the set's box 5 in from the inset's left side, as C2's
        # sets are from theirs, and as far from the bottom as from the top.
        # The right side gets 4 more, because _rect_panel's dark right-hand
        # bevel lies over the panel face while the light left one reads as
        # panel: equal numbers looked lopsided.
        pad = 10
        rows = self._idp_rows(y0)
        y1 = rows[7] + (rows[6] - y0)
        left, right = 5, 5 + 4
        # As wide as the set and those margins: R11_W left a strip on the
        # right (owner, 2026-10-02).
        width = left + 2 * self._idp_hw() + right
        self._rect_panel(x0, y0, x0 + width, y1)
        self._idp_set(x0 + left + self._idp_hw(), 4, rows)
        return y1

    def _draw_idp_load(self, x0, y0, x1):
        """Panel O6's INTEGRATED DISPLAY PROCESSOR inset: LOAD switches 1-4,
        momentary, thrown down to load.  Returns the inset's bottom edge."""
        pad = 10
        th10 = self._th(10)
        th12 = self._th(12)
        ths = self._th(SETTING_SIZE)
        gw, gh = 58, 124
        y_title = y0 + pad + th10
        y_nums = y_title + th10 + pad + th12
        y_load = y_nums + th12 + pad + ths
        sw_top = y_load + ths + pad
        y1 = sw_top + gh + 2 * pad
        self._rect_panel(x0, y0, x1, y1)
        cx = (x0 + x1) / 2.0
        self._text(cx, y_title, "INTEGRATED DISPLAY PROCESSOR", size=10)
        self._text(cx, y_load, "LOAD", size=SETTING_SIZE)
        tw = self._mw(self._tkfont(SETTING_SIZE), "LOAD") / max(self.s, 0.01)
        tx = cx + tw / 2.0 + 5
        t = ths * 0.45
        self._poly([(tx, y_load - t), (tx + 2 * t, y_load - t),
                    (tx + t, y_load + t)], fill=C_INK, outline="")
        width = x1 - x0
        for k in range(N_IDP_LOAD):
            gx = x0 + width * (2 * k + 1) / (2.0 * N_IDP_LOAD)
            self._text(gx, y_nums, str(k + 1), size=12)
            pos = 1 if self.idp_load[k] else 0
            self._guarded_toggle(gx - gw / 2, sw_top, gx + gw / 2, sw_top + gh,
                                 pos, npos=2)
            self._hit("idp_load", k + 1, gx - gw / 2, sw_top, gx + gw / 2,
                      sw_top + gh)
        return y1

    def _pb_size(self):
        """THE pushbutton size, shared by every pushbutton on the panel
        (owner, 2026-10-01): IPL's 50, or larger if this host's font needs it
        to hold the widest DAP legend, or two legend lines over a lamp strip.
        Fonts that are wider in design units (macOS's) grow every button
        alike rather than shrinking the legends to illegibility."""
        lines = set()
        for leg, _w, _m, _c in DAP_PB.values():
            lines.update(l for l in leg.split("\n") if l)
        lines.update(("ATT", "REF", "AUTO", "MAN"))
        widest = max(self._tw(l) for l in lines)
        ls = self._linespace(SETTING_SIZE) / max(self.s, 0.01)
        face_w = widest + 8
        face_h = 2 * ls + 4 + PBI_LAMP_H + 4
        return max(PB_SIZE, face_w + 12, face_h + 12)

    def _adi_geom(self):
        """The ADI inset's horizontal plan: switch centres relative to its left
        edge, and the width that holds them with margins."""
        gap = 18
        gw = 58
        well = gw * 1.08 / 2.0
        side = gw / 2.0 + 14 + self._tw("M")
        wA, wE, wR = (self._tw(c) for c in ("ATTITUDE", "ERROR", "RATE"))
        step = max(2 * well + gap, (wA + wE) / 2.0 + gap, (wE + wR) / 2.0 + gap)
        left = 12 + max(side + self._tw("M") / 2.0, wA / 2.0)
        right = 12 + max(side + self._tw("M") / 2.0, wR / 2.0)
        return left, step, left + 2 * step + right

    def _adi_width(self):
        return self._adi_geom()[2]

    def _dap_plan(self):
        """The DAP grid's button gap and the pane width that holds it: the gap
        is wide enough that no two column captions touch."""
        caps = ("X", "Y", "Z", "ROLL", "PITCH", "YAW")
        widest = max(self._tw(c) for c in caps)
        g = max(16.0, widest - self.pb + 12)
        return g, 6 * self.pb + 5 * g + 2 * 24

    def _dap_width(self):
        return self._dap_plan()[1]

    def _draw_crew(self, x0, y0, x1):
        """The three ADI switch groups -- F6 (CDR), F8 (PLT), A6U (aft) --
        one above the other, each with its ATT REF pushbutton, and A6U's
        SENSE switch.  Returns the bottom of the last."""
        y = y0
        for i, st in enumerate(ADI_STATIONS):
            y1 = self._draw_adi(x0, y, x1, i, st)
            y = y1 + PANE_GAP
        return y1

    def _pbi_halves(self, x1, y1, x2, y2, c, down, lit):
        """A lighted pushbutton whose face is split into legends lit on their
        own -- the drag chute's ARM 1/ARM 2: one over the other ('split' v)
        or side by side."""
        self._pushbutton(x1, y1, x2, y2, "", down=down)
        dx = 2 if down else 0
        fx1, fy1, fx2, fy2 = x1 + 6 + dx, y1 + 6 + dx, x2 - 6 + dx, y2 - 6 + dx
        if c.get("split", "v") == "v":
            mid = (fy1 + fy2) / 2.0
            parts = ((fx1, fy1, fx2, mid), (fx1, mid, fx2, fy2))
        else:
            mid = (fx1 + fx2) / 2.0
            parts = ((fx1, fy1, mid, fy2), (mid, fy1, fx2, fy2))
        for (a1, b1, a2, b2), half, on in zip(parts, c["halves"], lit):
            fill = (C_ANN[half[2]] if len(half) > 2 else C_PBI_LIT) if on else C_PBI_DARK
            self._rect(a1, b1, a2, b2, fill=fill, outline=C_PADDLE_LO, width=1)
            self._text((a1 + a2) / 2.0, (b1 + b2) / 2.0, half[0], size=SETTING_SIZE)

    def _pbi(self, x1, y1, x2, y2, legend, down, lit, color=None):
        """A lighted pushbutton indicator, the DAP's: the panel's pushbutton
        with its legend centred in the face above a lamp strip, which PASS
        lights.  The button is sized (_pb_size) so the legend fits at
        SETTING_SIZE, and the lamp has its own space below it -- it no longer
        paints over a second legend line."""
        self._pushbutton(x1, y1, x2, y2, "", down=down)
        dx = 2 if down else 0
        cx = (x1 + x2) / 2.0 + dx
        fy1, fy2 = y1 + 6 + dx, y2 - 6 + dx          # the face
        ly2 = fy2 - 3
        ly1 = ly2 - PBI_LAMP_H                       # where the legend is centred against
        half = (x2 - 6 + dx - 5 - (x1 + 6 + dx + 5)) / 2.0 * PBI_LAMP_DRAW_W
        lx1, lx2 = cx - half, cx + half
        on = C_ANN[color] if color else C_PBI_LIT
        self._rect(lx1, ly2 - PBI_LAMP_DRAW_H, lx2, ly2, fill=on if lit else C_PBI_DARK,
                   outline=C_PADDLE_LO, width=1)
        lines = [l for l in legend.split("\n") if l]
        if not lines:
            return
        ls = self._linespace(SETTING_SIZE) / max(self.s, 0.01)
        mid = (fy1 + 2 + ly1 - 2) / 2.0
        top = mid - ls * len(lines) / 2.0
        if len(lines) > 1:         # clear of the taller lamp; one-line legends stay put
            top -= PBI_LAMP_DRAW_H - PBI_LAMP_H - 3
        for j, l in enumerate(lines):
            self._text(cx, top + ls * (j + 0.5), l, size=SETTING_SIZE)

    def _draw_dap(self, x0, y0, x1, st):
        """One station's ORBITAL DAP pushbuttons, as panel C3 (forward) or A6U
        (aft) has them.  Returns the inset's bottom."""
        pad = 10
        th10 = self._th(10)
        ths = self._th(SETTING_SIZE)
        b = self.pb
        g = self._dap_plan()[0]                  # between buttons
        n = 6
        grid_w = n * b + (n - 1) * g
        gx0 = (x0 + x1) / 2.0 - grid_w / 2.0
        colx = [gx0 + c * (b + g) for c in range(n)]
        y_title = y0 + pad + th10
        y_grp1 = y_title + th10 + pad + ths
        row0 = y_grp1 + ths + pad / 2.0
        y_mm = row0 + b + pad + th10 / 2.0 + ths
        y_grp2 = y_mm + ths + pad / 2.0 + ths
        y_sub = y_grp2 + ths + pad / 2.0 + ths
        row1 = y_sub + ths + pad / 2.0
        rows = [row0, row1, row1 + b + g, row1 + 2 * (b + g)]
        y1 = rows[3] + b + pad
        self._rect_panel(x0, y0, x1, y1)
        self._text((x0 + x1) / 2.0, y_title,
                   "ORBITAL DAP" if st == "FWD" else "ORBITER DAP", size=10)

        def bracket(c0, c1, y, caption):
            """A group caption over columns c0..c1, with its rule."""
            xa, xb = colx[c0], colx[c1] + b
            self._text((xa + xb) / 2.0, y, caption, size=SETTING_SIZE)
            tw = self._tw(caption)
            ry = y + ths * 0.15
            mid = (xa + xb) / 2.0
            for a, z in ((xa, mid - tw / 2.0 - 4), (mid + tw / 2.0 + 4, xb)):
                if z > a:
                    self._line(a, ry, z, ry, fill=C_INK, width=max(1, int(self.s)))

        bracket(0, 1, y_grp1, "SELECT")
        bracket(2, 5, y_grp1, "CONTROL")
        bracket(0, 5, y_mm, "MANUAL MODE")
        bracket(0, 2, y_grp2, "TRANSLATION")
        bracket(3, 5, y_grp2, "ROTATION")
        for c, cap in enumerate(("X", "Y", "Z", "ROLL", "PITCH", "YAW")):
            self._text(colx[c] + b / 2.0, y_sub, cap, size=SETTING_SIZE)
        for r, names in enumerate(DAP_GRID):
            for c, k in enumerate(names):
                bx, by = colx[c], rows[r]
                self._pbi(bx, by, bx + b, by + b, DAP_PB[k][0],
                          self.dap[st][k], self.dap_lamp[st][k])
                self._hit("dap", (st, k), bx, by, bx + b, by + b)
        return y1

    # ---- section D: FCS CHANNEL, OMS ENG, TRIM, AUTO/MAN, CROSSFEED --------
    #
    # Each pane is drawn by a function that, given measure=True, only returns
    # the width and height it needs; redraw() packs them into a column right
    # of the DAP one and stretches each row's panes to the column's width.

    def _rule_caption(self, xa, xb, y, caption, size=SETTING_SIZE):
        """A caption centred over xa..xb with a rule out to each end, as the
        SCOM drawings print OVERRIDE and OFF across a row of switches."""
        self._text((xa + xb) / 2.0, y, caption, size=size)
        tw = self._tw(caption, size)
        ry = y + self._th(size) * 0.15
        mid = (xa + xb) / 2.0
        for a, z in ((xa, mid - tw / 2.0 - 4), (mid + tw / 2.0 + 4, xb)):
            if z > a:
                self._line(a, ry, z, ry, fill=C_INK, width=max(1, int(self.s)))

    def _toggle_row(self, x0, y0, x1, title, caps, top, side, bottom, values,
                    positions, kind, measure=False, h=None):
        """A titled row of three-position switches with one legend above the
        row (up), one down each outer side (middle), one below (down) -- FCS
        CHANNEL and OMS ENG as SCOM draws them.  Returns (width, height)."""
        pad, gap = 10, 18
        th10, ths = self._th(10), self._th(SETTING_SIZE)
        gw, gh = 58, 136
        well = gw * 1.08 / 2.0
        n = len(caps)
        step = max(2 * well + gap, max(self._tw(c) for c in caps) + gap)
        side_w = gw / 2.0 + 14 + self._tw("M")
        inner = (n - 1) * step + 2 * side_w
        width = max(inner, self._tw(title, 10) + 24,
                    self._tw(top) + 2 * gw, self._tw(bottom) + 2 * gw) + 2 * 16
        y_title = y0 + pad + th10
        y_cap = y_title + th10 + pad + ths
        y_top = y_cap + ths + pad / 2.0 + ths
        sw_top = y_top + ths + pad
        y_bot = sw_top + gh + pad + ths
        height = y_bot + ths + pad - y0
        if measure:
            return width, height
        self._rect_panel(x0, y0, x1, y0 + max(height, h or 0))
        cx = (x0 + x1) / 2.0
        c0 = cx - (n - 1) * step / 2.0
        cols = [c0 + i * step for i in range(n)]
        self._rule_caption(cols[0] - side_w + 6, cols[-1] + side_w - 6, y_title, title, 10)
        for gx, c in zip(cols, caps):
            self._text(gx, y_cap, c, size=SETTING_SIZE)
        span = (cols[0] - gw / 2.0, cols[-1] + gw / 2.0)
        self._rule_caption(span[0], span[1], y_top, top)
        for i, gx in enumerate(cols):
            pos = positions.index(values[i])
            self._guarded_toggle(gx - gw / 2, sw_top, gx + gw / 2, sw_top + gh, pos, npos=3)
            self._hit(kind, i, gx - gw / 2, sw_top, gx + gw / 2, sw_top + gh)
        lx = gw / 2.0 + 14 + self._tw("M") / 2.0
        self._vtext(cols[0] - lx, sw_top + gh / 2.0, side)
        self._vtext(cols[-1] + lx, sw_top + gh / 2.0, side)
        self._rule_caption(span[0], span[1], y_bot, bottom)
        return width, height

    def _draw_fcs(self, x0, y0, x1, measure=False, h=None):
        return self._toggle_row(x0, y0, x1, "FCS CHANNEL", ("1", "2", "3", "4"),
                                "OVERRIDE", "AUTO", "OFF", self.fcs_ch, FCS_CH_POS,
                                "fcs", measure, h)

    def _draw_oms(self, x0, y0, x1, measure=False, h=None):
        return self._toggle_row(x0, y0, x1, "OMS ENG", ("LEFT", "RIGHT"),
                                "ARM", "ARM/PRESS", "OFF",
                                [self.oms_eng[sd] for sd in OMS_SIDES], OMS_ENG_POS,
                                "oms", measure, h)

    def _draw_trim(self, x0, y0, x1, measure=False, h=None):
        """TRIM RHC/PNL, the CDR's (left end of F3) and the PLT's (right
        end): ENABLE above, INHIBIT below.  Returns (width, height)."""
        pad, gap = 10, 18
        th10, ths = self._th(10), self._th(SETTING_SIZE)
        gw, gh = 58, 124
        step = max(gw * 1.08 + gap, self._tw("INHIBIT") + gap, self._tw("ENABLE") + gap)
        width = max(step + gw * 1.08, self._tw("TRIM RHC/PNL", 10)) + 2 * 24
        y_title = y0 + pad + th10
        y_cap = y_title + th10 + pad + ths
        y_top = y_cap + ths + pad / 2.0 + ths
        sw_top = y_top + ths + pad
        y_bot = sw_top + gh + pad + ths
        height = y_bot + ths + pad - y0
        if measure:
            return width, height
        self._rect_panel(x0, y0, x1, y0 + max(height, h or 0))
        cx = (x0 + x1) / 2.0
        self._text(cx, y_title, "TRIM RHC/PNL", size=10)
        for i, sd in enumerate(TRIM_SIDES):
            gx = cx + (i - 0.5) * step
            self._text(gx, y_cap, ("LEFT", "RIGHT")[i], size=SETTING_SIZE)
            self._text(gx, y_top, "ENABLE", size=SETTING_SIZE)
            pos = TRIM_POS.index(self.trim_rhc[sd])
            self._guarded_toggle(gx - gw / 2, sw_top, gx + gw / 2, sw_top + gh, pos, npos=2)
            self._hit("trim", sd, gx - gw / 2, sw_top, gx + gw / 2, sw_top + gh)
            self._text(gx, y_bot, "INHIBIT", size=SETTING_SIZE)
        return width, height

    def _pbi_split(self, x1, y1, x2, y2, down, auto_lit, man_lit):
        """A split-legend PBI: AUTO over MAN, each half lighting on its own."""
        self._pushbutton(x1, y1, x2, y2, "", down=down)
        dx = 2 if down else 0
        fy1, fy2 = y1 + 6 + dx + 3, y2 - 6 + dx - 3
        hx1, hx2 = x1 + 6 + dx + 3, x2 - 6 + dx - 3
        mid = (fy1 + fy2) / 2.0
        # UNLIT, THE BUTTON'S OWN FACE: the DAP strips' dark grey under the
        # black legends was "very hard to read" (owner, 2026-10-01).  A lit
        # half fills with the lamp colour; a thin rule divides the two.
        for (ya, yb), legend, lit in (((fy1, mid - 1), "AUTO", auto_lit),
                                      ((mid + 1, fy2), "MAN", man_lit)):
            if lit:
                self._rect(hx1, ya, hx2, yb, fill=C_PBI_LIT, outline=C_PADDLE_LO, width=1)
            self._text((hx1 + hx2) / 2.0, (ya + yb) / 2.0, legend, size=SETTING_SIZE)
        self._line(hx1, mid, hx2, mid, fill=C_PADDLE_LO, width=1)

    def _draw_am(self, x0, y0, x1, sd, measure=False, h=None):
        """F2's (CDR) or F4's (PLT) BODY FLAP and SPD BK/THROT pushbuttons,
        captioned below as printed.  Returns (width, height)."""
        pad, gap = 10, 18
        th10 = self._th(10)
        ls = self._linespace(SETTING_SIZE) / max(self.s, 0.01)
        b = self.pb
        colw = max([b] + [self._tw(l) for k in AM_PBS for l in AM_CAPTION[k].split("\n")])
        width = 2 * colw + gap + 2 * 24
        top = y0 + pad + 2 * th10 + pad
        y_cap = top + b + pad / 2.0
        height = y_cap + 2 * ls + pad - y0
        if measure:
            return width, height
        self._rect_panel(x0, y0, x1, y0 + max(height, h or 0))
        cx = (x0 + x1) / 2.0
        for i, k in enumerate(AM_ORDER[sd]):
            bx = cx + (i - 0.5) * (colw + gap)
            auto_lit, man_lit = self.am_lamp[(sd, k)]
            self._pbi_split(bx - b / 2.0, top, bx + b / 2.0, top + b,
                            self.am[(sd, k)], auto_lit, man_lit)
            self._hit("am", (sd, k), bx - b / 2.0, top, bx + b / 2.0, top + b)
            for j, l in enumerate(AM_CAPTION[k].split("\n")):
                self._text(bx, y_cap + ls * (j + 0.5), l, size=SETTING_SIZE)
        return width, height

    def _draw_xfeed(self, x0, y0, x1, measure=False, h=None):
        """O7's MASTER RCS CROSSFEED: thrown sideways, FEED FROM LEFT and
        FEED FROM RIGHT beside it and OFF above.  Returns (width, height)."""
        pad = 10
        th10, ths = self._th(10), self._th(SETTING_SIZE)
        ls = self._linespace(SETTING_SIZE) / max(self.s, 0.01)
        gw, gh = 136, 58
        side_w = max(self._tw(w) for w in ("FEED", "FROM", "RIGHT"))
        width = max(gw + 2 * (side_w + 14), self._tw("RCS CROSSFEED", 10)) + 2 * 24
        y_t1 = y0 + pad + th10
        y_t2 = y_t1 + 2 * th10
        y_off = y_t2 + th10 + pad + ths
        sw_top = y_off + ths + pad / 2.0
        height = max(sw_top + gh, sw_top + gh / 2.0 + 1.5 * ls) + pad - y0
        if measure:
            return width, height
        self._rect_panel(x0, y0, x1, y0 + max(height, h or 0))
        cx = (x0 + x1) / 2.0
        self._text(cx, y_t1, "MASTER", size=10)
        self._text(cx, y_t2, "RCS CROSSFEED", size=10)
        self._text(cx, y_off, "OFF", size=SETTING_SIZE)
        sx1, sx2 = cx - gw / 2.0, cx + gw / 2.0
        pos = XFEED_POS.index(self.xfeed)
        self._guarded_toggle_h(sx1, sw_top, sx2, sw_top + gh, pos, npos=3)
        self._hit("xfeed", None, sx1, sw_top, sx2, sw_top + gh)
        cy = sw_top + gh / 2.0
        for x, words in ((sx1 - 14 - side_w / 2.0, ("FEED", "FROM", "LEFT")),
                         (sx2 + 14 + side_w / 2.0, ("FEED", "FROM", "RIGHT"))):
            for j, w in enumerate(words):
                self._text(x, cy + (j - 1) * ls, w, size=SETTING_SIZE)
        return width, height

    def _set_fcs(self, i, value):
        old = self.fcs_ch[i]
        self.fcs_ch[i] = value
        self._announce("C3 FCS CHANNEL %d" % (i + 1), old, value)
        self._changed()

    def _set_oms(self, sd, value):
        old = self.oms_eng[sd]
        self.oms_eng[sd] = value
        self._announce("C3 OMS ENG %s" % ("LEFT" if sd == "L" else "RIGHT"), old, value)
        self._changed()

    def _set_trim(self, sd, value):
        old = self.trim_rhc[sd]
        self.trim_rhc[sd] = value
        self._announce("F3 TRIM RHC/PNL %s" % ("LEFT" if sd == "L" else "RIGHT"), old, value)
        self._changed()

    def _set_xfeed(self, value):
        old = self.xfeed
        self.xfeed = value
        self._announce("O7 MASTER RCS CROSSFEED", old, value)
        self._changed()

    def _set_am(self, key, down):
        sd, k = key
        old = "ON" if self.am[key] else "OFF"
        self.am[key] = down
        self._announce("%s %s AUTO/MAN" % (AM_PANEL[sd], "BODY FLAP" if k == "BF"
                                           else "SPD BK/THROT"), old, "ON" if down else "OFF")
        self._changed()

    def _set_dap(self, st, k, down):
        old = "ON" if self.dap[st][k] else "OFF"
        self.dap[st][k] = down
        self._announce("%s DAP %s" % (DAP_PANEL[st], k), old, "ON" if down else "OFF")
        self._changed()

    def _tw(self, text, size=SETTING_SIZE):
        """A caption's width in design units, as this host's font draws it.
        Pixel widths are cached by font: measuring every caption afresh on
        every redraw took seconds once the panel windows had a few hundred
        controls between them."""
        f = self._tkfont(size)
        key = (str(f), text)
        px = self._measure.get(key)
        if px is None:
            px = self._measure[key] = f.measure(text)
        return px / max(self.s, 0.01)

    def _mw(self, f, text):
        """f.measure(text), remembered (a round trip to the X server each time)."""
        key = (str(f), text)
        px = self._measure.get(key)
        if px is None:
            px = self._measure[key] = f.measure(text)
        return px

    def _linespace(self, size):
        f = self._tkfont(size)
        key = (str(f), None)
        px = self._measure.get(key)
        if px is None:
            px = self._measure[key] = f.metrics("linespace")
        return px

    def _draw_adi(self, x0, y0, x1, i, st):
        """One station's ADI ATTITUDE / ERROR / RATE switches and ATT REF
        pushbutton, as SCOM printed page 2.7-5 arranges them; on A6U, SENSE
        beside ATT REF, captioned SENSE and -Z above it and -X below (page
        2.7-7).  Returns the inset's bottom.

        THE CONTROLS ARE THE PANEL'S STANDARD SIZES -- the 58 x 136
        three-position and 58 x 124 two-position guards and the IPL
        pushbutton -- and the pane is made to hold them: the SCOM drawings
        are not to scale, so copying each one's proportions gives a panel
        whose like controls differ (owner, 2026-10-01).  Every horizontal
        position comes from text measured in this host's font."""
        pad = 10
        gap = 18                                 # least air between captions and rings
        th10 = self._th(10)
        ths = self._th(SETTING_SIZE)
        ls = self._linespace(SETTING_SIZE) / max(self.s, 0.01)
        gw, gh = 58, 136                         # O6 OUTPUT's 3-position guard
        sgw, sgh = 58, 124                       # O6 POWER's 2-position guard
        b = self.pb
        well = gw * 1.08 / 2.0                   # the round well's radius
        # The stacked LVLH / MED legends sit as C2's SM does: 14 beyond the
        # guard's edge, plus their own half-width.
        left, step, width = self._adi_geom()
        c0 = x0 + left + ((x1 - x0) - width) / 2.0
        cols = [c0, c0 + step, c0 + 2 * step]
        y_title = y0 + pad + th10
        y_cap = y_title + th10 + pad + ths
        y_top = y_cap + ths + pad + ths
        top = y_top + ths + pad
        y_bot = top + gh + pad + ths
        row = y_bot + ths + 2 * pad
        if st == "A":
            # SENSE, -Z, the switch, -X: its column sets the row's height.
            s_cap = row + ls * 0.5
            s_z = s_cap + ls
            s_top = s_z + ls * 0.5 + pad / 2.0
            s_x = s_top + sgh + pad / 2.0 + ls * 0.5
            bottom = max(row + b, s_x + ls * 0.5)
        else:
            bottom = row + b
        y1 = bottom + pad
        self._rect_panel(x0, y0, x1, y1)
        self._text((x0 + x1) / 2.0, y_title, "ADI", size=10)
        for gx, cap in zip(cols, ("ATTITUDE", "ERROR", "RATE")):
            self._text(gx, y_cap, cap, size=SETTING_SIZE)
        self._text(cols[0], y_top, "INRTL", size=SETTING_SIZE)
        self._text((cols[1] + cols[2]) / 2.0, y_top, "HIGH", size=SETTING_SIZE)
        for gx, f in zip(cols, ADI_FIELDS):
            positions = ADI_ATT_POS if f == "att" else ADI_LEVEL_POS
            pos = positions.index(self.adi["%s_%s" % (st, f)])
            self._guarded_toggle(gx - gw / 2, top, gx + gw / 2, top + gh, pos, npos=3)
            self._hit("adi", (st, f), gx - gw / 2, top, gx + gw / 2, top + gh)
        self._vtext(cols[0] - gw / 2 - 14 - self._tw("M") / 2.0, top + gh / 2.0, "LVLH")
        self._vtext(cols[2] + gw / 2 + 14 + self._tw("M") / 2.0, top + gh / 2.0, "MED")
        self._text(cols[0], y_bot, "REF", size=SETTING_SIZE)
        self._text((cols[1] + cols[2]) / 2.0, y_bot, "LOW", size=SETTING_SIZE)
        # ATT REF under ATTITUDE.  Its legend is the largest size whose two
        # lines fit the face (the face is the button less its 6-unit bezel).
        bx = cols[0]
        self._pushbutton(bx - b / 2, row, bx + b / 2, row + b, "", down=self.attref[i])
        face = b - 12 - 4
        lsize = 10
        while lsize > 6:
            lls = self._linespace(lsize) / max(self.s, 0.01)
            if 2 * lls <= face and self._tw("ATT", lsize) <= face:
                break
            lsize -= 1
        lls = self._linespace(lsize) / max(self.s, 0.01)
        dx = 2 if self.attref[i] else 0
        mid = row + b / 2.0 + dx
        self._text(bx + dx, mid - lls * 0.5, "ATT", size=lsize)
        self._text(bx + dx, mid + lls * 0.5, "REF", size=lsize)
        self._hit("attref", i, bx - b / 2, row, bx + b / 2, row + b)
        if st == "A":
            sx = (cols[1] + cols[2]) / 2.0
            self._text(sx, s_cap, "SENSE", size=SETTING_SIZE)
            self._text(sx, s_z, "-Z", size=SETTING_SIZE)
            pos = SENSE_POS.index(self.sense)
            self._guarded_toggle(sx - sgw / 2, s_top, sx + sgw / 2, s_top + sgh, pos, npos=2)
            self._hit("sense", None, sx - sgw / 2, s_top, sx + sgw / 2, s_top + sgh)
            self._text(sx, s_x, "-X", size=SETTING_SIZE)
        return y1

    def _lamp(self, gx, y, caption, state, size=10, mark=None):
        """Caption then disk, the pair centred on gx.

        The disk's diameter is the caption's cap height, and its centre
        is on the caps' centre rather than on the em box's.
        """
        f = self._tkfont(size)
        ascent = float(helvetica.ascent(f))
        descent = float(helvetica.descent(f))
        digit_em, cap_em = font_em(FONT_FAMILY)
        em = self._mw(f, "0123456789") / (10 * digit_em)
        cap = cap_em * em
        s = max(self.s, 0.01)
        d = cap / s
        gap = 0.5 * d
        tw = self._mw(f, caption) / s
        tx = gx - (tw + gap + d) / 2.0
        self._text(tx, y, caption, size=size, anchor="w")
        # anchor w centres the linespace; the baseline is (a - d)/2 below.
        cy = y + ((ascent - descent) / 2.0 - cap / 2.0) / s
        lx = tx + tw + gap
        self._oval(lx, cy - d / 2.0, lx + d, cy + d / 2.0,
                   fill=C_LAMP[state], outline=C_INK,
                   width=max(1, int(self.s)))
        if mark:                           # for a script's circle: the disk
            self._mark(mark, lx, cy - d / 2.0, lx + d, cy + d / 2.0)

    # ---- control bodies -------------------------------------------------

    def _guarded_toggle(self, x1, y1, x2, y2, pos, npos):
        """Vertical paddle switch on a circular well."""
        self._draw_paddle(x1, y1, x2, y2, pos, npos)

    def _guarded_toggle_h(self, x1, y1, x2, y2, pos, npos):
        """Horizontal paddle switch on a circular well."""
        self._draw_paddle_h(x1, y1, x2, y2, pos, npos)

    def _draw_paddle(self, x1, y1, x2, y2, pos, npos):
        """Bat-handle paddle, throwing up/down in the well."""
        self._bat_handle((x1 + x2) / 2.0, (y1 + y2) / 2.0,
                         x2 - x1, y2 - y1, pos, npos, axis="y")

    def _draw_paddle_h(self, x1, y1, x2, y2, pos, npos):
        """Bat-handle paddle, throwing left/right in the well."""
        self._bat_handle((x1 + x2) / 2.0, (y1 + y2) / 2.0,
                         x2 - x1, y2 - y1, pos, npos, axis="x")

    def _switch_disk(self, cx, cy, r):
        """Circular well behind the paddle, centred on the throw's mid position."""
        ow = max(1, int(self.s))
        self._oval(cx - r, cy - r, cx + r, cy + r,
                   fill=C_WELL, outline="#4a4840", width=ow)

    def _bushing(self, cx, cy, r):
        """Circular mounting nut the handle pivots in."""
        ow = max(1, int(self.s))
        self._oval(cx - r * 1.25, cy - r * 1.25, cx + r * 1.25, cy + r * 1.25,
                   fill="#6e6b60", outline="#3a3830", width=ow)
        self._oval(cx - r, cy - r, cx + r, cy + r,
                   fill="#b0ada0", outline="#5a584c", width=ow)
        self._oval(cx - r * 0.55, cy - r * 0.55, cx + r * 0.55, cy + r * 0.55,
                   fill="#3a3830", outline="#1a1a18", width=1)

    def _bat_handle(self, cx, cy, well_w, well_h, pos, npos, axis="y"):
        """Front-view bat-handle toggle.

        Thrown positions show the handle in the plane of the panel.
        The centre of a 3-position switch points at the camera, so the
        paddle is seen end-on.
        """
        span = well_h if axis == "y" else well_w
        thick = well_w if axis == "y" else well_h
        # Thrown-paddle cap width is 2 * 0.30 * thick; disk diameter is
        # twice that, then 10% smaller.
        paddle_w = thick * 0.60
        self._switch_disk(cx, cy, paddle_w * 0.90)
        br = thick * 0.20
        self._bushing(cx, cy, br)
        t = pos / float(npos - 1) if npos > 1 else 0.0
        if npos == 3 and pos == 1:
            self._bat_face(cx, cy, thick)
            return
        sign = -1.0 if t < 0.5 else 1.0
        self._bat_thrown(cx, cy, thick, span, sign, axis, br)

    def _bat_face(self, cx, cy, thick):
        """End-on paddle: the handle is pointing at the viewer."""
        rx, ry = thick * 0.40, thick * 0.36
        ow = max(1, int(self.s))
        # Drop shadow
        self._oval(cx - rx + 1.5, cy - ry + 2, cx + rx + 1.5, cy + ry + 2,
                   fill="#2a2a22", outline="")
        self._oval(cx - rx, cy - ry, cx + rx, cy + ry,
                   fill=C_PADDLE, outline=C_PADDLE_LO, width=ow)
        # Specular blob, upper left
        self._oval(cx - rx * 0.55, cy - ry * 0.65,
                   cx + rx * 0.05, cy - ry * 0.05,
                   fill="#ffffff", outline="")
        # Rim groove
        irx, iry = rx * 0.55, ry * 0.55
        self._oval(cx - irx, cy - iry, cx + irx, cy + iry,
                   fill="", outline=C_PADDLE_GROOVE, width=ow)

    def _bat_thrown(self, cx, cy, thick, span, sign, axis, br):
        """Paddle thrown along axis: sign -1 is up/left, +1 is down/right."""
        length = span * 0.40
        base_h = thick * 0.13
        tip_h = thick * 0.30
        along = tip_h * 0.70          # oval flattened along the shaft
        ow = max(1, int(self.s))
        # Neck starts just past the bushing so the handle reads as pivoting.
        neck = br * 0.35
        if axis == "y":
            y0 = cy + sign * neck
            y1 = cy + sign * length
            y_join = y1 - sign * along * 0.95
            pts = [
                (cx - base_h, y0),
                (cx + base_h, y0),
                (cx + tip_h, y_join),
                (cx - tip_h, y_join),
            ]
            shadow = [(x + 1.2, y + 1.8 * sign) for x, y in pts]
            self._poly(shadow, fill="#2a2a22", outline="", width=0)
            self._poly(pts, fill=C_PADDLE, outline=C_PADDLE_LO, width=ow)
            self._oval(cx - tip_h, y1 - along, cx + tip_h, y1 + along,
                       fill=C_PADDLE, outline=C_PADDLE_LO, width=ow)
            # Highlight along the left edge and on the cap
            self._line(cx - base_h * 0.45, y0,
                       cx - tip_h * 0.55, y_join,
                       fill="#ffffff", width=max(1, int(1.5 * self.s)))
            self._oval(cx - tip_h * 0.55, y1 - along * 0.70,
                       cx + tip_h * 0.05, y1 - along * 0.05,
                       fill="#ffffff", outline="")
        else:
            x0 = cx + sign * neck
            x1 = cx + sign * length
            x_join = x1 - sign * along * 0.95
            pts = [
                (x0, cy - base_h),
                (x0, cy + base_h),
                (x_join, cy + tip_h),
                (x_join, cy - tip_h),
            ]
            shadow = [(x + 1.8 * sign, y + 1.2) for x, y in pts]
            self._poly(shadow, fill="#2a2a22", outline="", width=0)
            self._poly(pts, fill=C_PADDLE, outline=C_PADDLE_LO, width=ow)
            self._oval(x1 - along, cy - tip_h, x1 + along, cy + tip_h,
                       fill=C_PADDLE, outline=C_PADDLE_LO, width=ow)
            self._line(x0, cy - base_h * 0.45,
                       x_join, cy - tip_h * 0.55,
                       fill="#ffffff", width=max(1, int(1.5 * self.s)))
            self._oval(x1 - along * 0.70, cy - tip_h * 0.55,
                       x1 - along * 0.05, cy + tip_h * 0.05,
                       fill="#ffffff", outline="")

    def _talkback(self, x1, y1, x2, y2, state, legend_always=None):
        """Electromechanical flag window: GRAY, BP, RUN, or IPL.

        legend_always is the word silk-screened on a MODE talkback in the
        SCOM figure ('RUN').  It is shown when the flag is in that state;
        barberpole / IPL replace it.
        """
        # Recessed bezel
        self._rect(x1 - 3, y1 - 3, x2 + 3, y2 + 3,
                   fill=C_BEZEL, outline="#1a1a1a",
                   width=max(1, int(self.s)))
        self._rect(x1, y1, x2, y2, fill=C_TB_GRAY, outline="#111", width=1)
        if state == "BP":
            self._barberpole(x1 + 1, y1 + 1, x2 - 1, y2 - 1)
        elif state == "GRAY":
            self._rect(x1 + 1, y1 + 1, x2 - 1, y2 - 1,
                       fill=C_TB_GRAY, outline="")
        else:
            # RUN or IPL flag
            self._rect(x1 + 1, y1 + 1, x2 - 1, y2 - 1,
                       fill=C_TB_LEGEND, outline="")
            word = state if state != "RUN" or legend_always is None else legend_always
            # Anchor=c centres the em box, which puts the capitals high; as in
            # _pushbutton, move down by half the descent to centre the ink.
            f = self._tkfont(TB_WORD_SIZE)
            y_fix = (helvetica.descent(f) / 2.0) / max(self.s, 0.01)
            self._text((x1 + x2) / 2.0, (y1 + y2) / 2.0 + y_fix, word,
                       size=TB_WORD_SIZE)

    def _pushbutton(self, x1, y1, x2, y2, label, down=False):
        fill = C_BTN_DOWN if down else C_BTN
        dx = 2 if down else 0
        # Bezel
        self._rect(x1, y1, x2, y2, fill=C_GUARD, outline=C_GUARD_LO,
                   width=max(2, int(1.5 * self.s)))
        m = 6
        iy1, iy2 = y1 + m + dx, y2 - m + dx
        self._rect(x1 + m + dx, iy1, x2 - m + dx, iy2,
                   fill=fill, outline=C_PADDLE_LO, width=1)
        if not label:
            return
        # Anchor=c centres Tk's ascent-plus-descent box, which is not where
        # a digit's ink is: the digit runs from the baseline, (ascent -
        # descent)/2 below the anchor, up by the cap height.  Put that centre
        # on the face's.  (This shifted by half the descent, which is the same
        # thing only where the ascent is the cap height -- Nimbus Sans on
        # Linux, nearly -- and left the numerals 2.5 points low on macOS.)
        f = self._tkfont(14)
        digit_em, cap_em = font_em(FONT_FAMILY)
        cap = cap_em * self._mw(f, "0123456789") / (10 * digit_em)
        y_fix = (cap / 2.0 - (helvetica.ascent(f) - helvetica.descent(f)) / 2.0) \
            / max(self.s, 0.01)
        self._text((x1 + x2) / 2.0 + dx, (iy1 + iy2) / 2.0 + y_fix,
                   label, size=14)

    # ---- mouse ----------------------------------------------------------

    def _find(self, x, y):
        for kind, index, x1, y1, x2, y2 in self._hits:
            if x1 <= x <= x2 and y1 <= y <= y2:
                return kind, index, x1, y1, x2, y2
        return None

    def _zone(self, y, y1, y2, npos):
        """Which of npos vertical slots was clicked?  0 = up."""
        if npos <= 1:
            return 0
        t = (y - y1) / float(y2 - y1) if y2 != y1 else 0.5
        t = 0.0 if t < 0 else 1.0 if t > 1 else t
        z = int(t * npos)
        return npos - 1 if z >= npos else z

    # WAIT USER.  A crew script's 'wait user' holds until someone clicks in
    # this window -- the time to arrange windows and start a recording before
    # a demonstration.  The cursor says so, and the click that carries on is
    # taken here, so it moves no control.
    WAIT_CURSOR = "question_arrow"

    def wait_for_click(self, done):
        self._user_wait = done
        for win in self.wins.values():
            win._cursor_hits = None
            win.cv.configure(cursor=self.WAIT_CURSOR)
        # NSTS_PANEL_AUTOCLICK=<seconds>: A TEST OF 'wait user'.  The click
        # arrives through the canvas's own binding, as a real one would.
        auto = os.environ.get("NSTS_PANEL_AUTOCLICK", "")
        try:
            ms = int(float(auto) * 1000)
        except ValueError:
            ms = None
        if ms is not None:
            log("NSTS_PANEL_AUTOCLICK: clicking in %.1f s" % (ms / 1000.0))
            self.root.after(ms, lambda: self.wins["O6"].cv.event_generate(
                "<ButtonPress-1>", x=5, y=5, when="tail"))

    def _on_leave(self, _event):
        # A 'wait user' keeps its cursor: the window usually appears with the
        # pointer elsewhere, and clearing it on the way out left the arrow.
        if self._user_wait is None:
            self.cv.configure(cursor="")

    def _on_motion(self, event):
        if self._held is not None and self._held[0] == "ctl_rot":
            key = self._held[1]
            pick = self._rot_pick(key, event.x, event.y)
            if pick is not None and pick != self.ctl[key]:
                self._set_ctl(key, pick)
            return
        if self._user_wait is not None:
            if str(self.cv.cget("cursor")) != self.WAIT_CURSOR:
                self.cv.configure(cursor=self.WAIT_CURSOR)
            return
        hit = self._find(event.x, event.y)
        want = bool(hit)
        if want != self._cursor_hits:
            self._cursor_hits = want
            self.cv.configure(cursor="hand2" if want else "")

    def _on_press(self, event):
        self._held_t0 = time.monotonic()
        if self._user_wait is not None:
            done, self._user_wait = self._user_wait, None
            for win in self.wins.values():
                win._cursor_hits = False
                win.cv.configure(cursor="")
            done()
            return
        hit = self._find(event.x, event.y)
        if hit is None:
            return
        kind, index, x1, y1, x2, y2 = hit
        if kind == "power":
            z = self._zone(event.y, y1, y2, 2)
            self._set_power(index, POWER_POS[z])
        elif kind == "output":
            z = self._zone(event.y, y1, y2, 3)
            self._set_output(index, OUTPUT_POS[z])
        elif kind == "mode":
            z = self._zone(event.y, y1, y2, 3)
            self._set_mode(index, MODE_POS[z])
        elif kind == "ipl_source":
            z = self._zone(event.y, y1, y2, 3)
            self._set_ipl_source(IPL_SOURCE_POS[z])
        elif kind == "ipl":
            self._set_ipl(index, True)
            self._held = (kind, index)
        elif kind == "rhc":
            self._set_rhc(index, True)
            self._held = (kind, index)
        elif kind == "bfc_display":
            z = self._zone(event.y, y1, y2, 2)
            self._set_bfc_display(BFC_DISPLAY_POS[z])
        elif kind == "bfc_select":
            z = self._zone(event.y, y1, y2, 3)
            self._set_bfc_select(BFC_SELECT_POS[z])
        elif kind == "bfc_disengage":
            z = self._zone(event.x, x1, x2, 2)
            self._set_bfc_disengage(BFC_DISENGAGE_POS[z])
        elif kind == "idp_power":
            z = self._zone(event.y, y1, y2, 2)
            self._set_idp_power(index, IDP_POWER_POS[z])
        elif kind == "idp_mf":
            z = self._zone(event.y, y1, y2, 3)
            self._set_idp_mf(index, MF_NAMES.index(MAJ_FUNC_POS[z]))
        elif kind == "kybd_sel":
            z = self._zone(event.x, x1, x2, 2)
            positions = LEFT_SEL_POS if index == "left" else RIGHT_SEL_POS
            self._set_kybd_sel(index, positions[z])
        elif kind == "idp_load":
            self._set_idp_load(index, True)
            self._held = (kind, index)
        elif kind == "adi":
            st, f = index
            z = self._zone(event.y, y1, y2, 3)
            self._set_adi(st, f, (ADI_ATT_POS if f == "att" else ADI_LEVEL_POS)[z])
        elif kind == "sense":
            z = self._zone(event.y, y1, y2, 2)
            self._set_sense(SENSE_POS[z])
        elif kind == "attref":
            self._set_attref(index, True)
            self._held = (kind, index)
        elif kind == "dap":
            self._set_dap(index[0], index[1], True)
            self._held = (kind, index)
        elif kind == "fcs":
            z = self._zone(event.y, y1, y2, 3)
            self._set_fcs(index, FCS_CH_POS[z])
        elif kind == "oms":
            z = self._zone(event.y, y1, y2, 3)
            self._set_oms(OMS_SIDES[index], OMS_ENG_POS[z])
        elif kind == "trim":
            z = self._zone(event.y, y1, y2, 2)
            self._set_trim(index, TRIM_POS[z])
        elif kind == "xfeed":
            z = self._zone(event.x, x1, x2, 3)
            self._set_xfeed(XFEED_POS[z])
        elif kind == "am":
            self._set_am(index, True)
            self._held = (kind, index)
        elif kind == "ctl":
            c = PC.CONTROLS[index]
            if PC.is_button(index):
                self._set_ctl(index, True)
                self._held = (kind, index)
            elif c["kind"] == "cb":
                self._set_ctl(index, "IN" if self.ctl[index] == "OUT" else "OUT")
            elif c["kind"] == "rot":
                # TO WHERE IT IS CLICKED, in one turn, and dragged on from
                # there: stepping one detent per click, and the long way
                # round as often as not, is not how a hand turns a knob
                # (owner, 2026-10-02).
                pick = self._rot_pick(index, event.x, event.y)
                if pick is not None and pick != self.ctl[index]:
                    self._set_ctl(index, pick)
                self._held = ("ctl_rot", index)
            elif c["kind"] != "lamp":
                pos = c["positions"]
                z = (self._zone(event.x, x1, x2, len(pos)) if c["kind"] == "h3"
                     else self._zone(event.y, y1, y2, len(pos)))
                self._set_ctl(index, pos[z])
                if pos[z] in (c.get("spring") or ()):
                    self._held = ("ctl_spring", index)      # back when let go


    # A MOMENTARY BUTTON IS HELD AT LEAST THIS LONG, contact and picture alike.
    # A quick click let go in well under PASS's 160 ms switch-reading period
    # (GR2 at 6.25 Hz), so PASS could miss it, and the pressed look was gone
    # before it could be seen (owner, 2026-10-02).
    MIN_PRESS_S = 0.4

    def _on_release(self, event):
        if self._held is None:
            return
        kind, index = self._held
        self._held = None
        if kind == "ctl_rot":
            return                          # a drag of a rotary ends
        if kind in ("ctl_spring",):
            self._release(kind, index)
            return
        left = self.MIN_PRESS_S - (time.monotonic() - getattr(self, "_held_t0", 0.0))
        if left > 0:
            self.root.after(int(left * 1000), lambda: self._release(kind, index))
        else:
            self._release(kind, index)

    def _release(self, kind, index):
        if kind == "ipl":
            self._set_ipl(index, False)
        elif kind == "rhc":
            self._set_rhc(index, False)
        elif kind == "idp_load":
            self._set_idp_load(index, False)
        elif kind == "attref":
            self._set_attref(index, False)
        elif kind == "dap":
            self._set_dap(index[0], index[1], False)
        elif kind == "am":
            self._set_am(index, False)
        elif kind == "ctl":
            self._set_ctl(index, False)
        elif kind == "ctl_spring":
            self._set_ctl(index, PC.CONTROLS[index]["default"])

    def _set_power(self, i, value):
        old = self.power[i]
        self.power[i] = value
        self._announce("%s POWER" % GPCS[i], old, value)
        self._changed()

    def _set_output(self, i, value):
        old = self.output[i]
        self.output[i] = value
        self._announce("%s OUTPUT" % GPCS[i], old, value)
        self._changed()

    def _set_mode(self, i, value):
        old = self.mode[i]
        self.mode[i] = value
        self._announce("%s MODE" % GPCS[i], old, value)
        self._changed()

    def _set_ipl(self, i, down):
        old = "ON" if self.ipl[i] else "OFF"
        new = "ON" if down else "OFF"
        self.ipl[i] = down
        if down and self.mode[i] != "HALT":
            new += " (ignored: not in HALT)"
        self._announce("%s IPL" % GPCS[i], old, new)
        self._changed()

    def _set_ipl_source(self, value):
        old = self.ipl_source
        self.ipl_source = value
        self._announce("IPL SOURCE", old, value)
        self._changed()

    def _set_bfc_display(self, value):
        old = self.bfc_display
        self.bfc_display = value
        self._announce("BFC CRT DISPLAY", old, value)
        self._changed()

    def _set_bfc_select(self, value):
        old = self.bfc_select
        self.bfc_select = value
        self._announce("BFC CRT SELECT", old, value)
        self._changed()

    def _set_bfc_disengage(self, value):
        old = self.bfc_disengage
        self.bfc_disengage = value
        self._announce("BFC DISENGAGE", old, value)
        self._changed()

    def _set_rhc(self, i, down):
        old = "ON" if self.rhc[i] else "OFF"
        self.rhc[i] = down
        self._announce("%s RHC BFC ENGAGE" % RHCS[i], old,
                       "ON" if down else "OFF")
        self._changed()

    def _set_adi(self, st, f, value):
        key = "%s_%s" % (st, f)
        old = self.adi[key]
        self.adi[key] = value
        self._announce("%s ADI %s" % (ADI_STATION_NAME[st].split()[0],
                                      {"att": "ATTITUDE", "err": "ERROR",
                                       "rate": "RATE"}[f]), old, value)
        self._changed()

    def _set_sense(self, value):
        old = self.sense
        self.sense = value
        self._announce("A6U SENSE", old, value)
        self._changed()

    def _set_attref(self, i, down):
        old = "ON" if self.attref[i] else "OFF"
        self.attref[i] = down
        self._announce("%s ATT REF" % ADI_STATION_NAME[ADI_STATIONS[i]].split()[0],
                       old, "ON" if down else "OFF")
        self._changed()

    # ---- the IDP controls -------------------------------------------------

    def _set_idp_power(self, n, value, heard=False):
        old = self.idp_power[n - 1]
        if value == old:
            return
        self.idp_power[n - 1] = value
        self._announce("IDP/CRT %d POWER%s" % (n, " (heard)" if heard else ""),
                       old, value)
        self._idp_publish()
        self.redraw()

    def _set_idp_mf(self, n, mf, heard=False):
        old = self.idp_mf[n - 1]
        mf &= 3
        if mf == old:
            return
        self.idp_mf[n - 1] = mf
        self._announce("IDP/CRT %d MAJ FUNC%s" % (n, " (heard)" if heard else ""),
                       MF_NAMES[old], MF_NAMES[mf])
        self._idp_publish()
        self.redraw()

    def _set_kybd_sel(self, side, value, heard=False):
        old = self.kybd_sel[side]
        if value == old:
            return
        self.kybd_sel[side] = value
        self._announce("%s IDP/CRT SEL%s" % (side.upper(), " (heard)" if heard else ""),
                       old, value)
        self._idp_publish()
        self.redraw()

    def _set_idp_load(self, n, down):
        old = self.idp_load[n - 1]
        self.idp_load[n - 1] = down
        self._announce("IDP %d LOAD" % n, "ON" if old else "OFF",
                       "ON" if down else "OFF")
        if down and not old:
            self._idp_send(n, TAG_IDP_LOAD)
        self.redraw()

    def kybd_mask(self, n):
        """KYBD_SEL for IDP n: bit 0 the left keyboard, bit 1 the right."""
        m = 0
        if self.kybd_sel["left"] == str(n):
            m |= 1
        if self.kybd_sel["right"] == str(n):
            m |= 2
        return m

    def _idp_send(self, n, *words):
        payload = struct.pack(">%dH" % len(words), *words)
        # Noted BEFORE sending: the echo can arrive before sendto returns.
        with self._rx_lock:
            self._idp_sent.append((time.monotonic(), n, payload))
            del self._idp_sent[:-64]
        try:
            self.idp_sock.sendto(payload, (D.GROUP, idp_port(n)))
            self._idp_send_failed = False
        except OSError as e:
            if not self._idp_send_failed:
                log("cannot send on IDP%d's bus: %s" % (n, e))
            self._idp_send_failed = True

    def _idp_publish(self):
        for n in range(1, N_IDP_SW + 1):
            self._idp_send(n, TAG_IDP_POWER,
                           1 if self.idp_power[n - 1] == "ON" else 0)
            self._idp_send(n, TAG_SET_MAJOR_FUNC, self.idp_mf[n - 1])
            if n <= N_IDP_C2:           # IDP 4 has no IDP/CRT SEL
                self._idp_send(n, TAG_KYBD_SEL, self.kybd_mask(n))

    def _idp_tick(self):
        """Every IDP_REPUBLISH_MS: take in what was heard, then re-assert."""
        self._idp_adopt()
        self._idp_publish()
        self.root.after(IDP_REPUBLISH_MS, self._idp_tick)

    def _listen_idp(self):
        """Thread: note every IDP_POWER, SET_MAJOR_FUNC and KYBD_SEL anybody
        else sends to IDPs 1-4."""
        socks = self._idp_socks
        if not socks:
            return
        while True:
            try:
                ready, _, _ = select.select(list(socks), [], [])
            except OSError:
                return
            for sock in ready:
                try:
                    data, _ = sock.recvfrom(65536)
                except OSError:
                    continue
                if len(data) < 4:
                    continue
                tag, value = struct.unpack(">HH", data[:4])
                if tag not in (TAG_IDP_POWER, TAG_SET_MAJOR_FUNC, TAG_KYBD_SEL):
                    continue            # FILL, CLOCK, POLL, HEARTBEAT, ...
                n = socks[sock]
                with self._rx_lock:
                    # An echo comes back within milliseconds; anything older
                    # was never heard, and must not mask a real command.
                    now = time.monotonic()
                    self._idp_sent[:] = [e for e in self._idp_sent
                                         if now - e[0] < ECHO_WINDOW_S]
                    echo = next((e for e in self._idp_sent
                                 if e[1] == n and e[2] == data), None)
                    if echo is not None:
                        self._idp_sent.remove(echo)
                        continue
                    self._idp_rx.append((n, tag, value))

    def _idp_adopt(self):
        """Move the switches to what was heard.  A KYBD_SEL's SET bit moves a
        SEL switch to that IDP; a clear bit alone says nothing about where
        the switch is."""
        with self._rx_lock:
            rx, self._idp_rx = self._idp_rx, []
        for n, tag, value in rx:
            if tag == TAG_IDP_POWER:
                self._set_idp_power(n, "ON" if value else "OFF", heard=True)
            elif tag == TAG_SET_MAJOR_FUNC:
                self._set_idp_mf(n, value, heard=True)
            elif tag == TAG_KYBD_SEL:
                if value & 1 and str(n) in LEFT_SEL_POS:
                    self._set_kybd_sel("left", str(n), heard=True)
                if value & 2 and str(n) in RIGHT_SEL_POS:
                    self._set_kybd_sel("right", str(n), heard=True)

    def set_crt(self, value):
        """BFC CRT DISPLAY and SELECT from the field value: 0 is DISPLAY OFF."""
        if value == 0:
            self._set_bfc_display("OFF")
            return
        for pos, v in CRT_SELECT_VALUE.items():
            if v == value:
                self._set_bfc_select(pos)
                self._set_bfc_display("ON")
                return
        raise ValueError("BFC CRT SELECT is 0-3, not %r" % value)

    def set_gpc_id(self, gpc_id):
        """Wire a different column: its switches, and its ID, are published."""
        if not 1 <= gpc_id <= N_GPC:
            raise ValueError("GPC ID is 1-%d, not %r" % (N_GPC, gpc_id))
        self._announce("wired GPC", GPCS[self.wired], GPCS[gpc_id - 1])
        self.wired = gpc_id - 1
        self._changed()

    def set_term_a(self, on):
        self._announce("I/O TERM A", "ON" if self.term_a else "OFF",
                       "ON" if on else "OFF")
        self.term_a = on
        self._changed()

    def set_activity(self, i, state):
        """Light ACTIVITY lamp i (0 = MM1): OFF, READY (green), BUSY (red).

        An indicator, not a control: _tick() calls this from what it hears
        of the mass memories' READY lines.
        """
        if state not in ACTIVITY_STATES:
            raise ValueError("ACTIVITY state must be one of %s, not %r"
                             % (", ".join(ACTIVITY_STATES), state))
        old = self.activity[i]
        self.activity[i] = state
        self._announce("%s ACTIVITY" % MMUS[i], old, state)
        self.redraw()


# ---- scripted playback ----------------------------------------------------
#
# discretePanel.py's language, so a rig that drives that panel can drive this
# one; see its "scripted playback" for why a crew sequence has to be a timed
# script rather than a static override.  The script is a CREW SCRIPT: the
# language, the parser and the player are crewscript.py's, and crewscript.HELP
# lists every command (it is the end of --help).  The panel commands move the
# controls, so the window, the log and the bus agree; `do` below carries them
# out.
SCRIPT_HELP = ("crew script: '<seconds> <command>' lines -- panel "
               "commands, 'keys [KB1|KB2|KB3] KEY ...', 'subtitle TEXT' -- and "
               "'wait gpc <n> mode-tb RUN|IPL|BP [timeout <s>]', after which times "
               "count from when it is met.  Panel commands act on the primary GPC "
               "until 'gpc <n>' moves them to another column.  Every command is "
               "listed at the end of this help.")
SCRIPT_EPILOG = "crew script commands (--script FILE):\n" + crewscript.HELP
IPL_HOLD_MS = 250
TB_WORD_SIZE = 9               # RUN / IPL on a talkback flag


# ---------------------------------------------------------------------------
# RECORDING: every control a PERSON moves goes out as the script line that
# would move it (crewscript.send_record, port base + 89), for recordscript.py
# to collect into a draft script.  Hooked on the setters every path goes
# through -- a click, a key, a drag -- so nothing is missed by being reached
# some other way.  Three things are NOT a person's action and are not sent:
# whatever a playing script does (panel._rec_quiet, counted up around the
# player's 'do'), what is merely HEARD back from the IDPs (heard=True), and a
# release -- a pushbutton letting go or a spring-loaded switch returning,
# which the press already implies.  The GPC switches are per column, so a
# 'gpc N' line goes before each of them (recordscript.py drops repeats).
def _rec_xfeed(v):
    return {"FROM LEFT": "left", "FROM RIGHT": "right"}.get(v, v.lower())


_RECORD = {
    "_set_power":  lambda s, i, v: ("gpc", i, "power %s" % v.lower()),
    "_set_output": lambda s, i, v: ("gpc", i, "output %s" % v.lower()),
    "_set_mode":   lambda s, i, v: ("gpc", i, "mode %s" % {"STBY": "standby"}.get(v, v.lower())),
    "_set_ipl":    lambda s, i, down: ("gpc", i, "ipl") if down else None,
    "_set_ipl_source": lambda s, v: "source %s" % {"MMU 1": "mm1", "MMU 2": "mm2"}.get(v, v.lower()),
    "_set_bfc_display": lambda s, v: "display %s" % v.lower(),
    "_set_bfc_select": lambda s, v: "select %s" % v,
    "_set_bfc_disengage": lambda s, v: "disengage %s" % v.lower(),
    "_set_rhc":    lambda s, i, down: "rhcengage %s" % RHCS[i].lower() if down else None,
    "_set_adi":    lambda s, st, f, v: "adi %s %s %s" % (st.lower(), f, v.lower()),
    "_set_sense":  lambda s, v: "sense %s" % v.lower(),
    "_set_attref": lambda s, i, down: "attref %s" % ADI_STATIONS[i].lower() if down else None,
    "_set_idp_power": lambda s, n, v, heard=False: None if heard else "idppower %d %s" % (n, v.lower()),
    "_set_idp_mf": lambda s, n, mf, heard=False:
        None if heard or MF_NAMES[mf & 3] == "ILLEGAL" else "majfunc %d %s" % (n, MF_NAMES[mf & 3].lower()),
    "_set_kybd_sel": lambda s, side, v, heard=False: None if heard else "kybdsel %s %s" % (side, v),
    "_set_idp_load": lambda s, n, down: "idpload %d" % n if down else None,
    "_set_fcs":    lambda s, i, v: "fcs %d %s" % (i + 1, v.lower()),
    "_set_oms":    lambda s, sd, v: "omseng %s %s" % ({"L": "left", "R": "right"}[sd], v.lower()),
    "_set_trim":   lambda s, sd, v: "trim %s %s" % ({"L": "left", "R": "right"}[sd], v.lower()),
    "_set_xfeed":  lambda s, v: "xfeed %s" % _rec_xfeed(v),
    "_set_am":     lambda s, key, down: ("%s %s" % ("bodyflap" if key[1] == "BF" else "spdbk",
                                                     {"L": "cdr", "R": "plt"}[key[0]])) if down else None,
    "_set_dap":    lambda s, st, k, down: "dap %s %s" % (DAP_PANEL[st].lower(), k.lower()) if down else None,
    "_set_ctl":    lambda s, key, v: _rec_ctl(key, v),
}


def _rec_ctl(key, v):
    c = PC.CONTROLS[key]
    if PC.is_button(key):
        return "press %s" % key if v else None
    if c.get("spring") and v == c.get("default"):
        return None                     # a spring-loaded switch going home
    return "switch %s %s" % (key, v)


def _control_sound(name, what, line):
    # The recorder formatters already exclude releases, echoes and spring returns.
    verb = line.split()[0]
    side = "aft" if aft_station_panel(what.split()[0]) else "fwd"
    kind = "button" if verb in ("press", "ipl", "rhcengage", "attref", "idpload",
                                "bodyflap", "spdbk", "dap") else "switch"
    if name == "_set_ctl":
        control = PC.CONTROLS[line.split()[1]]
        if control["kind"] == "rot":
            kind = "rotary"
    if verb == "mode":
        kind = "mode"
    crewscript.environmental_event("%s %s %s" % (kind, side, what), D.PORT_BASE)


def _recording(name, fmt):
    orig = getattr(PanelO6, name)

    def wrapper(self, *a, **k):
        self._audio_change = None
        r = orig(self, *a, **k)
        quiet = getattr(self, "_rec_quiet", 0)
        sound = self._audio_change and getattr(self, "_environmental_audio", False)
        if quiet and not sound:
            return r
        try:
            out = fmt(self, *a, **k)
        except Exception:                 # a recording must never break a control
            return r
        if out is None:
            return r
        if sound:
            _control_sound(name, self._audio_change, out[-1] if isinstance(out, tuple) else out)
        if quiet:
            return r
        if isinstance(out, tuple):
            # EVERY TIME, not only on a change: a recording may begin after
            # the last change was sent.  recordscript.py drops the repeats.
            _tag, i, line = out
            crewscript.send_record("panel", "gpc %d" % (i + 1), D.PORT_BASE)
            out = line
        crewscript.send_record("panel", out, D.PORT_BASE)
        return r
    wrapper.__name__ = name
    setattr(PanelO6, name, wrapper)


for _n, _f in _RECORD.items():
    _recording(_n, _f)


# autocircle's SECONDS when a script gives none: how long a control stays
# circled after it moves (it was circled 1 s before, crewscript.AUTOCIRCLE_LEAD_S).
AUTOCIRCLE_S = 1.0


def _on(word):
    return word.lower() in ("on", "1", "set", "true")


def _run_script(panel, entries, quit_after_ms=None, source=None):
    root = panel.root
    # WHICH COLUMN THE SCRIPT IS DRIVING.  Every column now drives its own
    # computer, so a script that brings up more than one GPC has to be able
    # to say which it means: `gpc <n>` moves the target, and it stays there
    # until moved again.  Starts at the primary column, so a script that
    # never mentions a GPC behaves exactly as it did when only one was
    # published.
    target = [panel.wired]

    from scriptclock import ScriptClock
    script_clock = ScriptClock()

    def vehicle_after(ms, callback):
        script_clock.schedule(root.after, ms / 1000.0, callback)

    def do(verb, arg):
        # THE SCRIPT'S OWN ACTIONS ARE NOT RECORDED: see _RECORD.
        panel._rec_quiet = getattr(panel, "_rec_quiet", 0) + 1
        w = target[0]
        try:
            return _do(verb, arg)
        finally:
            panel._rec_quiet -= 1
            if panel.autocircle is not None:
                try:
                    for name in moved(verb, arg, w):
                        panel.auto_circle(name)
                except (ValueError, KeyError, IndexError) as err:
                    log("autocircle: %s %s: %s" % (verb, arg, err))

    def moved(verb, arg, w):
        """The panel features a scripted command moves, by the names 'circle'
        takes (feature_name), for 'autocircle'.  w is the column the command
        was aimed at.  Edgekeys, keys, hand controllers, the ground and the
        commands that are not controls move nothing here."""
        a = arg.split()
        col = {"mode": "mode", "ipl": "ipl", "power": "power", "output": "output"}
        if verb in col:
            return ["%s%d" % (col[verb], w + 1)]
        one = {"source": "iplsource", "display": "bfcdisplay", "select": "bfcselect",
               "disengage": "disengage", "sense": "sense", "xfeed": "xfeed"}
        if verb in one:
            return [one[verb]]
        if verb == "crt":
            return ["bfcdisplay"] + (["bfcselect"] if int(arg) else [])
        if verb in ("rhcengage", "bodyflap", "spdbk"):
            return ["%s-%s" % (verb, a[0].lower())]
        if verb == "bfsengage":
            return ["rhcengage-cdr" if _on(arg) else "disengage"]
        if verb in ("idppower", "majfunc"):
            return ["%s%d" % (verb, int(a[0]))]
        if verb == "idpload":
            return ["idpload%d" % int(arg)]
        if verb == "kybdsel":
            return ["kybdsel-" + a[0].lower()]
        if verb == "adi":
            f = {"att": "att", "attitude": "att", "err": "err", "error": "err",
                 "rate": "rate"}[a[1].lower()]
            return ["adi-%s-%s" % (a[0].lower(), f)]
        if verb == "attref":
            return ["attref-" + arg.strip().lower()]
        if verb == "dap":
            st = {"C3": "FWD", "FWD": "FWD", "A6U": "AFT", "AFT": "AFT"}[a[0].upper()]
            return ["dap-%s-%s" % (DAP_PANEL[st].lower(), a[1].lower())]
        if verb == "fcs":
            return ["fcs%d" % int(a[0])]
        if verb in ("omseng", "trim"):
            return ["%s-%s" % (verb, {"l": "left", "r": "right"}[a[0][0].lower()])]
        if verb in ("switch", "press"):
            return [a[0].lower()]
        if verb == "bit":
            reg, num, on = a[0].upper(), int(a[1]), _on(a[2])
            if reg == "A" and num == TERM_B_BIT:
                return ["output%d" % (w + 1)]
            if reg == "B" and num in BFS_ENGAGE_BITS:
                return ["rhcengage-cdr" if on else "disengage"]
            if reg == "B" and num in CRT_SELECT_BITS:
                return ["bfcdisplay", "bfcselect"]
        return []

    def autocircle_words(arg):
        """autocircle [SECONDS] [COLOR] [DIAMETER]: a leading number is
        SECONDS (1 if there is none); after it a word is COLOR, a number
        DIAMETER."""
        words = arg.split()
        seconds, colour, diam = AUTOCIRCLE_S, "yellow", 2.0
        if words and re.fullmatch(r"\d+\.?\d*|\.\d+", words[0]):
            seconds = float(words.pop(0))
        for word in words:
            try:
                diam = float(word)
            except ValueError:
                colour = word
        return seconds, colour, diam

    def plan(steps):
        """For the Player's _plan: what autocircle will circle for each of
        these steps when it runs, [(feature, colour, diameter), ...] -- worked
        out ahead, following the 'gpc N' and 'autocircle' lines among them,
        since the circles go up before any of them has happened."""
        col, on = target[0], panel.autocircle
        out = []
        for verb, arg in steps:
            if verb == "gpc":
                col = int(arg) - 1
            elif verb == "autocircle":
                sec, colour, diam = autocircle_words(arg)
                on = (sec, colour, diam) if sec > 0 else None
            try:
                names = moved(verb, arg, col) if on is not None else []
            except (ValueError, KeyError, IndexError):
                names = []
            out.append([(n, on[1], on[2]) for n in names])
        return out

    def marks(e, on):
        """autocircle's circle on what a wait is on: GPC N's MODE talkback."""
        if e.get("kind") == "wait":
            panel.wait_circle("modetb%d" % e["gpc"], on)

    def _do(verb, arg):
        w = target[0]
        if verb == "gpc":
            n = int(arg)
            if not 1 <= n <= N_GPC:
                raise SystemExit("panelO6: script: GPC must be 1 to %d, got %r"
                                 % (N_GPC, arg))
            target[0] = n - 1
            # Selecting a computer to work on implies it is powered: a script need not say so, and a viewer is not left
            # wondering how an unpowered GPC is running (owner, 2026-11-16).  A later `power off` still takes it down.
            if panel.power[n - 1] != "ON":
                panel._set_power(n - 1, "ON")
        elif verb == "mode":
            name = {"STANDBY": "STBY"}.get(arg.upper(), arg.upper())
            if name not in MODE_POS:
                raise SystemExit("panelO6: unknown mode %r" % arg)
            panel._set_mode(w, name)
        elif verb == "ipl":
            panel._set_ipl(w, True)
            vehicle_after(IPL_HOLD_MS, lambda: panel._set_ipl(w, False))
        elif verb == "source":
            name = {"MM1": "MMU 1", "MM2": "MMU 2",
                    "OFF": "OFF"}.get(arg.upper())
            if name is None:
                raise SystemExit("panelO6: unknown source %r" % arg)
            panel._set_ipl_source(name)
        elif verb == "crt":
            panel.set_crt(int(arg))
        elif verb == "bfsengage":
            bfsengage(_on(arg))
        elif verb == "gpcid":
            panel.set_gpc_id(int(arg))
        elif verb == "bit":
            reg, num, val = arg.split()
            reg = D.REG_A if reg.upper() == "A" else D.REG_B
            num, on = int(num), _on(val)
            if reg == D.REG_A and num == TERM_A_BIT:
                panel.set_term_a(on)
            elif reg == D.REG_A and num == TERM_B_BIT:
                panel._set_output(w, "TERMINATE" if on else "NORMAL")
            elif reg == D.REG_B and num in BFS_ENGAGE_BITS:
                bfsengage(on)
            elif reg == D.REG_B and num in CRT_SELECT_BITS:
                place = 1 << (len(CRT_SELECT_BITS) - 1
                              - CRT_SELECT_BITS.index(num))
                v = panel.crt_value()
                panel.set_crt(v | place if on else v & ~place)
            else:
                D.publish(panel.sock, D.SET if on else D.RESET, reg,
                          D.bit_mask(num), port=D.gpc_port(w + 1))
        elif verb == "idppower":
            n, val = arg.split()
            panel._set_idp_power(c2_idp(n), "ON" if _on(val) else "OFF")
        elif verb == "majfunc":
            n, val = arg.split()
            if val.upper() not in MAJ_FUNC_POS:
                raise SystemExit("panelO6: MAJ FUNC is GNC, SM or PL, not %r" % val)
            panel._set_idp_mf(c2_idp(n), MF_NAMES.index(val.upper()))
        elif verb == "adi":
            st, f, val = arg.upper().split()
            f = {"ATT": "att", "ATTITUDE": "att", "ERR": "err", "ERROR": "err",
                 "RATE": "rate"}[f]
            panel._set_adi(st, f, val)
        elif verb == "sense":
            panel._set_sense(arg.upper())
        elif verb == "dap":
            st, k = arg.upper().split()
            st = {"C3": "FWD", "FWD": "FWD", "A6U": "AFT", "AFT": "AFT"}[st]
            k = {"FREE DRIFT": "FREE"}.get(k, k)
            panel._set_dap(st, k, True)
            vehicle_after(DAP_HOLD_MS, lambda: panel._set_dap(st, k, False))
        elif verb == "fcs":
            n, val = arg.split()
            panel._set_fcs(int(n) - 1, position("FCS CHANNEL", val, FCS_CH_POS))
        elif verb == "omseng":
            sd, val = arg.split()
            panel._set_oms(sd[0].upper(), position("OMS ENG", val, OMS_ENG_POS))
        elif verb == "xfeed":
            panel._set_xfeed({"LEFT": "FROM LEFT", "RIGHT": "FROM RIGHT",
                              "OFF": "OFF"}[arg.strip().upper()])
        elif verb == "trim":
            sd, val = arg.split()
            panel._set_trim(sd[0].upper(), position("TRIM RHC/PNL", val, TRIM_POS))
        elif verb in ("bodyflap", "spdbk"):
            key = ({"CDR": "L", "PLT": "R"}[arg.strip().upper()],
                   "BF" if verb == "bodyflap" else "SB")
            panel._set_am(key, True)
            vehicle_after(AM_HOLD_MS, lambda: panel._set_am(key, False))
        elif verb == "switch":
            key, _, val = arg.strip().partition(" ")
            key, val = key.lower(), val.strip().upper()
            pos = next(p for p in PC.positions_of(key) if p.upper() == val)
            panel._set_ctl(key, pos)
            c = PC.CONTROLS[key]
            if pos in (c.get("spring") or ()):
                vehicle_after(c.get("hold_ms", 500),
                           lambda k=key, d=c["default"]: panel._set_ctl(k, d))
        elif verb == "press":
            key = arg.strip().lower()
            panel._set_ctl(key, True)
            vehicle_after(PC.CONTROLS[key].get("hold_ms", 500),
                       lambda k=key: panel._set_ctl(k, False))
        elif verb == "circle":
            words = arg.split()
            name, colour, diam = words[0].lower(), "yellow", 2.0
            for w in words[1:]:
                try:
                    diam = float(w)
                except ValueError:
                    colour = w
            try:
                root.winfo_rgb(colour)
            except tk.TclError:
                raise SystemExit("panelO6: circle: %r is not a colour" % colour)
            panel.set_circle(name, colour, diam)
        elif verb == "nocircle":
            panel.set_circle(None)
        elif verb == "autocircle":
            seconds, colour, diam = autocircle_words(arg)
            try:
                root.winfo_rgb(colour)
            except tk.TclError:
                raise SystemExit("panelO6: autocircle: %r is not a colour" % colour)
            panel.set_autocircle(seconds, colour, diam)
        elif verb == "attref":
            i = ADI_STATIONS.index(arg.upper())
            panel._set_attref(i, True)
            vehicle_after(ATT_REF_HOLD_MS, lambda: panel._set_attref(i, False))
        elif verb == "edgekey":
            # NOT A CREW-PANEL SWITCH: the edgekeys are the MDU's own, under
            # each display, and MEDS2 runs them without the GPC.  So the
            # press goes to the MEDS2 processes on this port base (base + 95,
            # the channel simulatePASS's snapshot save already uses) and
            # whichever holds that CRT presses it, exactly as a click would.
            crewscript.send_meds("edgekey %s" % " ".join(arg.lower().split()),
                                 D.PORT_BASE)
        elif verb == "lps":
            # THE GROUND, not a crew panel: yaGPC2's Launch Processing System
            # model takes it and sends it over the launch data bus when the
            # GPC next interrogates.
            crewscript.send_lps(" ".join(arg.split()), D.PORT_BASE)
        elif verb in ("thc", "rhc", "sbtc", "brake"):
            # THE HAND CONTROLLERS (and the SBTC slider, sbtc.py) BELONG TO handcontrollers.py, which sends
            # the RHC every 50 ms even at rest -- so the command goes to it
            # (base + 86) and it deflects its own stick, rather than this
            # program writing contacts that program would overwrite.  It
            # answers on base + 87; no answer means no window for that
            # station is running, and the script says so instead of having
            # moved nothing in silence.
            text = "%s %s" % (verb, " ".join(arg.lower().split()))
            try:
                ack = crewscript.hc_ack_receiver(D.PORT_BASE)
                ack.setblocking(False)
            except OSError:
                ack = None
            crewscript.send_hc(text, D.PORT_BASE)

            def heard(ack=ack, text=text):
                got = ack is None
                while ack is not None:
                    try:
                        data, _a = ack.recvfrom(4096)
                    except OSError:
                        break
                    got = got or data.decode("utf-8", "replace").strip() == "ok " + text
                if ack is not None:
                    ack.close()
                if not got:
                    log("script: '%s' moved nothing -- no hand-controller window "
                        "for that station is running (the manager's HAND "
                        "CONTROLLERS buttons, or simulatePASS --rhc; sbtc.py "
                        "for `sbtc`)" % text)
            root.after(600, heard)
        elif verb == "kybdsel":
            side, val = arg.split()
            side = side.lower()
            positions = {"left": LEFT_SEL_POS, "right": RIGHT_SEL_POS}.get(side)
            if positions is None or val not in positions:
                raise SystemExit("panelO6: kybdsel is 'left 1|3' or 'right 2|3', "
                                 "not %r" % arg)
            panel._set_kybd_sel(side, val)
        elif verb == "idpload":
            n = int(arg)
            if not 1 <= n <= N_IDP_LOAD:
                raise SystemExit("panelO6: IDP LOAD is 1 to %d, not %r"
                                 % (N_IDP_LOAD, arg))
            panel._set_idp_load(n, True)
            vehicle_after(IPL_HOLD_MS, lambda: panel._set_idp_load(n, False))
        # Every other control, by its panel legend, as the crew would move it.
        elif verb == "power":
            panel._set_power(w, position("GPC POWER", arg, POWER_POS))
        elif verb == "output":
            panel._set_output(w, position("GPC OUTPUT", arg, OUTPUT_POS))
        elif verb == "display":
            panel._set_bfc_display(position("BFC CRT DISPLAY", arg, BFC_DISPLAY_POS))
        elif verb == "select":
            panel._set_bfc_select(position("BFC CRT SELECT", arg, BFC_SELECT_POS))
        elif verb == "disengage":
            panel._set_bfc_disengage(position("BFC DISENGAGE", arg, BFC_DISENGAGE_POS))
        elif verb == "rhcengage":
            i = RHCS.index(position("RHC BFC ENGAGE", arg, RHCS))
            panel._set_rhc(i, True)
            vehicle_after(IPL_HOLD_MS, lambda: panel._set_rhc(i, False))
        else:
            raise SystemExit("panelO6: unknown command %r" % verb)

    def c2_idp(word):
        n = int(word)
        if not 1 <= n <= N_IDP_SW:
            raise SystemExit("panelO6: IDP/CRT is 1 to %d (4 is on R11), not %r"
                             % (N_IDP_SW, word))
        return n

    def position(control, arg, positions):
        value = arg.strip().upper()
        if value not in positions:
            raise SystemExit("panelO6: %s is %s, not %r"
                             % (control, " | ".join(positions), arg))
        return value

    def bfsengage(on):
        if on:
            panel._set_rhc(0, True)
            vehicle_after(IPL_HOLD_MS, lambda: panel._set_rhc(0, False))
        else:
            panel._set_bfc_disengage("RIGHT")
            vehicle_after(IPL_HOLD_MS,
                       lambda: panel._set_bfc_disengage("LEFT"))

    # ONE PLAYER FOR THE WHOLE CREW SCRIPT: its clock and its waits time the
    # switches above and the keystrokes and captions alike (crewscript.py).
    if getattr(panel, "player", None) is not None:
        panel.player.stopped = True        # whatever was playing, stop it
    # WHERE THE SCRIPT HAS GOT TO IS SENT, NOT SHOWN HERE.  It went in this
    # window's title first, which was the wrong place twice over: the panel is
    # narrow in any layout with three CRTs in it, so the window manager elides
    # the title and the count is what goes -- the owner's screen read
    # "Panels O6,C3,F6,C2,R1 -- GPC / BFC / IDP -- scri..." -- and once
    # manager.py shows it properly there is no reason for a second, worse copy
    # competing for the same characters.  The title stays what it always was.
    #
    # panelO6 still plays the script, so it is still what KNOWS; it just says
    # so on port base + 96 and lets the program somebody is actually looking
    # at do the displaying.  See crewscript.send_progress and manager.py's
    # SCRIPT heading.
    def show_progress(done, total, text, where=""):
        try:
            crewscript.send_progress(
                "done" if text is None
                else "%d %d %s %s" % (done, total, where or "?", text))
        except OSError:
            pass          # a progress report is never worth failing a run for

    def log_vehicle_key(name, sent_monotonic):
        # WHAT EACH CRT SHOWED WHEN THE KEY WENT IN (its top two lines, as last announced), so that a key PASS
        # appears to have ignored can be read against the screen it met: OPS on a page that does not take OPS.
        seen = ""
        try:
            for mdu, (text, _) in sorted(panel.screens.all().items()):
                if mdu.startswith("crt"):
                    seen += " [%s: %s]" % (mdu, text[:60])
        except Exception:
            pass
        log("vehicle-key: %s monotonic=%.9f%s" % (name.upper(), sent_monotonic, seen))

    panel.player = crewscript.Player(entries, root.after, do,
                                     lambda gpc: panel.mode_tb(gpc - 1), log,
                                     wait_user=panel.wait_for_click,
                                     unattended=getattr(panel, "unattended", False),
                                     screens=panel.screens,
                                     progress=show_progress,
                                     source=source, marks=marks,
                                     plan=plan, circle=panel.lead_circle,
                                     key_trace=log_vehicle_key)
    panel.player.start()
    if quit_after_ms is not None:
        root.after(quit_after_ms, root.quit)


def _listen_control(panel):
    """Thread: 'play FILE' and 'stop' from manager.py (port base + 92), so a
    script can be started at any moment and not only at start-up.  The file is
    read and checked here; the playing itself is handed to the Tk side."""
    try:
        s = crewscript.control_receiver()
    except OSError as e:
        log("cannot listen for script commands: %s" % e)
        return
    log("script commands on %s:%d ('play FILE', 'stop', 'save FILE', 'layout FILE', 'show')"
        % (D.GROUP, D.PORT_BASE + crewscript.CONTROL_OFFSET))
    while True:
        try:
            data, _ = s.recvfrom(4096)
        except OSError:
            return
        text = data.decode("utf-8", errors="replace").strip()
        word, _, rest = text.partition(" ")
        word, rest = word.lower(), rest.strip()
        if word == "stop":
            log("script command: stop")
            panel.root.after(0, lambda: _stop_script(panel))
        elif word == "layout":
            # The manager's LAYOUT box: windows that appear from now on (an
            # OPS change) are placed from this file, as with --layout.
            log("script command: layout %s" % (rest or "(none)"))
            panel.layout_path = os.path.abspath(rest) if rest else None
        elif word == "show":
            # A SCRIPTED RUN NEVER MAPS THIS WINDOW: nobody is looking, and a
            # window that is never mapped cannot steal the keyboard.  But a
            # run started with a script is also how someone sets a vehicle up
            # before flying it by hand, and at that point the panel is exactly
            # what they want -- so it can be asked for without restarting.
            # It is withdrawn, not destroyed, so this is all it takes.
            log("script command: show the panel")
            def show_all():
                panel.may_map = True
                for w in panel.wins.values():
                    w.shown = False         # _panels_follow maps the ones wanted
                panel._panels_follow()
            panel.root.after(0, show_all)
        elif word == "station" and rest in ("fwd", "aft", "all"):
            # The manager's STATION: one station's panels, or both
            log("script command: station %s" % rest)
            def set_station(m=rest):
                panel.station = m
                panel._ops_shown = None
                panel._panels_follow()
            panel.root.after(0, set_station)
        elif word == "panels" and rest in ("all", "ops"):
            # The manager's ALL PANELS: every window, to save a layout with all
            # of them in it; 'ops' goes back to following the displays.
            log("script command: panels %s" % rest)
            panel.root.after(0, lambda m=rest: panel.set_panel_mode(m))
        elif word == "save" and rest:
            # ON THE TK THREAD.  The switches are read by the same thread
            # that writes them, so a save can never catch a control
            # half-moved.  Whoever asked waits for the file to appear.
            panel.root.after(0, lambda path=rest: _save_switches(panel, path))
        elif word in ("play", "playnow") and rest:
            try:
                with open(rest) as fh:
                    entries = crewscript.parse(fh.read(), rest)
            except (OSError, crewscript.ScriptError) as e:
                log("script command: cannot play %s: %s" % (rest, e))
                continue
            if word == "playnow":
                # Whoever sent this has just pressed Play; an opening 'wait
                # user' would only ask them to say go twice.
                dropped = 0
                while entries and entries[0]["kind"] == "wait_user":
                    entries.pop(0)
                    dropped += 1
                if dropped:
                    log("script command: skipping the opening 'wait user'")
            steps, waits = crewscript.count_entries(entries)
            log("script command: %s %s (%d steps, %d waits)" % (word, rest, steps, waits))
            panel.root.after(0, lambda e=entries, r=rest:
                             _run_script(panel, e, None, os.path.basename(r)))
        else:
            log("script command not understood: %r" % text)


def _save_switches(panel, path):
    """Write the switch positions where --restore can read them back.

    Written to a temporary beside the target and renamed, so a reader never
    sees a half-written file: the thing waiting on this is a shutdown with a
    budget, and a truncated panel.json restores a vehicle with some switches
    at their defaults -- for mode, HALT.
    """
    tmp = path + ".part"
    try:
        with open(tmp, "w") as fh:
            json.dump(panel.snapshot(), fh, indent=1, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    except OSError as e:
        log("script command: cannot save %s: %s" % (path, e))
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return
    log("script command: saved the switches to %s" % path)


def _stop_script(panel):
    if getattr(panel, "player", None) is not None and not panel.player.stopped:
        panel.player.stopped = True
        log("script stopped")


def _per_window(name):
    return property(lambda self: getattr(self.w, name),
                    lambda self, v: setattr(self.w, name, v))


for _n in ("cv", "s", "ox", "oy", "_hits", "_marks", "_bp_cache", "_wh", "_fit_passes",
           "_fit_grow", "_fit_bracket", "_fit_need", "_fit_moved", "_snugged",
           "_snug_set", "_snug_pending", "_cursor_hits", "_ref_w", "_ref_h",
           "natural", "_minsize"):
    setattr(PanelO6, _n, _per_window(_n))


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Space Shuttle panels O6, C3, F6 and C2: the GPC crew panel on the\n"
                    "discrete bus, and the IDP controls on the IDP buses.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=SCRIPT_EPILOG)
    ap.add_argument("--size", type=int, default=FULL_SIZE, metavar="N",
                    help="Scale: 768 is full size (default), 512 is 2/3, 384 is half, etc.")
    ap.add_argument("--geometry", metavar="SPEC", default=None,
                    help="Tk geometry, e.g. 948x1250+80+20 (overrides --size; "
                         "also NSTS_O6_GEOMETRY)")
    ap.add_argument("--font", metavar="FAMILY", default=None,
                    help="typeface for every legend (default $NSTS_PANEL_FONT, or "
                         "Menlo on macOS and Helvetica elsewhere)")
    ap.add_argument("--gpc-id", type=int, metavar="N", default=DEFAULT_GPC_ID,
                    help="the GPC this panel treats as primary: the column "
                         "the log marks, and the discrete channel it listens "
                         "on for mass memory READY (default 1).  It no longer "
                         "selects what is PUBLISHED -- every column now drives "
                         "its own computer on that computer's channel, port "
                         "6980 + GPC ID, and each reads its own ID in discrete "
                         "B bits 0-2.  Same numbering as yaGPC2's --gpc-id, "
                         "which now picks the same channel.")
    ap.add_argument("--port-base", type=int, metavar="N", default=None,
                    help="base of the UDP port range the buses use: the "
                         "discrete bus is base+80 (default 6900).  The same "
                         "option as on yaGPC2 and MEDS2.py. "
                         "NSTS_BUS_PORT_BASE sets it too.")
    ap.add_argument("--ssp", metavar="FILE", default=None,
                    help="the payload standard switch panels' names file (L12U, "
                         "L12L, L11U); see panelcontrols.py.  Without it they "
                         "are the bare, numbered grid")
    ap.add_argument("--all-panels", action="store_true",
                    help="show every panel window, not only those the OPS on the "
                         "displays need (to save a layout, or to look)")
    ap.add_argument("--layout", metavar="FILE", default=None,
                    help="the run's window layout: a panel window that appears "
                         "later, with its OPS, is placed where this says")
    ap.add_argument("--script", metavar="FILE", help=SCRIPT_HELP)
    ap.add_argument("--no-audio", action="store_true",
                    help="ignore 'audio' lines in scripts: no file check, no sound")
    ap.add_argument("--show", action="store_true",
                    help="show the panel window during a --script run too (it is "
                         "hidden otherwise, unless the script has a 'wait user')")
    ap.add_argument("--wait-user", action="store_true",
                    help="hold the --script until someone clicks in the panel window, "
                         "as if its first line were 'wait user' (and show the window)")
    ap.add_argument("--no-wait-user", action="store_true",
                    help="nobody is there to click: every 'wait user' in the "
                         "--script, and in any script it calls, goes straight on")
    ap.add_argument("--quit-after", type=int, metavar="MS",
                    help="exit this many ms after startup (for scripted runs)")
    ap.add_argument("--restore", metavar="FILE",
                    help="seed the switches from a panel snapshot (see "
                         "'save FILE' on the control port) BEFORE anything is "
                         "published, so restoring a running simulation does "
                         "not halt it")
    args = ap.parse_args(argv)
    if args.ssp:
        try:
            n = PC.load_ssp(args.ssp)
        except (OSError, ValueError) as e:
            raise SystemExit("panelO6: --ssp: %s" % e)
        log("payload standard switch panels from %s: %d places" % (args.ssp, n))
    if args.font:
        global FONT_FAMILY
        FONT_FAMILY = args.font
    if args.no_audio:
        crewscript.disable_audio()
    if args.size <= 0:
        raise SystemExit("panelO6: --size must be a positive integer")
    if not 1 <= args.gpc_id <= N_GPC:
        raise SystemExit("panelO6: --gpc-id must be 1..%d" % N_GPC)
    # Before any socket is opened.
    if args.port_base is not None:
        D.set_port_base(args.port_base)
    # Every column publishes on its own computer's channel (see _publish);
    # this sets the module's own channel, which is the one the MM READY
    # listener subscribes to.
    D.set_gpc(args.gpc_id)

    import macdock; macdock.set_app_name("Panel")                     # its Dock name
    root = tk.Tk()
    if os.environ.get("NSTS_PANEL_TCLTRACE"):
        root.tk = _TclTimer(root.tk)          # widgets made from here on share it
    import windowLayout; windowLayout.claim(root)   # whose window this is
    panel = PanelO6(root, size=args.size, gpc_id=args.gpc_id)
    geom = args.geometry or os.environ.get("NSTS_O6_GEOMETRY")
    panel.o6_placed = bool(geom)       # placed by the user: first placement keeps it
    if geom:
        try:
            root.geometry(geom)
        except tk.TclError as e:
            raise SystemExit("panelO6: bad --geometry %r: %s" % (geom, e))
    # A --geometry that only places O6 (simulatePASS's "+X+Y") leaves its
    # size natural, and the snug free to fit it to the content; one with a
    # size is the user's, and stays.
    if geom and re.match(r"^\s*\d+x\d+", geom):
        panel.wins["O6"].natural = None
    # BETWEEN CONSTRUCTION AND THE FIRST PUBLISH, which is the only window
    # where seeding the switches is silent -- see start_bus().
    if args.restore:
        try:
            with open(args.restore) as fh:
                panel.restore(json.load(fh))
        except (OSError, ValueError) as e:
            raise SystemExit("panelO6: cannot restore %s: %s" % (args.restore, e))
        log("restored the switches from %s" % args.restore)
    panel.start_bus()
    panel._environmental_audio = os.environ.get("NSTS_ENV_AUDIO") == "1"

    entries, text = None, ""
    if args.wait_user and not args.script:
        raise SystemExit("panelO6: --wait-user holds a --script; there is none")
    if args.wait_user and args.no_wait_user:
        raise SystemExit("panelO6: --wait-user and --no-wait-user contradict each other")
    panel.unattended = args.no_wait_user
    if args.script:
        with open(args.script) as f:
            text = f.read()
        try:
            entries = crewscript.parse(text, args.script)
        except crewscript.ScriptError as e:
            raise SystemExit("panelO6: %s" % e)
        # --wait-user: the pause a demonstration needs, without putting a
        # 'wait user' into a script that also runs unattended.
        if args.wait_user:
            entries.insert(0, {"kind": "wait_user", "text": "wait user (--wait-user)",
                               "line": 0})
    # An unattended scripted run has nobody watching it, so it gets no
    # window -- unless asked for one (--show, for a demonstration), or the
    # script waits for someone to click in it.
    show = (not args.script or args.show or args.wait_user
            or (crewscript.has_wait_user(text) and not args.no_wait_user))
    # Only the always-present panels are mapped now; the rest follow the OPS
    # on the displays (_panels_follow), or all of them with --all-panels.
    panel.may_map = show
    panel.layout_path = os.path.abspath(args.layout) if args.layout else None
    if args.all_panels:
        panel.panel_mode = "all"
    for name, win in panel.wins.items():
        first = show and (args.all_panels or name in BASE_PANELS + BASE_AFT_PANELS)
        _dont_steal_focus(win.top, mapWindow=first)
        win.shown = first
    # The screen announcements and the script commands are wanted whether or
    # not a script was named: manager.py can start one at any moment.
    panel.screens = crewscript.ScreenWatch()
    threading.Thread(target=_listen_control, args=(panel,), daemon=True).start()
    if entries is not None:
        _run_script(panel, entries, args.quit_after,
                    os.path.basename(args.script) if args.script else None)
    elif args.quit_after is not None:
        root.after(args.quit_after, root.quit)
    # Keep a reference so the panel is not collected.
    root._panel = panel
    root.mainloop()


if __name__ == "__main__":
    main()
