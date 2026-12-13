# CLAUDE_LOG.md

Staging area for documentation updates.  Append timestamped entries as
    ### [YYYY-MM-DD] Target: [Target_Filename.md]
### [2026-12-13] Target: HANDOFF-MIR-STS81.md
- ECAL/TAL landings with the handbook's GPS step (`fly_sts134.py --gps-to-nav-at-land`: SPEC 50 ITEM 44 then ITEM 42 at the start of LAND; Ascent Flight Procedures 4.8.3.5.4 leaves GPS to NAV to crew judgment at fields without MLS/PAPI/ball bars): FOK Y+1, NTU Y+8, PSM Y+6, ZZA30 Y+13, FMH Y+9, NKT Y+7, all ON runway, 187-197 kt, 1.5-2.0 ft/s (b35, QNH 30.03, review simulator), against Y +29..+351 without GPS. Cherry Point's first run (rg6) hung on the pad; rg7 repeated it.
- C review branch claude/tacan-cochannel-nearest (head e50ab20f6) is with the peers: link failure (vehdyn needed landaids; now a ground-provider hook), test radius (PASS's Fischer 20925741.4698 ft), landaids_init() before first vehdyn step, runway-table ground continuous (a nearest-entry flip dropped the Zaragoza rollout 28 ft). Mac/Win11/WSL confirmed make test on d0271c034; flights on e50ab20f6 pending.
