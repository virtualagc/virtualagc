# CLAUDE_LOG.md

Staging area for documentation updates.  Append timestamped entries as
    ### [YYYY-MM-DD] Target: [Target_Filename.md]
### [2026-12-13] Target: HANDOFF-MIR-STS81.md
- Open-issue pass after phase 2: (1) 31 G3 #DG csects measured (ledger): only 9 hold flown cells (177), mostly E/W-display constants (#DGZNENT 81, #DGZVVER 60), #DGPBGPS 13, #DGRRRCS 12; no symptom traces to them; a declaration-order mapper is the real fix. (2) DME-only TACAN flag (#384) implemented on branch claude/tacan-dme-only (470838310; landaids.c trailing DME token, ecal-tacan.json marks EWN and GON, the two Flight Maps Rev G PCN 3 ECAL range-only stations; a later PCN also marks BOS and ACK): Cherry Point with EWN range-only still lands NKT32 Y+7 ft, 192.4 kt / 1.6 ft/s; Mac/Win11/WSL make test clean on it, flights pending, Pi pending. (3) Gabreski repeats (GPS to NAV, GON range-only): FOK24 X+6062 Y+1 192.6 kt / 1.0 ft/s and X+6115 Y+1 192.8 / 1.0 -- three samples now, all on the runway.
