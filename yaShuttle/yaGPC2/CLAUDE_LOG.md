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
