# CLAUDE_LOG.md

Staging area for documentation updates.  Append timestamped entries as

    ### [YYYY-MM-DD] Target: [Target_Filename.md]
### [2026-12-05] Target: discretePanel Manager documentation
- Mac-integrate PASS on the speed slider (dc4e76a6b): Aqua drawing, drag, pause, script-set rates, "actual" reads (4.3X at set 10). Separate, open: on macOS portview dies in initializeGL, EARTH program uses 21 fragment samplers (limit 16), with textures full; Mac asked to bisect and fix on a branch.
### [2026-12-05] Target: discretePanel/PORTVIEW_PLAN.md
- macOS portview crash since 280881cf3 (500 m Blue Marble tiles): EARTH_FS then samples 21 textures, macOS allows 16; --textures made no difference (bisect by Mac-integrate). Fix: where the GL refuses with a sampler error, recompile with NO_BM500 (ordinary map; macOS could not show the BC7 tiles anyway: no GL_ARB_texture_compression_bptc). Linux: four --test views pixel-identical for the old code, patched, and patched with the fallback forced. 500 m on macOS would need an S3TC tile variant and slot-mapped samplers (not designed). Open: portview --snapshot saves its PNG but does not exit (Linux too, before this change; Mac says it exited before 280881cf3).
### [2026-12-05] Target: discretePanel/PORTVIEW_PLAN.md
- 500 m Blue Marble now one array texture (one sampler; the NO_BM500 fallback is gone). BC7 stays the only distributed form; a GL without BC7, or with textures under 21600 px, uses BC1 quarters (10800) made once by portview/convert_bm500.py (numpy + Pillow, no GPU), which portview starts in the background (cache/bm500/convert.log); NSTS_PORTVIEW_BM500_FORMAT=bc1 forces it. Linux: 28 quarters in 260 s (5 jobs), 2.4 GB a month; on the P1000 the new code with the BC7 tiles renders bmFine identical to the old; BC1 PSNR 44-45 dB. Test discretePanel/test_bm500_convert.py. pack_archives.py no longer packs bm500/raw (4.3 GB of NASA JPEGs) or bc1q. macOS not yet checked. Note: Apple M-series can use BC7 through Metal; it is Apple's OpenGL 4.1 that lacks it.
### [2026-12-05] Target: discretePanel/PORTVIEW_PLAN.md
- portview archives repacked (optional 5.5 -> 2.0 GB, with January's 500 m tiles, without the NASA source JPEGs) and copied to local/archives and the local ibiblio mirror Downloads/ at the owner's request; the 13 Nov mirror copies are saved in ~/work/sts081/mirror-portview-20261113.
