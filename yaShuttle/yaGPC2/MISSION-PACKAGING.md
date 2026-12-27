# Packaging a mission for flightwizard.py

The steps that turn a simulated mission into something the owner (and a user with a clone, the portview textures and the passwords) can run from the wizard.
They repeat for every mission, so they are kept here as a procedure and as data, not re-explored.  First used for STS-117 / OI-30.17; STS-81 and STS-134 were
done by hand before it and can be given manifests the same way.

Nothing flight-software goes in the repository: tapes, snapshots, the address table and the textures are shipped encrypted or from ibiblio.  The passwords come
from the environment (`PASSWORD0`..`PASSWORD3`: the OPS 0..3 volume archives, `PASSWORD2` also the snapshot archive); never read, print or log them.

## The pieces

| Piece | File | What it is |
|---|---|---|
| Manifest | `tools/missions/<short>.json` | the one list of what the mission is made of: PASS build, tier definitions (drop-MC list, archive name, password variable, capabilities), snapshot rules, mission files, sites, env |
| Driver | `tools/package_mission.py MANIFEST tiers / encrypt / snapshot-tiers / check` | the repeatable, verifying steps |
| Tier digests | `tools/missions/<short>-tiers.json` | sha256 of each tier volume (written by `tiers`; the wizard data reads it; not flight software) |
| Wizard data | `discretePanel/wizard_<short>.py` + an entry in `wizard_missions.py` | combo: tiers, snapshot names, scenario overrides, starts, site tables |
| Site tables | `tools/sites/<short>-*-sites.json` | per abort site: engine-failure times, sea-level offset, crew downmodes |
| Snapshot chain | `discretePanel/examples/flights/<short>_snapshots.sh` | flies every snapshot on the tier that holds only the software it needs |
| Address table | `oi30_addr.py --export BUILD/w/c80 OUT.json` | (OI-30) OI-34 -> OI-30 variable addresses; shipped INSIDE each volume archive, unpacked beside the tape, found through `FLY_OI30_ADDRMAP` |
| Textures | `portview/fetch_assets.py --sites-only --sites ...`, `portview/pack_archives.py` | site imagery and heights; month imagery `portview-bm500-MM.7z` |

## The steps, in order

0. **Read the mission's own documents first.**  `package_mission.py MANIFEST docs`; read the Ascent Checklist (ECAL/TAL site tables, velocity windows, TACANs, ECAL
   LANDING speedbrake table) and the Flight Maps PCN (site charts) from the local ibiblio mirror BEFORE any abort or site work, and list them under `documents` in the
   manifest (`check` fails without them).  Scanned pages (PCN page 3) are images: render with pdftoppm, do not trust pdftotext.  Ledger #393.
1. **Unified tape.**  One bootable volume holds every OPS (`tapebuild/build-oi30.sh WORK`, `OBJ_REUSE=<tree with objects/ and SDFLIB/>` skips the 40-minute compile).  The file is
   `WORK/w/OI340700-v44boot.mmv` (the `-v44` one lacks the DEU critical formats).  Regression-fly it (an RTLS, an ECAL, a TAL) before it becomes the release tape.
   Anything in `~/workspace/PFS` is another repository's: change it only through a tool here (e.g. `build-oi30.sh` replaces PFS's CFSYSIN with the tool's).
2. **Manifest.**  Copy `tools/missions/sts117.json`; fix ids, files, tiers, sites.  Tier names: the OPS 2 tier's name must END IN `no136` (`flightwizard --scrub-check` finds it
   by that suffix).  Archive names `<PASSID>-OPSx.7z` with x = 1 whole, 3 no OPS 1/6, 2 no OPS 1/3/6, 0 boot only, so `snapshot_bundle.dev_password` finds the password variable.
3. **Tiers.**  `package_mission.py MANIFEST tiers --tape WORK/w/OI340700-v44boot.mmv --out TIERS` (abridge_volume.py; every kept block byte-identical) and commit the
   digests.  OI-30's MC mapping is the OI-34 one (checked: same removed phases, same kept-block identity).
4. **Address table** (OI-30 only): `python3 examples/flights/oi30_addr.py --export WORK/w/c80 TIERS/oi30-addrmap.json`; check `translate` with it equals the
   build-derived result.
5. **Encrypt.**  `package_mission.py MANIFEST encrypt --out TIERS --extra TIERS/oi30-addrmap.json` (7z, header-encrypted, password from each tier's `password_env`).
6. **Snapshots.**  `sts117_snapshots.sh TIERS WORK` (a template for the next mission).  Rules that make a set valid: ascent/abort sets are taken on the WHOLE tier
   before the OPS 9 -> 1 transition; every orbit set starts from a FRESH boot on the OPS 2 tier, so it cannot hold OPS 1/3/6 code (an ascent capture re-taped to
   the OPS 2 tier needs `scrub_base.py` and a scrub list derived for that build instead); the deorbit-prep set stops at the OPS 301 request (`RETURN_STOP_AT_OPS301=1`).
   Snapshot directories are named `sts134r-<label>` (the wizard splits on it) except the launch-day ones (`<flight>-imu`, `-ipl`).
7. **Release.**  `package_mission.py MANIFEST snapshot-tiers --out DIR`, then `tools/snapshot_bundle.py release SNAPROOT -o OUT --tiers DIR/<short>-snapshot-tiers.json`
   (stamps each set with its tier, runs the gate that scans every snapshot for code the archive tier leaves out, 7z with `PASSWORD2`).  Then `tools/check_snapshot_tape.py`.
8. **Textures.**  Add each site (centre, ellipsoid height, `delh_ft`) to `fetch_assets.SITES` (US: `naip=True`; elsewhere `dem='world'` plus runway thresholds), run
   `fetch_assets.py --sites-only --sites a,b,c`, then `pack_archives.py`; the mission's `month` selects the Blue Marble month.  The owner uploads to ibiblio.
   **Edwards** is special: its ring 0 / fine ring are the USDA/USGS NAIP survey of 2005-06-05 (six quarter-quads n_3411701_ne, n_3411701_se, n_3411702_nw, n_3411702_sw, n_3411709_ne, n_3411710_nw; EarthExplorer "full resolution" GeoTIFFs;
   US government work), because the current NAIP service is blank there and the later imagery shows runway 23R, which did not exist in 2007.  Put the six `.ZIP` files in one directory and run `portview/naip_edw.py DIR`
   (`--restore` goes back to the previous rings; shift 1.66 m W / 0.78 m S and the colour curve are constants in the tool), then fetch the 3DEP heights (`dem_offset_ft` 7.5).  `msfs_bgl.py --tone` still tones rings 1-3.
   The earlier FSX photoreal route (`bgldec.exe` under Wine, then `msfs_bgl.py --site edw --tiles DIR --keep 0`; do NOT colour-match to the over-exposed Sentinel-2 ring) was abandoned: licence unknown, 23R present.  `pack_archives.py` has not yet been run for the NAIP rings.
   **ECAL sites** (NKT, NTU, FOK, FMH, PSM) are rebuilt from locally downloaded older NAIP (`portview/naip_local.py`, `portview/fetch_naip_ee.py`): NKT 2006, NTU 2003, FOK 2006, FMH 2003, PSM 2003 (WAL, Wallops, is still the latest NAIP); each ring's colours are matched to its coarser neighbour.  `fetch_assets.align_ecal_heights()` shifts the 3DEP heights by `delh_ft` everywhere and flattens a plane at `alt_ft` within 1.6 km (originals kept as `heightN_dem.npy`).  NKT has no `PAVEMENT` entry in `portview.py`, so its runway paint is not redrawn (the owner judged it not worth chasing); the fine ring ends ~160 m short of the NKT32 threshold.  The archives were repacked 2026-12-21 with `pack_archives.py --out DIR`: optional 2.09 GB (now holds the rebuilt ECAL imagery), essential 192 MB, bm500 unchanged; the owner uploads them.
9. **Wizard.**  `wizard_<short>.py`, the MISSIONS entry, tests in `test_wizard_missions.py`, `flightwizard.py --scrub-check`.  Scenario keys: `site_table` (per-site env), `extras`
   (files from the volume archive -> env variable), `starts`.
10. **Gate.**  `package_mission.py MANIFEST check` (files tracked, digests present, no machine paths in the runner scripts), then a clean-clone run: a scratch
    `git worktree`, an empty `FLIGHTWIZARD_LOCAL`, the archives and textures only, one scenario of each kind headless on Linux; then one scenario on each peer machine.
11. **After integration, REGRESS BEFORE DEBUGGING.**  `package_mission.py MANIFEST regress` (= `gpc-causes.py checklist --tag=build:..,mission:..`) lists every fixed
    cause tagged for the mission/build, each with a `verify` line; verify them one by one rather than debugging the same problems from scratch.  Tag every cause fixed
    (`--tags="build:OI-30 mission:STS-117 phase:abort-landing site:XXX"`) and give it a `--verify` text when it is closed.
12. **Hand-off.**  List the finished encrypted files and the commands the owner runs; the mission is complete only after he has run some of it.

## Constraints learned (so they are not found again)

* A capture runs only on the tape whose sha256 it carries; `stamp_snapshots.py` / `snapshot_bundle release` rewrite it for a tier.  A new tape needs new captures.
* `flightwizard.build()` passes only what the scenario names: put `FLY_*` / `YAGPC_*` variables a mission needs in the scenario `env` (STS-117: `FLY_TACAN`, `YAGPC_ADTA_RELEASE=oi30`).
* The drivers must not need the build tree: on OI-30 `oi30_addr.is_oi30()` is true with `FLY_OI30_ADDRMAP` alone.
* `fetch_assets.py` needs Pillow's tile tuples handled both ways (10 and 11); `--sites-only` skips the star, Earth, model and vehicle assets.
* A restore of a capture on a different tape is refused with both digests in `simulatePASS.out`.
* Landing at a non-KSC site: portview loads only the sites it is told (default ksc); a driver that flies a landing elsewhere must pass `--portview-site` (`fly_rndz134.py` does, from `FLY_LANDING_SITE`).  Check with the owner's first run that the site's runway shows.
* Windows must not be re-laid out mid-run: nothing in a scenario may restart the simulation (`fly_return`'s TIG capture patches live); `windowLayout.restore_layout` skips windows already in place.
* `portview.py --setup --status` reports each 500 m month; the wizard says up front when the flight month's terrain is not fully converted.
* **Runway numbers drift.**  Runway number = magnetic azimuth/10, so imagery from different years labels the same strip differently (Edwards 22L/04L in 2005, 23L/23R now; true heading 058/238 unchanged).  Match the imagery's era to the mission, and paint markings in portview (`PAVEMENT` entry) rather than relying on the photograph.
* **A world navaids file serves every site's stations to `landaids_mls`**, which picks the smallest |azimuth| among all of them: list only the selected runway's MLS stations as world (`"world": false` on the rest), or the approach is pulled off the centreline.  Ledger #400.
* **One Earth for truth and picture.**  PASS's ellipsoid is Fischer 1960 (a = 20,925,741.4698 ft), not WGS-84 (95 ft smaller): `vehdyn.c`, `landaids.c` and `portview.py` EARTH_A must agree (`discretePanel/test_earth_constants.py`).  A pad capture's nav base stands 62.00 m above Fischer (STS-81: 64.10 m), eye about 145.8 ft above the pad surface; rebuild a pad capture whenever the datum changes.  Ledger #396.
* **STS-117 undock/flyaround sources.**  JSC-48072-117 Rendezvous cue card (RNDZ/117/FIN) pp 2-6..2-9: SEP/FLYAROUND [8A] sets the RPOP overlay at >250 ft, tracking P+90 (-Rbar) at 450+-50 ft CG-CG; FLYAROUND [9A] holds 650+-50 ft CG-CG (600-700), UNIV PTG tracking steps at -Rbar/-Vbar/+Rbar/+Vbar, ending on +Vbar; then SEP BURNS [8B]: a radial burn +X (up) 6 s 1.5 fps, and a final burn -X (down) 4 s 1.0 fps at radial TIG +28 min.  Mission Report JSC-63978: flyaround +X pulse 170/15:12:25, ~48 min, Sep1 5.2 s +X 16:00:19, Sep2 3.9 s -X 16:28:27 (= Sep1 +28:08).  No STS-117-specific flyaround feature was found; it is the same as the ISS lap.
* **STS-117 final approach** is left at the card's -0.07 ft/s by the owner's decision (capture +6.1 min, hard mate +3.0 min against the Mission Report); the snapshot `un`/`ret` stages run to SEP2X.
* **Release order that works** (STS-117, 2026-12-24/26): `package_mission.py tiers` -> `snapshot-tiers` -> the pre stage on the new whole tape -> `snapshot_bundle.py release` -> `encrypt` (`--extra oi30-addrmap.json`) -> copy to `discretePanel/` -> scenario/tier check.  Use the tier digests of `tools/missions/sts117-tiers.json` and the `tiers/` volumes, never an older staging tree; after any release check that every wizard scenario resolves a tier (`scenarios_for` + `accepted_digests` against `TIERS`), not only `--scrub-check` (the 12-24 release stamped ST6 with a5ee4f30 and broke the launch scenario until restored).  `package_mission.py tiers` rewrites `tools/missions/sts117-tiers.json` immediately, which breaks the wizard until the matching bundle is installed: keep a copy and restore it at install time.
* **Snapshot chain for a new tape** (`sts117_snapshots.sh`): stages must run in the order `ipl pre | rz | base | un | ret` (`un` needs `rz`'s dock, `ret` needs `un`; `base` is independent; about 2.5 h in all), then `patch_deucflm.py --old OLD --new NEW ROOT` over the snapshot root (IDPs 2-4 of the orbit sets keep the old CRT format table from a pre-existing base), then `snapshot_bundle.py release`.  Re-export the address table with `oi30_addr.py --export BUILD/w/c80`.  `check_snapshot_ops` was run with an OPS 2 reference only (no OPS 1/3/6 reference captures exist).
* **TRAJ corridor** (whole tier 61b033de at the 12-25 release): the STS-134 flown OI-34 I-load is carried into the OI-30 tape by `tools/make_sts117_traj_reconfig.py` (`package_mission.py tiers` applies it), and the -RTLS/-GO labels are interpolated onto the nominal curve there; no live patch or redraw.  Abort scenarios: `fly_sts134.sweep_base` ended the wizard's sbtc/pedals (ledger #427, fixed).
* **MLS table allocation (ledger #429/#430).**  The flown OI-30 MLS indices are KSC 3 (1-2 site-written), MRN20 4, ZZA30 5, FMI33 6, EDW22 7, NOR23 8, NOR17 9, EDW04 12, EDT22 14, EDT04 15; free slots 3?, 10, 11 and 13 hold KSC copies.  A site file's `mls` slots must never reuse 4, 5 or 6 (the flown Moron, Zaragoza and slot-57 entries); `edw.json` uses 7, 12, 14, 15.  `landing_sites.py` now writes the MLS `X_DMEAZ`/`X_EL`/`Y_DMEAZ` in feet (they were kft; inert in GN&C).  Zaragoza, Moron and Ben Guerir all land on the runway (`sts117-tal-sites.json`).
* **Release b45** (2026-12-26): b44 (the b41 objects + the MLS table fix, built with `CFSYSIN_SLOT_FIX=0`) plus the CRT slot fix (ledger #374), i.e. `CFSYSIN_SLOT_FIX` on as `build-oi30.sh` defaults.  Build environment for tape rebuilds: a Python with numpy, typer 0.24.1, click 8.3.2, yaml, lark, rich and pygments; `PYTHONPATH=modules/cmem:modules/sdf:modules:modules/asciiToEbcdic`; `OBJ_REUSE=<earlier build>/OI301700`.
* **CRT countdown timer + MET adjust in the IMU phase for every mission** (ledger #426): the flight key `timer_in_imu` (`sts081-flight.json`, `fly_sts134.py` default FL), and the clock starts 130 s earlier (`COUNT_LEAD_S`) so COUNT still begins at T-19:40 and OPS 101 PRO makes its T-1065 s limit.  Only the prelaunch snapshots are retaken (the IPL-eq and ST6 sets): extract the old archive with `snapshot_bundle.py extract` (`YAGPC_TAPE_PASSWORD` from PASSWORD2), swap those directories, and `snapshot_bundle.py release` with a tiers JSON whose `volumes` point at the extracted whole/no136 tapes.
