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
9. **Wizard.**  `wizard_<short>.py`, the MISSIONS entry, tests in `test_wizard_missions.py`, `flightwizard.py --scrub-check`.  Scenario keys: `site_table` (per-site env), `extras`
   (files from the volume archive -> env variable), `starts`.
10. **Gate.**  `package_mission.py MANIFEST check` (files tracked, digests present, no machine paths in the runner scripts), then a clean-clone run: a scratch
    `git worktree`, an empty `FLIGHTWIZARD_LOCAL`, the archives and textures only, one scenario of each kind headless on Linux; then one scenario on each peer machine.
11. **Hand-off.**  List the finished encrypted files and the commands the owner runs; the mission is complete only after he has run some of it.

## Constraints learned (so they are not found again)

* A capture runs only on the tape whose sha256 it carries; `stamp_snapshots.py` / `snapshot_bundle release` rewrite it for a tier.  A new tape needs new captures.
* `flightwizard.build()` passes only what the scenario names: put `FLY_*` / `YAGPC_*` variables a mission needs in the scenario `env` (STS-117: `FLY_TACAN`, `YAGPC_ADTA_RELEASE=oi30`).
* The drivers must not need the build tree: on OI-30 `oi30_addr.is_oi30()` is true with `FLY_OI30_ADDRMAP` alone.
* `fetch_assets.py` needs Pillow's tile tuples handled both ways (10 and 11); `--sites-only` skips the star, Earth, model and vehicle assets.
* A restore of a capture on a different tape is refused with both digests in `simulatePASS.out`.
