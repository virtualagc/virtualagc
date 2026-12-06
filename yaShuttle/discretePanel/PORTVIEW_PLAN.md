# portview.py — implementation plan

Out-the-window views from the Orbiter, driven by yaGPC2's vehicle dynamics.
Requirements are in `PortviewThoughts.md`; this is the plan that answers them.
Status: plan only, nothing implemented.

## Data in

Agreed with PASS-IDLE 2026-10-07.

- **Orbiter:** yaGPC2's truth packet `TRU1`, multicast 239.255.1.1, port
  base + 98 (`YAGPC_VEHDYN=1`).  Truth, not PASS's navigation state or GPS:
  the window shows where the vehicle *is*.  Big-endian doubles after "TRU1":
  - [0] vehicle t (s); [1] PASS GMT (s, day of year);
  - [2-5] quaternion body -> M50 (w x y z); [6-8] body rates (rad/s);
  - [9-11] M50 position (m); [12-14] M50 velocity (m/s);
  - [15] main-wheel height (ft); [16] ground speed (kt);
  - [17] Unix time (s), -1 until the timing unit sets the epoch (being added);
  - [18-26] M50 -> Earth-fixed rotation, row-major, r_ef = M r_m50 (being added).

  Read the first N doubles portview knows, as truthball.py does.  One packet per
  0.05 s of *vehicle* time (40 Hz wall at `--rate 2`); none while paused or
  restoring.  Between packets, position is extrapolated with the velocity and
  attitude with the body rates, keyed on [0], not on arrival time.
- **Earth orientation:** use [18-26] (PASS's own RNP precession/nutation plus
  rotation, as the GPS and landing aids use), *not* GMST computed here, so the
  Earth agrees with PASS's ground track and landing sites.
- **LEO targets:** planned in yaGPC2, not built yet.  The ISS is a second
  point-mass body in vehdyn, started from the historical TLE (epoch
  11138.51317551, for STS-134) and moved by the same gravity and drag.
  The feed (built 2026-10-08): "TGT1" on port base + 109 (96, first planned, is the crew scripts' progress; 85, used until 2026-10-09, is GPC 5's discretes), big-endian doubles: vehicle t,
  object id (NORAD number, 25544 for the ISS), M50 position (m), M50
  velocity (m/s), attitude quaternion body -> M50 (w x y z), already resolved
  by vehdyn.  One packet per object per 0.05 s of vehicle time.  portview maps
  each model's own axes and origin onto that body frame itself.
- **Ephemerides:** JPL DE440s (~32 MB, 1849-2150) through Skyfield, so no
  network is needed at run time, for historical or present-day flights.  J2000/ICRF
  vectors converted to M50 (mean equator and equinox of B1950) with the same
  J2000 -> B1950 matrix as `yaGPC2/src/startrk.c` (`to_m50`), so portview
  agrees with the star trackers.  Time from TRU1 [17].

## Windows and sizing

- PyQt6 with a `QOpenGLWidget` per view, as MEDS2.py does.  One process, up to
  four top-level windows (front, overhead, left, right), sharing one set of GL
  textures (`Qt.AA_ShareOpenGLContexts`), so the Earth textures are loaded once.
  Only the selected views are opened: `--views front,up,left,right`.
- Plain OS windows with title bars; no drawn window frames.
- `--size N`, with 768 = full size and the same scaling as panelO6.py, plus
  `--geometry` per view as simulatePASS.py passes to the others.  A working
  design value: at N = 768 the front view is 1536 logical px wide, 16:9, and
  spans 40 deg horizontally (+/-20 deg).
- Resizing (by `--size` or by dragging) **scales** the view by default: the
  field of view stays the same.  With `--crop`, the angle per pixel stays at the
  design value instead, so a bigger window shows more sky.
- The views (direction and field of view) live in a small table so they can
  be adjusted:
  - front: forward windows, +X;
  - up: overhead windows W7/W8, -Z;
  - left / right: the commander's and pilot's side windows (W1 / W6), looking
    outward, partly forward and somewhat downward; the angles are to be taken
    from Orbiter drawings.
  - aft: the aft station's overhead windows W11/W12;
  - cl: the ODS centerline camera's line of sight, as a plain window;
  - cctv (built 2026-10-09): the same camera **as the aft monitor showed it**,
    A3 MON 1, STS-134's docking setup (forClaude/docs/apds-cctv-aft-findings.md
    (B)): a 4:3 NTSC picture at the CTVC's zoom (`--cctv-zoom` 40.0 corridor,
    default; 10.1 full zoom, alignment; 74.4 none), its black stretch and an
    NTSC-like softness and line structure (resolution and distortion are not
    documented: choices), the monitor's green electronic crosshair with lens
    and camera data, and the CC 9-17 corridor/alignment transparency taped to
    the screen (`--cctv-overlay`).  The ISS model carries the Shuttle
    centerline target on PMA-2 (RNDZ checklist p149): backplate arcs,
    indicator bars, roll blocks and the stand-off cross 12 in. out
    (`fetch_assets.prepare_iss_cl_target`).  Tests: `--test vbar --test-sight
    cctv --test-range M [--test-offset RIGHT,UP]` puts PMA-2 on (or off) the
    camera's axis.

## Rendering (back to front)

1. **Stars** (built in P1): real catalogues, not `starfield.jpg`.  That map
   (NASA SVS 4856, "An Elsewhere Starfield") has a real Milky Way but its
   stars were deliberately moved at random, so it can't match the sky or the
   star trackers.  Instead, prepared by `portview/fetch_assets.py`:
   - the Milky Way's diffuse light, SVS 4851 "Deep Star Maps 2020"
     `milkyway_2020_8k.exr` (stars removed; J2000 plate carree; linear HDR);
   - the ~118,000 Hipparcos stars (CDS I/239) drawn as points, brightness by
     V magnitude, colour by B-V, carried to the flight's date by proper motion.
   Light adds up linearly in a floating-point buffer per view; one exposure
   (`--exposure`, `--milkyway`, keys + - [ ]) sets how the sky looks, the
   same in every view.
2. **Planets** (Saturn, Jupiter, Mars, Venus): 1-pixel points in the given
   colours, with brightness from magnitude.
3. **Sun:** a #FFFFFF disk 32 arcmin across (about 50 physical px at the design
   scale) with a little glare.
4. **Moon:** `moon.jpg` on a disk 32 arcmin across, the direction taken from
   the Orbiter (parallax is up to 1 deg from LEO).  Phase per pixel in the
   shader, by lighting a sphere from the Sun direction, which also tilts the
   terminator correctly.  Lunar eclipse: dim and redden by the Moon's distance
   from the anti-Sun point against the radii of Earth's shadow.
5. **LEO objects farther than the Earth** (LEO 2).
6. **Earth:** a real sphere at its true distance and size, oriented by
   TRU1's M50 -> Earth-fixed matrix.  A shader blends Blue
   Marble NG (the flight's month) by day with Black Marble by night across a
   soft terminator, and adds the atmosphere's blue rim and the Sun's glint on
   the oceans.  Moon shadow: the fraction of the Sun's disk the Moon hides at
   each surface point, cheap in the same shader.  Textures 8192 x 4096 first;
   16K (macOS's limit) or tiles later.
7. **LEO objects in front of the Earth** (LEO 1).

**Which LEO layer:** the stated rule (behind the Earth if farther than the
Orbiter's geocentric distance) gets one case wrong: an object nearer than that
whose line of sight meets the Earth before reaching it.  From 400 km the
horizon is only ~2300 km away, so an object 3000 km away below the horizon
would be drawn in front of the Earth.  The exact test costs the same: intersect
the line of sight with the Earth sphere; the object is in LEO 2 if the Earth
is hit nearer than the object, else LEO 1.  Partial occlusion at the limb is
sub-pixel at such ranges.

**LEO object rendering:** glTF models with simple lighting: ISS (NASA's
model, final configuration to start with), HST, Mir; the HS-376/381
satellites (Palapa B2, Westar 6, Leasat 3) and Intelsat VI are generated
procedurally as textured drums.  Earth's and the Moon's shadow on each object:
one Sun-visibility test per object per frame.

## Assets

`portview/fetch_assets.py` is the maintainer's record of how each large input was made (the Milky Way map, 200 MB as
float16; the Hipparcos catalogue, ~4 MB prepared; Blue Marble NG, 12 months; Black Marble; DE440s; the sites' imagery).
Users never run it: the results are shipped as archives, `portview-essential.7z` (the star catalogue, ephemeris, land/
water mask, night lights and every model: small), `portview-optional.7z` (the Milky Way, the twelve Blue Marble months
and the sites) and, for the 500 m Earth, one `portview-bm500-MM.7z` for each month (see below), made by
`portview/pack_archives.py` and kept on www.ibiblio.org/apollo (see `textures/LICENSE.md`).
portview needs only the essential files: with nothing else it draws the stars and a flat land-and-water Earth (from the
mask; `FLAT_LAND`, `FLAT_WATER`), and `--check` reports `ready, basic (without ...)`.  Each optional item is used when
present.  An unpacker's wrapper folder (`portview-essential/`, `portview-optional/`, `portview-bm500-MM/`) is adopted into place.  `moon.jpg` is
gone: the Moon is a plain grey disk (a `textures/moon.jpg`, if one is present, is still used); `starfield.jpg` is not used.
KSC's imagery (`sites/ksc/`, 119 MB) and `models/` (the ISS, the gantry) are in the essential archive: 215 MB unpacked
against about 1.3 GB for the optional one (982 MB packed); `--check` tests `sites/zza` for "the other sites' imagery".  No
Git LFS.

### The 500 m Blue Marble (2026-11-28; remade 2026-12-05)

Blue Marble NG's full grid is 86400 x 43200 (about 464 m a pixel) against the ordinary map's 16384 x 8192 (about 2.4 km).
NASA publishes it as eight 21600 x 21600 tiles a month, each 90 degrees square, so a month is the whole Earth and there
are only twelve: no set per mission or ground track is needed, only the flight's month.

- **Distributed** as NASA's JPEGs, one archive a month, `portview-bm500-MM.7z` (347 to 376 MB, stored; about 4.3 GB for all
  twelve), unpacked into `discretePanel/` (`cache/bm500/raw/`).  `portview/prepare_bm500.py` (maintainer only) fetches them
  from NASA; users never do.
- **Converted once on the user's machine** by `portview/convert_bm500.py` (numpy and Pillow, no GPU): each tile becomes four
  quarters of 10800 x 10800 in BC1 with their mipmaps (`cache/bm500/bc1q/`, about 2.4 GB a month; 3 GB of memory on Linux and 4.2 GB on macOS
  while a tile is worked; two tiles at a time only on machines with 30 GiB or more, otherwise one).  portview starts it in the background for the flight's month, nearest tiles first
  (`cache/bm500/convert.log`).  BC1 and quarters because every desktop GL takes them: macOS's OpenGL has no BC7, and Macs
  and many Intel GPUs take no texture over 16384.  (Apple's M-series can use BC7 through Metal; it is Apple's OpenGL 4.1
  that lacks it.)
- **Drawn** from one array texture, so one sampler: the first version's eight (280881cf3) took the Earth shader from 13 to
  21, over macOS's 16, and portview died in `initializeGL` there.  The quarters within about 2200 km of the sub-point are
  streamed in, as many as video memory allows (`NSTS_PORTVIEW_BM500_TILES`); `NSTS_PORTVIEW_BM500=off` turns the layer off.
- **Month**: the flight's.  `flightwizard.py` warns when the mission's month (May for STS-134, January for STS-81) is not
  installed and offers the nearest installed one (default no; `NSTS_PORTVIEW_BM500_MONTH`).  The months differ mostly by
  snow: between 30 and 57 degrees north, half the land looks noticeably different in May from January (the 16384 maps);
  hardly any of the ocean changes.  So a substituted month can show against the ordinary map around it.
- **KSC's ring 3** (101 to 60 W, 11 to 47 N; 4000 km in 8192 pixels, about 488 m) is drawn over the layer, so with KSC's
  imagery loaded the eastern United States and the Gulf show the ring, at about the same resolution.
- **Measured**: the one-array drawing with the earlier BC7 tiles gave the same values as the eight-sampler code (Quadro
  P1000); BC1 against those BC7 tiles, 43 to 54 dB PSNR.  macOS (M1 Max) ran the BC1 quarters at 60 frames/s with or
  without them, no seams at tile or quarter edges; that was the version converting from BC7.  The JPEG version is checked
  on Linux (Quadro P1000 through EGL, and a software renderer), macOS (M1 Max: all eight January tiles in 262 s, pieces
  resident from 26 s, 60 frames/s, no GL errors) and native Windows 11 (two tiles in 85 s).  On Windows a tree kill (the
  simulation ending, a timeout) took the background converter with it, so portview starts it there with `--detach` (a
  launcher that exits, so `taskkill /T` cannot follow); the Windows check of that passed: converter and workers survived
  `taskkill /T /F` of portview, no console windows, all quarters made.  portview says when the flight's month has no 500 m
  pictures (`portview-bm500-MM.7z`) and draws the ordinary map.
- **Open**: `--snapshot` saves its PNG but does not exit (Linux and macOS).

Test: `discretePanel/test_bm500_convert.py`.

### Star options and memory (2026-11-13)

`--star-core F` (default 1.0) and `--star-gain G` (default 1.0; the environment's `NSTS_STAR_CORE` and `NSTS_STAR_GAIN` give the
defaults) set the faintest stars' core radius in pixels (`uCore` = F x devicePixelRatio; a star's total light is kept by
4/(F+1)^2) and a brightness multiplier.  The defaults are made for 4K; `--star-core 0.1 --star-gain 0.7` suits a 1920x1080
screen (sharp, a few more stars than the default; gain 0.5 matches the default's star count, 2003 against 1942 local maxima
on the `--test lvlh` sky at `--size 192`).  The defaults are deliberately unchanged; the wizard and `simulatePASS.py`
(`--portview-star-core`, `--portview-star-gain`) pass the options on.

Graphics memory, measured on a 2 GB NVIDIA with `nvidia-smi` and four views: 4K at 200% scaling and `--size 384`, reduced
textures, 1517 MiB (the desktop alone 766); 1080p at 100% and `--size 384`, 1121 (383); 1080p and `--size 192`, 878 (356);
full textures at 1080p and `--size 192`, 1826.  portview's own cost depends on `--size`, not on the desktop scaling; a view's
buffers are shared, so extra views add about 70 MiB at 384 and about 20 at 192.

## Dependencies

PyQt6 and numpy (already required), PyOpenGL, OpenEXR (only for
`fetch_assets.py`), Pillow (later, for images), Skyfield (with jplephem),
and, only to prepare the ISS model, DracoPy and pygltflib; plus the 32 MB DE440s file.  portview
is optional: nothing else (simulatePASS, manager, panels, MEDS2) imports or
requires these, and portview exits with a clear message naming whatever is
missing.  Whether the other platforms install them is Ron's call.

## Later: ascent and entry (designed for now, not built now)

Ron intends to extend portview to launch/ascent and entry/landing: real
terrain, the sky seen from inside the atmosphere, and the landing sites (SLF
and others), with smooth hand-overs to and from the orbital views.  The orbital
case is common to all three, so it is built first; these choices in it keep
the rest an extension rather than a rewrite.

- **One scene, layers weighted by state, not modes.**  Each frame builds one
  frame state (time, camera pose in both M50 and Earth-fixed, Sun direction,
  altitude), and the renderer is a list of layers (sky, bodies, Earth,
  atmosphere, terrain, LEO objects).  Each layer can fade by altitude or
  other state.  Transitions are then blends over altitude bands, never a
  switch; ascent -> orbit -> entry comes from the trajectory alone.
- **Precision.**  All positions in float64 on the CPU; the GPU sees only
  positions relative to the camera (camera-relative rendering), with depth
  split into ranges (or a logarithmic depth buffer).  The same scene must hold
  a runway centimetres away and the Moon 384,000 km away.
- **The Earth is an ellipsoid in the Earth-fixed frame**, oriented by TRU1's
  M50 -> Earth-fixed matrix: PASS's own figure, a = 6378137.0 m exactly,
  f = 1/298.3 (not WGS-84's 1/298.257223563, which the physics uses only for
  drag altitude and gravity; the two differ by tens of metres, visible on
  final approach).  This is the ellipsoid of PASS's navigation, the landing-site
  I-loads and the landing aids (yaGPC2 vehdyn.c, landaids.c), so terrain and
  runways sit where PASS says they are.  TRU1 position is geocentric M50, so
  M * r is geocentric Earth-fixed; geodetic coordinates by Bowring's method
  with PASS's a and f.  (A sphere would be 21 km off at the poles.)
- **The globe is drawn as tiles** (a quadtree over the ellipsoid) even while
  each tile only samples one global texture.  Terrain is later per-tile
  heights (SRTM), and high-resolution imagery for the few regions that need it
  (KSC and the ascent corridor, the SLF, Edwards, White Sands, TAL sites) is
  more levels in the same tree.  The rest of the world stays at the global
  resolution, which is adequate above ~10 km.
- **The atmosphere is a physical scattering model** (precomputed Rayleigh/Mie
  scattering tables, Bruneton style) rather than a painted blue rim.  The same
  tables give the limb seen from orbit, the sky colour seen from inside the
  atmosphere at any altitude, and haze over distant terrain, so the views
  from orbit and from the runway agree.  Star visibility then follows from the
  sky brightness.
- **Data later:** runways and landing aids from the navaids text files
  yaGPC2's `tools/landing_sites.py` writes from `tools/sites/<site>.json`
  (e.g. `tools/sites/ksc-navaids.txt`, the file the emulator reads through
  `YAGPC_NAVAIDS`), read-only.  They hold the values exactly as PASS decodes
  them: `runway SLOT ID LAT LON ALT_FT AZ` (geodetic radians on PASS's
  ellipsoid, the landing threshold, AZ the true landing direction) and `mls`
  lines.  Only KSC exists today.  Scale check for a landing view: autolands
  touch down ~800-1400 ft past the KSC15 threshold of the 15,000 x 300 ft
  runway and stop ~8,300-9,200 ft down it.  Also later: SRTM elevations and Landsat/NAIP-class imagery for the
  selected regions, prepared offline by `fetch_assets.py` into tile sets;
  simple runway/facility models.  Out of scope until decided: clouds and
  weather, entry plasma glow, views of the ET/SRBs.

The alternative would be an existing globe engine (CesiumJS in a Qt web view),
which already does terrain, ground-to-orbit atmosphere and tile streaming.
Against it: it keeps its own Earth orientation and star sky (not PASS's), each
of the four windows would be a separate engine with its own memory, and
offline terrain means building and hosting tile sets anyway.  The plan keeps
the hand-built renderer.

## Landing-site imagery (built 2026-10-07)

Ron asked for real ground imagery near the ground.  The resolution needed
falls with the distance to the ground seen (about 1.4 mrad x distance per
texel at the views' scale), and close ground only occurs near the runway,
so each site has four nested rings, 8192 x 8192 each in geodetic lat/lon,
centred on the runway's midpoint from the navaids file:

| Ring | Size | Resolution | Source |
|---|---|---|---|
| 0 | +-4 km | ~1 m | USDA NAIP via the USGS National Map (public domain; US only) |
| 1 | +-40 km | ~10 m | Sentinel-2 cloudless 2016, EOX (CC BY 4.0) |
| 2 | +-400 km | ~100 m | the same |
| 3 | +-2000 km | ~500 m | the same |

~70 MB of JPEG per site in the cache; ~400 MB of GPU memory (ring 0
uncompressed, the others DXT1).  Each ring's colours are matched to the
next coarser one's.  Rings 0 and 1 are placed in the shader from the eye's
east-north-up offset from the site (double precision on the CPU), and the
ground intersection uses a cancellation-free root, so the runway is steady
at cockpit height.  Checked: the view down KSC 15's centreline from 600 m
past the threshold is centred and symmetric, so the imagery and PASS's
navaids agree to a few metres.  KSC only so far; Edwards and White Sands
are entries in fetch_assets.py's SITES table, centred on approximate
airfield reference points until yaGPC2 has navaids files for them.  The
runway also has a finer ring (ringF, NAIP's native ~0.37 m) for rollout.

Terrain (2026-10-08): USGS 3DEP's bare-earth heights (sea level, as PASS's
site heights are; public domain, US only) on rings 0-2's footprints, 2048
square each, and ~2 m under the pads, ~150 MB in the cache.  While the eye
is within 60 km of the ground near the site, the Earth shader marches the
ray through them (steps no longer than the gap could close at a 1:2.5
slope, or 2% of the range; then bisection), tilts the ground's normal by the
slope for the shading, and beyond ring 2 the ground is sea level.  This
gives the pads' mounds (39A's top at 14.2 m, under the gantry's 48 ft) and
the mountains on Edwards' and White Sands' horizons.  No terrain shadows;
the imagery has its own.  `--terrain off` for the flat ground.  60 frames/s
in four full-size views on the Mac, at 2 km and at 10 m.

### Sites taken in turn, and imagery from flight-simulator add-ons (2026-11-07/08)
`--site ksc,zza`: the sites are taken in turn as the eye moves; the old site's textures are deleted beyond its outer ring (its
reach), the next one's are uploaded a band of rows a frame, with mips made in linear light on a thread.  Linux TAL run looked
right; Mac M1 Max: swap 6 s, worst step 20 ms; Win11 (Intel UHD 770, ksc,edw): swap 43 s, worst step 41 ms; WSL (llvmpipe,
ksc,edw): swap 29 s, worst step 138 ms; no errors on any.  `fly_sts134 --abort TAL` defaults to ksc,zza (zza,ksc from
ENTRY/LAND).
`portview/msfs_cgl.py` builds a site's ring0 (+-4 km, 8192 px) and ringF (+-1.5 km, 4096 or 8192 px) from a Microsoft Flight
Simulator add-on's .cgl: it carves the 256-px PNG tiles, rebuilds the mosaic by edge matching, SIFT-registers it to the site's
Sentinel-2 ring and snaps it to the Web Mercator grid; it keeps `*_s2.jpg` and `ring.json.s2` (`--restore` undoes it) and
needs OpenCV.  Used for zza (LOD17/16/15, 0.89/1.8/3.6 m/px), esn (LOD18/17/16, 0.46/0.91/1.8), kbo (LOD19/18/17,
0.19/0.38/0.75) and ilm (LOD20/19/18, 0.12/0.25/0.49).  Of 18 downloaded packages only these four have a CGL (the others are
object packs; KTTS's has objects and decals only); no package states licence terms.  New sites are defined with
`msfs_cgl.py --new-site`.  Peak memory 17 GB (ilm).  Verified on Linux only.

## Ascent (started 2026-10-07; Ron: higher priority than the rest)

Like the landing in reverse, plus the pad's structures, and the roll to
heads-down after the tower (the overhead windows then look at the ground),
which portview follows from TRU1's attitude with no special handling.

- Done: KSC's site rings already cover the ascent's ground track to ~2000 km;
  fine patches (+-1.2 km NAIP, ~0.3 m) at pads 39A and 39B; the Shuttle-era
  LC-39 structures (NASA 3D Resources "Gantry": FSS with lightning mast, RSS,
  pad deck; 5.89 m a model unit, from the FSS's 40 ft footprint) drawn as a
  ground-fixed model at the pad (`--pad lc39a|lc39b|none`).
- Done: the gantry placed from vehdyn's pad (its nav base, PAD_LAT_RAD and
  PAD_LON_RAD, plus 9.12 m to the ET's axis), on its mound (terrain, above);
  ascents flown from T-16.5 min and T-8 s and the views checked on the pad,
  through the roll and downrange; the imagery is NAIP's 2010 (Shuttle-era
  pads).  The FSS is an open lattice in the model; the RSS is solid, as its
  clad walls were.
- Done: the TAL abort sites (zza Zaragoza, mrn Moron, ben Ben Guerir; the
  runway thresholds and heights from PASS's flown #PCGN13R).  No NAIP or
  3DEP abroad: Sentinel-2's 10 m (EOX s2cloudless) for the rings, AWS's
  terrain tiles (SRTM/EU-DEM, ~30 m) for the heights, the runway painted into
  ring 0 from its thresholds (a 45 m strip is 4 px at 10 m).  `--sites
  zza,mrn,ben`; `--site zza` in portview.  Per-site `ring_px` keeps the rings
  to their source's resolution: ~165 MB a site, of which the three float32
  height maps are 50 MB (they compress well in the tarball).  Other abort
  sites (the ECAL list, Istres, Lajes, Keflavik, Shannon, ...) are table
  entries away.
- Done: the gantry's colours.  NASA's file has three plain grey materials
  (Maya's, which do not follow the objects), so it drew flat white.
  `fetch_assets.recolor_gantry` classes each triangle by its area, normal,
  height and original material -- cladding (cream-white and beige), roofs,
  steel, rails, the MLP slab (top, sides, underside), concrete -- varies the
  tone with a hash of its 6 m cell and sooted it about the stack: 126 colour
  parts, albedos from Ron's photographs (~/Desktop/PhotosOfSatellites/
  gantry, never in git).  Rebuild with `--vehicles gantry --rebuild`'s
  equivalent: delete cache/models/gantry/model.json and run fetch_assets.
  Still plain: no panel lines, weathering streaks or the red vent hoses, which
  want a texture with UVs the model does not have, or a better model (the
  sketchfab/cgtrader pad models Ron found cost money).

## Night lighting (2026-10-28)

Applied from the staging log (Full Documentation Sync, 2026-11-02).

- Terrain glow through the dark Earth: NIGHT_AMB 0.1 near the ground and 0.3 from orbit, fading 80 -> 15 km.
- The Shuttle Landing Facility's lights: edge lamps aimed across the runway, centreline and approach lamps up, thresholds green, end red, five amber approach rows of lamp pairs, threshold/end 8 lamps per FAA ARP.  They are drawn as star-program points.
- Eight xenon floodlights as ground lighting (not drawn from behind except a 0.001 spill).
- Defaults the owner settled: flood_gain 0.003, flood_exp 10, flood_aim_m 1000, hirl_spacing_m 30, lamp_gain 0.01.
- Guessed, not documented: lamp candelas, beam widths, floodlight placement, HIRL spacing.
- `night_preview.py` flies the Shuttle's landing profile on a loop with live knobs (NSTS_LIGHTS_FILE); `--pitch-deg` gives orbit views.

### Pad lighting for the STS-81 night launch (2026-11-25)

- portview PAD 39B + NIGHT LAUNCH LIGHTING: `--pad lc39b` already placed the gantry at 39B (approximate position, same gantry model, vehdyn has no 39B); new: `--portview-pad` in simulatePASS/manager/fly_sts134 (and NSTS_PAD env as portview's default) so STS-81 shows 39B; eight xenon searchlights round the pad (ring 120 m, 12 m high, aimed at the Orbiter 40 m up; JUDGEMENT, no document gives them; NSTS_PAD_CD 5e7 cd, NSTS_PAD_EXP 20, NSTS_PAD_RING_M, NSTS_PAD_MODEL_GAIN 0.12) light both the ground (Earth shader, like the SLF floods) and the gantry model (model shader, per-object lamp frame), faded out as the Sun rises (gate -0.1..0.02 sin elevation).  Checked with --test hover at 28.6253,-80.6227 on 1997-01-12 09:25 UTC (night: lit gantry and ground, stars; Moon is a thin crescent already set) and 17:00 UTC (day unchanged).  Not done: flame glow of the SRBs/SSMEs on pad and stack, the lit stack itself, the pad's own lamps on the FSS.

- portview PAD LIGHTS recalibrated from the owner's photos (~/Desktop/pad-night-photos: STS-81-39B long exposure, STS-133-39A lamp housings, STS-114/121/122/28) and the ChatGPT note (KSC release 76-97, 13 May 1997 -- NOT yet read in the original): 40 xenon lamps in 5 clusters of 8 per pad, 20 kW, 6,000 K, 200 fc = 2,153 lux on the stack before ignition, ~1,000 fc (10,764 lux) for 5-6 s after SRB ignition (not modelled).  Now FIVE cluster lamps (azimuth 72 deg apart, 125-260 m out, 4 m up -- a JUDGEMENT, no source gives positions), per-lamp candela set so the stack at 40 m gets NSTS_PAD_LUX (2153); NSTS_PAD_GAIN (structure) 1, NSTS_PAD_GROUND_GAIN 4 (judgement).  Not modelled: the structures' warm sodium/incandescent lamps (every few m along the access arm and platforms), MLP underside floods, red perimeter lights, exhaust light.

- portview PAD LIGHT CLUSTERS now one in each of FIVE of the pad's EIGHT octagonal perimeter sectors (owner: the perimeter is roughly an octagon of radius ~3,000 ft = 914 m, clusters in only 5 of the 8 sectors, which five and how far out unknown, inside 914 m).  Defaults are guesses: sectors 0,1,3,5,6 (centre azimuth 45 k deg E of N), 500 m out; NSTS_PAD_SECTORS and NSTS_PAD_CLUSTER_M change them.  Candela still set for 2,153 lux on the stack.

- portview PAD STRUCTURE LIGHTS (owner: options 1 and 3): the gantry model has none (126 material groups, all cladding/rail/steel/concrete/MLP), so (1) 246 warm lamps are PLACED BY RULE from the model: the largest down-facing triangle in each 7 m cell above 2.5 m gets one, 0.4 m below it (platform undersides, access-arm belly, MLP deck), drawn as depth-tested glow points (new GLOW_VS/FS program, additive) and lighting nearby surfaces in the model shader (sodium-ish 1,500 cd, 30 m reach, down-biased); (3) eight white floods from the MLP's own vertices: four at the deck corners (3 m up) aimed at the stack, four under the deck, 6e5 cd, beam cos^6.  All JUDGEMENTS (STS-114/121/122/28 photos show rows of warm lamps and bright white deck-rail fixtures); knobs NSTS_STRUCT_LAMP_CD, NSTS_STRUCT_LAMP_CELL_M, NSTS_STRUCT_GLOW, NSTS_STRUCT_FLOOD_CD.  Faded out with the Sun (same gate as the searchlights).  Not yet: tower-face floods, aviation obstruction lights, red perimeter lamps, exhaust light, lamp positions checked against a surveyed layout.

- KSC Release No. 76-97 (13 May 1997, Bruce Buckingham; "Photographic exposure guidelines for night Space Shuttle launches"; in https://www3.nasa.gov/centers/kennedy/pdf/744610main_1997.pdf, the 1997 release compilation) READ IN THE ORIGINAL: 40 daylight-balanced xenon searchlights, 200 fc, 6000 K until main-engine ignition; from SRB ignition to tower clearance xenon + reflected flame rising rapidly to ~1000 fc over 5-6 s; after clearing the tower only the engine flame, ~4,500 fc (only part of the engines visible); Table I-III give the exposures.  So the pad-light basis (40 lamps, 200 fc = 2,153 lux, 6000 K) is sourced; the flame phase (1000 fc ~ 10,764 lux for 5-6 s, then 4,500 fc ~ 48,440 lux engine flame) is the sourced target for an exhaust-light model, not yet built.  Clusters: 5 clusters of 8 per pad is the KSC facilities page (2008 archive).

## Phases

- **P0 — coordinate with PASS-IDLE:** done 2026-10-07 (see "Data in").
  TRU1 [17-26] arrive with PASS-IDLE's next yaGPC2 commit; TGT1 comes with
  the rendezvous work.
- **P1 — skeleton:** windows, `--size`/`--geometry`/`--crop`/`--views`, the
  `TRU1` receiver with extrapolation, a camera per view, stars.  `--test` flies
  a synthetic orbit without yaGPC2.  Check: put a navigation star in a view at
  the attitude the star tracker reports for it.
- **P2 — Sun, Moon, planets** (done).  Checked: the Moon's phase and the
  tilt of its lit limb (2026-10-07, 10% lit), the total lunar eclipse of
  2011-06-15 (partial and total phases), the Venus-Jupiter conjunction of
  2023-03-02 (0.46 deg apart).  True angular sizes are used for the Sun and
  Moon (free, and they make eclipses come out right).
- **P3 — Earth** (done): ray-cast per pixel against PASS's ellipsoid rather
  than a tiled mesh, which is exact from orbit and needs no geometry; tiles
  remain the way to add terrain and high-resolution imagery for ascent and
  entry (a level-of-detail texture lookup keyed by latitude/longitude, and
  heights).  Blue Marble NG by month (16384x8192, compressed by the driver:
  ~90 MB of GPU memory), Black Marble lights, GEBCO water mask for glint,
  single-scattering atmosphere, the Moon's shadow.
  Checked: the Americas at noon from 20,000 km; the Galapagos at nadir; the
  2017-08-21 eclipse (total at Hopkinsville at 18:26:40, 83-85% at Chicago
  and Atlanta).  Apple's OpenGL falls back to software for dual-source
  blending, so the Earth goes to its own buffers (colour, transmittance).
- **P4 — LEO objects** (ISS done 2026-10-07): TGT1 reader on base + 109 per
  PASS-IDLE's proposal (axes and origin confirmed with PASS-IDLE); the ISS
  from NASA JSC IGOAL's model (NASA 3D Resources "ISS (D) (IGOAL)", 96 MB
  glb, Draco-compressed; fetch_assets.py decodes it once, needing DracoPy and
  pygltflib) as at STS-134: later parts (BEAM, Bishop, Nauka, Prichal, IDAs,
  iROSAs, later payloads) and STS-134's own AMS-02 and ELC-3 left out; 1.94
  million triangles, 35 MB prepared.  The model's root is a mirroring
  negative scale in inches; corrected to metres in the ISS analysis frame
  (checked: Kibo port, Columbus starboard, Cupola nadir, PMA-2 forward).
  What IGOAL lacks for May 2011 comes from JSC's 2011 LightWave models
  (NASA 3D Resources "ISS (C) (High Res)", read by fetch_assets.py's LWO2
  reader): Pirs at Zvezda's nadir (IGOAL's Nauka port), Progress M-10M
  below it, Soyuz TMA-20 at Rassvet and TMA-21 at Poisk, ATV-2 at Zvezda's
  aft port, placed from IGOAL's own ports; their textured blankets and
  solar cells as plain colours.  The Soyuz' and Progress' wings are set
  fore-aft (not checked against photographs).
  Eye points per view (forward and aft stations, approximate Orbiter
  structural coordinates).  Far away: a point by magnitude.  `--test vbar
  --test-range M` flies the final V-bar approach with a synthetic ISS.
  Other vehicles are modules in portview/vehicles/ (2026-10-08), one each:
  KEY.py's build(kit) returns its parts and meta (name, frame, NORAD id,
  brightness mag_1000km), built with kit.py's shapes or from a NASA 3D
  Resources glTF (kit.nasa_glb); `fetch_assets.py --vehicles LIST
  [--rebuild]` prepares them, and portview draws every prepared model whose
  model.json names a NORAD id.  Each body frame is in its meta; the origin
  is the centre of mass, as a vehicle's state is.  preview.py renders one
  from six points round a fly-around; gallery.py makes a page of them all,
  showcase.py plays a fly-around of each.  A model may be a variant_of a
  NORAD id instead (a vehicle met in different eras), drawn in place of
  the usual one with --vehicle KEY (hst1990: Hubble as STS-31 deployed it).
  Built 2026-10-08 (sub-agents, from press kits, NASA documents and the
  flight photographs; sources in each module): Hubble after SM4, Mir as at
  STS-91, Solar Max (STS-41C), Westar 6 and Palapa B2 (STS-51A), Leasat 3
  (STS-51I), and the 28 others of vehicles/SURVEY.md -- every catalogued
  LEO object the Shuttle met: LDEF, Intelsat 603, EURECA, SFU, Compton GRO,
  UARS, the SPAS, Spartan and Wake Shield free-flyers, and the rest.
  A vehicle's fragments write their own depth (perspective-correct), so a
  long surface no longer lets one just behind it show through.
  `--test vbar|flyaround --test-target KEY` flies up
  to one.  Live (2026-10-08): vehdyn flies whatever YAGPC_VEHDYN_TARGETS
  lists, as point masses under its own gravity and each one's drag, from a
  J2000 state at a Unix epoch (tools/tle_target.py makes one from a TLE) or
  placed off the Orbiter ("near ID X Y Z", LVLH metres), held in LVLH or
  inertially, and saved with snapshots; TGT1 on base + 109.  The ISS's
  STS-134 TLE (Space-Track, epoch 11138.51317551) is on the Linux machine.
- **P5 — integration:** simulatePASS.py / manager.py launch it, and window
  layouts include it (coordinated with PASS-IDLE; Ron's hand-placed
  `*.layout` files are never overwritten).
- **P6 — polish:** Moonlit Earth at night (done 2026-10-08: the ground lit by
  the Moon by phase, and its glint on the sea, on the city lights' scale).
  The output is dithered (2026-10-07), so a smooth sky shows no 8-bit
  rings.  No simulated glare or eye
  adaptation (Ron, 2026-10-07): the viewer's own eyes dim the stars next to
  a bright object on the screen, and a view dimming its own stars looks
  wrong beside one that doesn't.
