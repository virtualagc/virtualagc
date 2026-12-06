# CLAUDE_LOG.md

Staging area for documentation updates.  Append timestamped entries as

    ### [YYYY-MM-DD] Target: [Target_Filename.md]
### [2026-12-05] Target: discretePanel/PORTVIEW_PLAN.md
- Mac-integrate PASS on the monthly JPEG version (1ecaa0cea): wrapper folder and direct unpack, January's 8 tiles in 262 s (65 s a tile), pieces resident from 26 s, 60 f/s, no GL errors; wizard warning and offer; simulatePASS scripted save then quit. Converter memory there 4.2 GB a tile, 8.4 GB with two (32 GB machine; one at a time under 30 GiB). README and PORTVIEW_PLAN say "about 3 GB": should read 3 to 4.5 GB a tile, two at a time on 30 GB or more. Windows check still pending.
### [2026-12-05] Target: discretePanel/PORTVIEW_PLAN.md
- Win11-native PASS on 1ecaa0cea (tests; spawn conversion A1,B1 in 85 s; pieces resident; simulatePASS save then quit). Windows: a tree kill (simulatePASS ending, timeout) took the background converter with it; now portview starts it with --detach on Windows (a launcher that exits, so taskkill /T cannot follow), Windows check pending. portview now says when a month has no 500 m pictures (--test without --test-date uses today's month).
### [2026-12-05] Target: discretePanel/PORTVIEW_PLAN.md
- Win11-native PASS on be11a332b: the detached converter and its workers survive taskkill /T /F of portview, no console windows, log continues, all quarters made; the missing-month line prints. The monthly 500 m version is now checked on Linux, macOS and native Windows.
