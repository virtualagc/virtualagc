# CLAUDE_LOG.md

Staging area for documentation updates.  Append timestamped entries as

    ### [YYYY-MM-DD] Target: [Target_Filename.md]

### [2026-12-07] Target: [TIMELINE-STS134.md]
- Ascent shortfall (ledger #370), first fix: the DOLILU pitch table re-shaped to STS-134's FLOWN first stage ("DOLILU II / High Q", MOD FRR FDD): the old table's hump at Vrel 1,436-1,696 (76-78 deg) had the stack 8.5 deg above the card pitch at T+70, max-q 675 psf at T+56 (flown 733.1 at T+60), alpha +8-12 deg at T+76-91, second stage +25 kft at Vi 6,000. New THET, QPOLY 980/1225 (Vrel at the flown T+39.5/51.3), TREF 21.20 (TDEL -0.12 = the flown value; the Missions Summary prints TDEL with the opposite sign to PASS's CGGV_TDEL_ADJUST; deadband 0.21 s). Flight fin134 (COUNT capture, DOLILU re-uplinked, T1, rate 3): throttle 3.96/39.48/51.48 (flown 4.14/39.50/51.34), 72% bucket, AGT off, TDEL -0.118; card pitch 69.7/62.1/54.4/37.7/31.2 vs 69/62/52/39/30, H within 2 kft to T+110, second stage 226/312/355/345/340 kft at Vi 6/8/12/18/24K (card 220/311/357/344/337); max-q 716 psf at T+55; MECO 502.64 (was 504.08; flown 501.1). Replaces the "Against the card" sts134f/sts134e columns and the ascent table's max-q row. Still open: MECO +1.5 s, 3g start +2.2 s (mass-driven), max-q 17 psf low and 5 s early; drag x0.9 would close most of it (max-q 729, MECO 501.92) but has no documented basis yet. NOTE: the wizard's launch/RTLS/TAL start from the sts134-imu snapshot, captured after the old uplink, so they fly the old table until re-uplinked or re-captured.
