# CLAUDE_LOG.md

Staging area for documentation updates.  Append timestamped entries as
    ### [YYYY-MM-DD] Target: [Target_Filename.md]

### [2026-12-16] Target: discretePanel/textures/LICENSE.md
- sites/edw/: ring0.jpg and ringF.jpg now from the photoreal FSX add-on "Edwards Air Force Base KEDW photoreal" (owner's ~/Desktop/KEDW-photoreal, 100 resampled BGL files; licence terms unknown, to be stated by the owner), decoded with Sean Isom's bgldec 0.9.9 (bgldec.exe, runs under Wine) and assembled by `portview/msfs_bgl.py --site edw --tiles DIR --keep 0` (level-17 tiles, 1.3 m/px, +-4 km and +-1.5 km). ring1 to ring3 stay Sentinel-2. Replaces the Sentinel-2 + painted-runway ring 0.
### [2026-12-16] Target: MISSION-PACKAGING.md
- Photoreal FSX add-ons (resampled BGL, not CGL): decode each file with `wine bgldec.exe FILE.bgl BMP 'Z:\out\NAME'` (about 18 s per 50 MB file), then `portview/msfs_bgl.py --site X --tiles out`. Do NOT colour-match to the Sentinel-2 ring at Edwards (`--keep 0`): its ring 0 is over-exposed there (mean 247/234/185) and the match brightens the photo by 87 levels.
