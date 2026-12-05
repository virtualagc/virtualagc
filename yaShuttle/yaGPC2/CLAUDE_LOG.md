# CLAUDE_LOG.md

Staging area for documentation updates.  Append timestamped entries as

    ### [YYYY-MM-DD] Target: [Target_Filename.md]
### [2026-12-05] Target: TIMELINE.md
- CRT 1 line 1 is MET, equal to GMT prelaunch (JSC-10559 Ascent/Aborts 3.2; TD292 3-61: PASS MET = GMT - MET start; KSC OMI S0007VL4 49-360..362 SPEC 2 ITEM 2 "MET 2*", 49-413..415 GMT AND MET ADJUST). fly_sts134 count(): SPEC 2 ITEM 17 timer, ITEM 2 (MET), ITEM 33 reset, ITEM 28-31 delta = GMT, ITEM 32 apply (2 min), RESUME; FLY_NO_MET_SELECT / FLY_NO_MET_ADJUST. Verified STS-81 COUNT->ASCENT: MET within ~1 s of GPC GMT, resets to 000/00:00:01 at SRB ignition, counts up. Commenter was right; earlier "unsupported" was wrong.
### [2026-12-05] Target: TIMELINE.md
- Snapshots already taken can be switched to MET on CRT 1 line 1 by one halfword (byte 0x4654 of gpc1.mem.bin: 1=GMT, 2=MET; found by diffing end-of-ascent restores with/without SPEC 2 ITEM 2; verified OPS 2 000/00:54:39 and OPS 3 010/04:48:19 vs GMT). tools/set_time_display.py patches a snapshot root (skip IPL/prelaunch: count() selects MET there). STS-81 set rebuilt: 73 of 77 patched, release in ~/sts081-release (old GMT set ~/sts081-release-gmt-old).
### [2026-12-05] Target: TIMELINE.md
- STS-134 working snapshot set (~/sts134-runs/snapshot-set, 194) patched to MET with set_time_display.py (192; IPL and prelaunch left GMT), released to ~/sts134-release-met; checked OPS 2: 000/00:53:41 patched vs 136/13:50:09 GMT. The repo's shipped STS134-snapshots.7z indexes 199 snapshots (different ST3b/ST3c/ST5 contents), so it is NOT this set: run the tool on its unpacked folder to fix it.
### [2026-12-05] Target: TIMELINE.md
- Shipped STS134-snapshots.7z unpacked (PASSWORD2), 197/199 snapshots set to MET (IPL, prelaunch left GMT), re-released with snapshot_bundle.py release; index fields unchanged; checked from the new archive: OPS 2 000/00:53:37, OPS 3 entry 015/17:31:40 (MET). Supersedes the ~/sts134-release-met working-set build.
### [2026-12-05] Target: TIMELINE.md
- Owner: no snapshot made in OPS 3 belongs in the archives (later OPS 2 ones are fine). Removed STS-134 pre-mnvr, tig1, deorbit, ei, entry, land (193 left) and STS-81 tig1, deorbit, ei, entry (73 left); wizard landing starts only at ops301. Check: check_snapshot_ops.py, OPS 3 reference. OPEN: 160 STS-134 ST2/ST4 snapshots still hold OPS 1 code (90.9% of OPS 1-only words; STS-81 set was scrubbed and is clean).
### [2026-12-05] Target: README.md
- flightwizard.py --scrub-check [FOLDER]: opens the encrypted snapshot archives (beside the wizard, or in FOLDER) and searches every snapshot for the blocks the OPS 2 tier volume leaves out (tools/scrub_check.py, check_snapshot_tape.py; allowance 16 windows; planted-sample control). PASS/FAIL per archive. First run: repo STS-134 FAIL (160/193 hold left-out code), ~/sts081-release-oi34 STS-81 FAIL (ST1-ascent-S81/sts081-ops2).
### [2026-12-05] Target: TIMELINE.md
- STS-134 in-place re-scrubs of mid-flight snapshots both fail the V-bar -> docking flight (unowned-words-only: HOLD never steady; 9-Nov-style: IMU C&W, contact no capture) while the unscrubbed baseline hard-mates: scrub only the end-of-ascent base and re-fly from it. The 16-November archive (git bfa5d9f23, 194 snapshots, no OPS 3 ones) PASSES --scrub-check (max 5).
### [2026-12-05] Target: TIMELINE.md
- STS-134 re-fly of the coast/rendezvous snapshots from a scrubbed base (~/work/sts081/refly). Lineage fault: the 23 Nov set's ST2/ST4 were flown from a T1 end-of-ascent capture never scrubbed (Claude's miss). tools/scrub_base.py resets the 170,226 addresses of the 9 Nov scrub (sites/sts134-scrub-addresses.json) in the BASE only: search 12619 -> 0, coast running. Resetting every unowned word instead passed the search but PASS stopped on an invalid instruction at restore.
### [2026-12-05] Target: README.md
- Safeguards: snapshot_bundle.py release searches every staged snapshot against the volumes named in the tiers file and releases nothing on a hit or a missing/wrong volume (no skip switch); the password comes from the tiers file's password_env, never typed or blank; `pack` removed. tools/push_guard.py --install makes a git pre-push hook that runs flightwizard --scrub-check on any pushed snapshot archive and stops the push on failure (installed on this machine). Tested: contaminated refused (12619 windows), clean released, unset variable refused, the 87edabe94 archive stopped.
### [2026-12-05] Target: TIMELINE.md
- Speed (i7-12700, STS-134 OPS 2 restore at --rate 10, 60 s, coast running beside): clang -O2 3.29/3.43X; gcc 3.33; clang -O3 -flto 3.80; + PGO 4.62 (P-core pinning no gain); PGO + display windows frozen 5.38/5.29; -O2 frozen 3.65/3.79. Behaviour of the PGO build not yet compared. Bus traffic, 1 GPC: IP1 ~3300 datagrams/sim s with no listener but yaGPC2; DK1-3 ~300 each; DK4 none; send thread ~6% of a core. Main thread ~16% system time, likely socket readiness polling (unmeasured separately).
