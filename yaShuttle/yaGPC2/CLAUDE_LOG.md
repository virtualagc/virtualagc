# CLAUDE_LOG.md

Staging area for documentation updates.  Append timestamped entries as

    ### [YYYY-MM-DD] Target: [Target_Filename.md]

### [2026-12-03] Target: TIMELINE-STS134.md (STS-81 TAL section) and CAUSES (gpc-causes.py)
- Why abort landings are fast: sim TAL lands at 227.7 klb (234.1 klb after ET sep at t=1775.8, minus the entry RCS use). SCOM (USA007587 Rev A, 7.4-16/17): touchdown target 195 KEAS below 222 klb, 205 KEAS above, +5/-10 kt; flown 227-229 klb landings: STS-78 208.0, STS-80 203.4, STS-121 196.9, STS-83 (235 klb) 197.2 KEAS (mission reports); STS-81 itself 194.4 KEAS at 214.9 klb, STS-134 190.6 KEAS at 204.5 klb. Sim Ben Guerir autonomous: q 128.6 psf = 195 KEAS (202 kt ground); crew-model runs 209 KEAS (217-220 kt ground). Zaragoza without the Cape wind (500 km sounding limit): 208.7-210.4 kt ground = about 205 KEAS (estimate, field elevation not measured), the SCOM heavyweight target; the old 190 kt had the Cape headwind. Certified abort landing weight 248 klb (TAL), EOM 233 klb. Not found locally: nominal touchdown alpha (sim 8.0-8.6 deg), CL at touchdown, wing area. RESOLVED (earlier worry that the sim was ~20 klb light was wrong): the tal24 lineage logs 'the orbiter 113474 kg at liftoff (dry 99147 + propellant 14327)' = STS-81's A-6 113,478 kg. The 227.7 klb at touchdown is that minus propellant PASS itself consumes: OMS L/R 1461.5 kg left each after 206 s burning each (7 t used, the TAL OMS assist/dump as PASS flies it), RCS 1.3 kg-scale remainder. Whether PASS's OMS use in a real TAL matches is not checked; touchdown alpha/CL unverified.
