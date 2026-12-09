# CLAUDE_LOG.md

Staging area for documentation updates.  Append timestamped entries as

    ### [YYYY-MM-DD] Target: [Target_Filename.md]

### [2026-12-07] Target: [TIMELINE-STS134.md]
- Ascent section "The ascent shortfall fixed": final figures on master 76d716c68 (adds SRB impulse gates per flight, b9871ea1e; documented ET dry weights 59,430 / 66,353 lb): STS-134 MECO +502.00 (not 501.76), ET sep residual 3,288 kg LO2 + 981 kg LH2; STS-81 bucket 70% at 31.28-60.88, max-q 733, TDEL +0.40, MECO 512.64 with its measured RSRM gates (I-20 64.31, I-60 173.75). STS-1's flight forebody axial force (CP-2283 fig. 14) was tried and rejected (max-q 722 at T+50, MECO 503.5). Remaining: MECO ~0.5-0.9 s late on both; max-q plateau peaks ~5 s early.
- (same entry, correction) The 502.00 / 512.64 above were restores carrying a restore artifact (a capture's ET propellant plus the new dry weight: +930 / +353 lb); fresh flights and re-captured snapshots give ~501.76 / ~512.52. STS-134 ~501.76 is 0.04 s from NASA's prediction (8:21.8) and 0.26 s from the flight (8:21.5; the Mission Report's flags are whole seconds). Final-state aborts: RTLS15 X +2,079 Y -5 206.5 kt / 1.6; BEN36 X +2,338 Y +6 200.8 / 1.6.

### [2026-12-07] Target: TIMELINE-STS134.md
- STS-81 now flies Cape Canaveral's own 1997-01-12 09Z balloon (NOAA IGRA, `tools/igra_to_csv.py`; Wyoming lacks 1997) for truth air and PASS wind table (msg 11, now in reuplink_ops 11,13,14,39). Run s81cape4: max-q 721 (flown 719), bucket 70% 31.28-60.88 (31.11-60.71), TDEL 0.40 (0.238), MECO ~513.0 net of restore artifact (511.81). First stage matches; ~1.2 s MECO residual is second stage (ledger #370).
- STS-81 SSME flow Isp now the MPS tag 453.18 (was the flight-derived 453.59, which is extra thrust at predicted flow, not less flow); as STS-134's 452.07. Run s81tag MECO ~512.72 net (511.81 flown): residual ~0.9 s. Thrust half +0.09% only -0.08 s, not modelled (ledger #370).
- STS-134 SSME thrust now documented Block II 490,847 lbf at 104.5% (K104 104.436; NTRS 20120001539): MECO ~502.04 net, 0.24 s from NASA's prediction 8:21.8. STS-81 SRBs at the mean of A-6's left/right rows (was 541 lb heavy). Both flights share a ~0.3-0.7 s late residual vs prediction; SRB sep Pc50+3.2 s vs flown +4.4-5.3 is open (ledger #370).
- 2026-12-08: STS-81 VDMAG (DOLILU msg 96) 25,868 so the post-MECO apogee is 160.9 nmi (tracked 160.1; was 167.5 after the engine fix); tape unchanged. Snapshot retake in ~/work/resnap (ledger #370).

### [2026-12-08] Target: discretePanel/README (portview setup section)
- portview.py --setup now asks the graphics card (new portview.py --gl-probe, off-screen GL 4.1 context, one JSON line) before fetching/unpacking/converting any 500 m month; S3TC + 10800-px textures required (bm500_unusable(), shared with portview's own runtime test). Cannot -> none installed, says why; no display/probe failure -> asks (tty) or installs none; --bm500-anyway overrides. Conversion time noted as up to ~30 min/month on a small computer (Pi).

### [2026-12-08] Target: discretePanel/README (flightwizard pilot option)
- flightwizard "pilot" values renamed pass/wizard/pilot (were auto/app/manual; old names still accepted); prompt now "who flies it: pass, wizard, or pilot" (rendezvous/undock: "wizard or pilot"); default pass for landings, wizard for proxops. Drivers' --pilot-mode keeps auto/app/manual.

### [2026-12-08] Target: discretePanel/README (flightwizard --cleanup; C&W tones)
- flightwizard --cleanup (alias --clean): ends leftovers on every port base the wizard recorded starting a run on (local/started-runs.json) plus 30000, or only --port-base N; also ends C&W tone players with no panelO6 ancestor. Wizard prints the hint after each run. cwaudio players now carry a watchdog that kills them when their owner dies. Stop the C&W tone: MASTER ALARM pushbutton, F2 (fwd) or A7 (aft).

### [2026-12-08] Target: PHASES.md
- Snapshot retake after #370 done: STS-81 OI-34 (73 snaps, OMS-2 91.7 ft/s accepted) and STS-134 (195 snaps; IPL/ST6/ST2/ST4 retaken, ST3b/ST3c/ST5 kept; dock capture 0.9 in off axis, hard mate). Both archives gate + --scrub-check PASS. Commit pending owner OK.

### [2026-12-08] Target: portview.py
- BareSite: a TAL site (ben, mrn, zza) with no imagery installed still gets its runway (PAVEMENT) on the flat plane at field height (uSiteOn=2); fly_sts134 always passes ksc,SITE and NOTEs a missing sites/SITE. setup_assets newer_here(): a local portview-optional/essential archive that holds files not installed is unpacked again (an old copy of the optional archive lacked ben/mrn and --setup said "nothing to unpack"). Pi had the 11-13 copy; stale dropbox copy removed.

### [2026-12-09] Target: PHASES.md
- Wizard (app) landing slow and bouncing at KSC RTLS (owner, Pi: 166 kt, 5.9 ft/s, hop; reproduced here, rate 3: 170 kt 4.8 ft/s). Cause: crew-pitch preflare began at 3000 ft and sank to 20 ft/s at 300 ft, a shallow glide that drag bled to 402 ft/s at 300 ft (PASS 480), alpha at its 15 limit at touchdown; plus nose-down pulses in the flare porpoised it. Fix in fly_sts134 _crew_pitch defaults: PF_START_FT 2200, PF_SINK 34, U_DOWN_FLARE 0, U_DOWN_CAPPED 0. Landing-only RTLS from sts134-ascent (--from LAND via a copy named sts134-entry): 193/200 kt 15, 198 kt 33, sinks 3.3/1.7/2.7 ft/s, small hop only; STS-81 Ben Guerir 205 kt 0.6 ft/s, STS-134 Zaragoza 216 kt 0.9 ft/s, no hop. Steeper preflares (start 1500/1000) crashed: the pitch loop cannot pull out. Run-to-run spread about 10 kt.
