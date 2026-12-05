# CLAUDE_LOG.md

Staging area for documentation updates.  Append timestamped entries as

    ### [YYYY-MM-DD] Target: [Target_Filename.md]
### [2026-12-05] Target: discretePanel Manager documentation
- Mac-integrate PASS on the speed slider (dc4e76a6b): Aqua drawing, drag, pause, script-set rates, "actual" reads (4.3X at set 10). Separate, open: on macOS portview dies in initializeGL, EARTH program uses 21 fragment samplers (limit 16), with textures full; Mac asked to bisect and fix on a branch.
### [2026-12-05] Target: discretePanel/PORTVIEW_PLAN.md
- macOS portview crash since 280881cf3 (500 m Blue Marble tiles): EARTH_FS then samples 21 textures, macOS allows 16; --textures made no difference (bisect by Mac-integrate). Fix: where the GL refuses with a sampler error, recompile with NO_BM500 (ordinary map; macOS could not show the BC7 tiles anyway: no GL_ARB_texture_compression_bptc). Linux: four --test views pixel-identical for the old code, patched, and patched with the fallback forced. 500 m on macOS would need an S3TC tile variant and slot-mapped samplers (not designed). Open: portview --snapshot saves its PNG but does not exit (Linux too, before this change; Mac says it exited before 280881cf3).
