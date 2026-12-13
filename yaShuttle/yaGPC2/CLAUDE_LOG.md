# CLAUDE_LOG.md

Staging area for documentation updates.  Append timestamped entries as
    ### [YYYY-MM-DD] Target: [Target_Filename.md]
### [2026-12-13] Target: HANDOFF-MIR-STS81.md
- ECAL/TAL landings with the handbook's GPS step (`fly_sts134.py --gps-to-nav-at-land`: SPEC 50 ITEM 44 then ITEM 42 at the start of LAND; Ascent Flight Procedures 4.8.3.5.4 leaves GPS to NAV to crew judgment at fields without MLS/PAPI/ball bars): FOK Y+1, NTU Y+8, PSM Y+6, ZZA30 Y+13, FMH Y+9, NKT Y+7, all ON runway, 187-197 kt, 1.5-2.0 ft/s (b35, QNH 30.03, review simulator), against Y +29..+351 without GPS. Cherry Point's first run (rg6) hung on the pad; rg7 repeated it.
- C review branch claude/tacan-cochannel-nearest (head e50ab20f6) is with the peers: link failure (vehdyn needed landaids; now a ground-provider hook), test radius (PASS's Fischer 20925741.4698 ft), landaids_init() before first vehdyn step, runway-table ground continuous (a nearest-entry flip dropped the Zaragoza rollout 28 ft). Mac/Win11/WSL confirmed make test on d0271c034; flights on e50ab20f6 pending.
### [2026-12-13] Target: HANDOFF-MIR-STS81.md
- COMPLETE NATIVE OI-30.17 STS-117 MISSION (b35 tape, review simulator, /tmp/claude-1000/sts117b35.sh, logs ~/work/oi30/fin117b): ascent + OMS-2 (84.2 x 122.2 nmi), rendezvous, docking, undock, 3-day coast, deorbit, entry, Edwards 22 autoland: mains 195.8 kt / 1.6 ft/s at EDW22 X +2344 ft, Y -60 ft; nose 148.2 kt; WHEELS STOP at X +8703, Y -44.
- Peer review of claude/tacan-cochannel-nearest (e50ab20f6): make test clean on Linux, Mac, WSL, Win11 (Pi: clean, ground cost 0.26 us / 5.8 us per call); KSC landing matches master (Mac). Open note: with the sloped Zaragoza ground (927 vs 899 ft) the mains chatter 10 touchdown/lift-off pairs in the first 4 s (0.4-0.8 ft/s each; master had the flat plane), harmless to the landing; Win11 awaiting master's count.
