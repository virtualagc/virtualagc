# CLAUDE_LOG.md

Staging area for documentation updates.  Append timestamped entries as
    ### [YYYY-MM-DD] Target: [Target_Filename.md]
### [2026-12-13] Target: HANDOFF-MIR-STS81.md
- Open-issue pass after phase 2: (1) 31 G3 #DG csects measured (ledger): only 9 hold flown cells (177), mostly E/W-display constants (#DGZNENT 81, #DGZVVER 60), #DGPBGPS 13, #DGRRRCS 12; no symptom traces to them; a declaration-order mapper is the real fix. (2) DME-only TACAN flag (#384) implemented on branch claude/tacan-dme-only (470838310; landaids.c trailing DME token, ecal-tacan.json marks EWN and GON, the two Flight Maps Rev G PCN 3 ECAL range-only stations; a later PCN also marks BOS and ACK): Cherry Point with EWN range-only still lands NKT32 Y+7 ft, 192.4 kt / 1.6 ft/s; Mac/Win11/WSL make test clean on it, flights pending, Pi pending. (3) Gabreski repeats (GPS to NAV, GON range-only): FOK24 X+6062 Y+1 192.6 kt / 1.0 ft/s and X+6115 Y+1 192.8 / 1.0 -- three samples now, all on the runway.
### [2026-12-14] Target: HANDOFF-MIR-STS81.md
- Phase 2 is NOT complete until STS-117 on OI-30 is a wizard mission AND the owner has run it (owner 2026-12-14). Built so far (committed locally, 8356e2c6b / b7a96af07): tools/missions/sts117.json (manifest), tools/package_mission.py (tiers/encrypt/snapshot-tiers/check), discretePanel/wizard_sts117.py + MISSIONS entry (ipl, prelaunch, launch, rtls KSC, tal ZZA, ecal FOK/NTU/PSM/FMH/NKT/WAL from tools/sites/sts117-*-sites.json, coast, rendezvous, undock, landing EDW22; no return coast), flightwizard.py site_table scenarios and per-archive extras (oi30-addrmap.json -> FLY_OI30_ADDRMAP), oi30_addr.py reads the shipped table (equal to the build-derived translation on all 37 addresses), sts117_snapshots.sh (orbit sets from fresh OPS 2-tier boots: nothing to scrub). Tiers abridge cleanly on the OI-30 tape (same MC mapping). #374 fixed (CRT format slots kept as SPARE).
### [2026-12-14] Target: MISSION-PACKAGING.md
- (new file to write at the sync) The reusable steps are: manifest -> build tape -> package_mission.py tiers -> oi30_addr.py --export -> sts117_snapshots.sh -> snapshot-tiers + snapshot_bundle.py release -> fetch_assets.py --sites-only + pack_archives.py -> package_mission.py encrypt/check -> wizard test + clean-clone run.
### [2026-12-14] Target: HANDOFF-MIR-STS81.md
- b37 (= b35 + CRT format slots kept as SPARE, #374; only the three DEUCFLM copies differ, 10 blocks) regression 2026-12-14, v37 fresh captures, rate 3: RTLS KSC 194 kt/2.1 ft/s OK; ECAL FOK 190/1.1, NTU 190/1.4, PSM 190/1.4 OK; TAL ZZA 188/2.7 OK (r37g) but r37c (run in parallel with a texture download and with stale ports in use) landed gearless; ECAL NKT failed TWICE (r37b, r37b2: gearless, energy low from early TAEM) while b35 with a fresh capture (r35b) landed NKT 189/1.6. More NKT samples b37 x2 / b35 x2 running (r37h/i, r35c/d). Also: orphaned MEDS2/groundstation processes of my own sweeps held ports 47000/49600 and broke a control run; kill orphans before runs.
### [2026-12-14] Target: MISSION-PACKAGING.md
- Add a step 11 "After integration, REGRESS BEFORE DEBUGGING": `tools/package_mission.py MANIFEST regress` (= `gpc-causes.py checklist --tag=build:..,mission:..`) lists every fixed cause tagged for the mission/build, each with a `verify` line; verify them one by one (owner 2026-12-14: do not debug the same problems from scratch after a mission is integrated). Every cause fixed from now on is tagged (`--tags="build:OI-30 mission:STS-117 phase:abort-landing site:XXX"`) and given a `--verify` text when it is closed.
### [2026-12-14] Target: gpc-causes.py usage / CAUSES.md
- New ledger fields `tags` and `verify`; new command `checklist --tag=a,b`; `list --tag=a`.

### [2026-12-15] Target: MISSION-PACKAGING.md
- New step 0 for every mission: run `package_mission.py <manifest> docs` and read the mission's own Ascent Checklist (ECAL/TAL site tables, velocity windows, TACANs, ECAL LANDING speedbrake table) and Flight Maps PCN (site charts) from the local ibiblio mirror BEFORE any abort/site work; list them under `documents` in the manifest (`check` fails without them). Scanned pages (PCN page 3) are images: render with pdftoppm, do not trust pdftotext. Ledger #393.

### [2026-12-15] Target: discretePanel/textures/LICENSE.md
- sites/edw/ring0.jpg: Sentinel-2 (NAIP and the Flight Simulator add-on are not available for Edwards: NAIP is blank over the base, the KEDW add-on has no CGL imagery layer) with the two concrete runways painted in from the thresholds in the X-Plane Scenery Gateway KEDW pack (apt.dat, GPL v2, uploaded by atag5; only the runway coordinates and widths are used); `fetch_assets.py --repaint --sites edw`.

### [2026-12-15] Target: MISSION-PACKAGING.md
- Landing at a non-KSC site: portview loads only the sites it is told (default ksc); a driver that flies a landing elsewhere must pass --portview-site (fly_rndz134.py now does, from FLY_LANDING_SITE). Check with the owner's first run that the site's runway shows.
- Windows must not be re-laid out mid-run: nothing in a scenario may restart the simulation (fly_return's TIG capture now patches live); windowLayout.restore_layout skips windows already in place.
- `portview.py --setup --status` reports each 500 m month; the wizard says up front when the flight month's terrain is not fully converted.
