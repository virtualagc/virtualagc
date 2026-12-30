#!/usr/bin/env python3
"""PORTVIEW: the views out of the Orbiter's windows.

    python3 portview.py [--views front,up,left,right] [--size N] [--crop]
                        [--geometry VIEW=WxH+X+Y ...] [--port-base N]
                        [--test [lvlh | RA,DEC | BODY]] [--test-date UTC]
                        [--snapshot PREFIX]

One window per selected view, all in one process, sharing one set of GL
textures.  The plan, and what is still to come (Sun, Moon, planets, Earth,
LEO objects, and later ascent and entry), is in PORTVIEW_PLAN.md.

DATA.  yaGPC2's vehicle dynamics (YAGPC_VEHDYN=1) multicasts its truth state
as "TRU1" and big-endian doubles on port base + 98, one datagram per 0.05 s of
VEHICLE time: [0] vehicle t, [1] PASS GMT, [2-5] quaternion body -> M50
(w x y z), [6-8] body rates (rad/s), [9-11] M50 position (m), [12-14] M50
velocity (m/s), [15] main-wheel height (ft), [16] ground speed (kt), and in
newer builds [17] Unix time (-1 until set) and [18-26] the M50 -> Earth-fixed
rotation, row-major.  The views show the truth -- where the vehicle IS --
not PASS's navigated state.  Between datagrams the state is extrapolated, on
a vehicle clock locked to the datagrams' own time stamps, with the velocity
(and gravity) and the body rates, so the picture moves smoothly at the display
rate; when the vehicle is paused or restoring, nothing arrives and the
picture holds.

FRAMES.  Body: X forward, Y right, Z down.  M50: mean equator and equinox of
B1950, PASS's inertial frame; J2000 vectors are taken into it with the matrix
yaGPC2's star trackers use (src/startrk.c), so the two agree.

THE SKY.  Two layers, both from real catalogues (prepared once by
portview/fetch_assets.py into portview/cache/):
  - the diffuse light of the Milky Way, NASA SVS 4851 "Deep Star Maps 2020"
    with the Hipparcos and Tycho-2 stars removed: a plate carree map in J2000
    RA and Dec, centred on 0h, RA increasing to the left, in linear radiance;
  - the ~118,000 Hipparcos stars as points, brightness by V magnitude and
    colour by B-V, carried to the flight's date by their proper motions.
    Points stay sharp at any field of view, as a texture's stars cannot.
THE SUN, MOON AND PLANETS.  JPL's DE440s ephemeris (1849-2150) through
Skyfield, at the Unix time in TRU1 [17] (until yaGPC2 sends it, they are
hidden and the status line says NO DATE), seen from the Orbiter itself (the
Moon's parallax from LEO is up to a degree), at their true angular sizes:
  - the Sun, a white disk far brighter than anything else;
  - the Moon, textures/moon.jpg (north up, the near side), its phase and the
    tilt of its terminator from the Sun's direction, lit by the Lommel-
    Seeliger law, dimmed and reddened by the Earth's shadow in a lunar
    eclipse, with earthshine on the night side.  It is shown as an eye
    adapted to it sees it, keeping its markings at any exposure;
  - Venus, Mars, Jupiter and Saturn as points like the stars (they are under
    a pixel), by their magnitudes, in Ron's colours.
The Moon passes in front of the Sun; the Earth in front of all.

THE EARTH.  Ray-cast per pixel against PASS's ellipsoid (the Fischer 1960 one,
a = 6378166 m, f = 1/298.3) in PASS's Earth-fixed frame, from TRU1 [18-26] (or, lacking it,
sidereal time from [17], ~0.7 deg off; lacking both, a plain dark Earth):
  - by day, NASA Blue Marble NG for the flight's month (cloud-free), lit by
    the Sun through the atmosphere, with sun glint on water (GEBCO's
    land/water mask) and the Moon's shadow in solar eclipses;
  - by night, NASA Black Marble's city lights;
  - the atmosphere (Rayleigh, Mie, ozone; single scattering through a
    transmittance table), giving the blue limb, twilight, haze, the sky's
    blue seen from the ground, and the dimming and reddening of whatever is
    seen through it;
  - near a landing site (--site, default ksc), the site's own imagery from
    portview/fetch_assets.py, four nested rings from +-2000 km at ~500 m
    down to +-4 km at ~1 m (NAIP), so the approach and the runway are real
    photographs; the ground there at the runway's height from the navaids.
OTHER VEHICLES.  yaGPC2 sends TGT1 datagrams (port base + 109) for YAGPC_VEHDYN_TARGETS:
"TGT1" and big-endian doubles -- vehicle t, NORAD id, M50 position (m) and
velocity (m/s) of the centre of mass, quaternion body -> M50 (w x y z).  The
ISS (25544) is drawn from NASA JSC IGOAL's model as at STS-134 (May 2011),
prepared by portview/fetch_assets.py, in the ISS analysis frame (+X forward
through PMA-2, +Y starboard, +Z nadir): real 3-D with its own depth, lit by
the Sun less the Earth's shadow, with earthshine; not drawn when the Earth is
between; and, shrinking below ~10 pixels, a brilliant point that takes over
by its magnitude.  The views see from the crew's eye points (forward or aft
station), which matters at docking ranges.

NO SIMULATED GLARE OR ADAPTATION.  Every view shows the sky at the same
exposure, whatever bright object is in it: the viewer's own eyes already dim
the stars next to a Sun, Moon or daylit Earth on the screen, and a view that
dimmed its own stars would look wrong beside one that didn't.
Light is added up linearly in a floating-point buffer per view and only then
clipped and encoded for the screen, so exposure is one physical factor.  How
the sky "looks" from orbit is a matter of exposure: --exposure and
--milkyway set it, and the keys below change it live.

SIZE.  --size N scales every window as panelO6.py does: 768 is full size,
384 half.  Resizing a window (by --size or by dragging) scales the view, which
keeps its field of view; with --crop it keeps its angle per pixel instead,
so a bigger window shows more sky.

Keys: + / - exposure up / down 1/3 stop; ] / [ the Milky Way's brightness
relative to the stars; H the status line (only with --hud-key; otherwise H does nothing); Ctrl+Q (Cmd+Q
on a Mac) quits -- nothing else does, so a stray key can't close the views.
"""
import argparse
import importlib.util
import ctypes
import json
import math
import os
import shutil
import socket
import struct
import subprocess
import sys
import time


def adopt_nested_unpack(here):
    """Most unpackers put portview-essential.7z's (and portview-optional.7z's) contents in a folder named for the
    archive, giving portview-essential/portview/cache and portview-essential/textures.  Move them to where portview
    looks (here/portview/cache, here/textures), keeping anything already there, so the user need not know how to strip
    that level.  The folder may be nested again (portview-essential/portview-essential/..., which an unpacker makes when
    told to extract into a folder of that name from inside one), carry a suffix ("portview-essential (1)", or the
    archive's own name), or hold the contents one level up (portview-essential/cache/...).  (portview-textures/ is the
    name of the single archive these two replaced.)  Returns the folders it emptied, for the message of a failure."""
    seen = []
    for wrapper in sorted(os.listdir(here)):
        top = os.path.join(here, wrapper)
        low = wrapper.lower()
        if not (os.path.isdir(top) and low.startswith(("portview-essential", "portview-optional", "portview-bm500", "portview-textures"))):
            continue
        seen.append(wrapper)
        moved = False
        for dp, dn, fn in os.walk(top):
            rel = os.path.relpath(dp, top).replace(os.sep, "/")
            parts = [] if rel == "." else rel.split("/")
            # the folder whose files belong in portview/cache, or in textures: found by its own name, wherever it is
            if parts[-2:] == ["portview", "cache"] or (parts[-1:] == ["cache"] and parts[-2:-1] != ["portview"]
                                                       and "portview" not in parts[:-1]) or parts[-1:] == ["textures"]:
                dst_rel = "textures" if parts[-1] == "textures" else "portview/cache"
                dst = os.path.join(here, *dst_rel.split("/"))
                for sdp, sdn, sfn in os.walk(dp):
                    out = os.path.join(dst, os.path.relpath(sdp, dp))
                    os.makedirs(out, exist_ok=True)
                    for f in sfn:
                        target = os.path.join(out, f)
                        if not os.path.exists(target):
                            try:
                                shutil.move(os.path.join(sdp, f), target)
                                moved = True
                            except OSError as e:
                                print("portview: could not move %s: %s" % (os.path.join(sdp, f), e), file=sys.stderr)
                dn[:] = []          # its subfolders were taken with it
        if moved:
            shutil.rmtree(top, ignore_errors=True)      # what is left there duplicates files already in place
    return seen


def preflight():
    """Why portview can't run here, in one line, or None -- cheaply, before
    any of the large modules load.  simulatePASS runs `portview.py --check`
    before starting it, so a machine without them just goes without views."""
    need = (("numpy", "numpy"), ("PyQt6", "PyQt6"), ("OpenGL", "PyOpenGL"),
            ("PIL", "Pillow"), ("skyfield", "skyfield"))
    missing = [pip for mod, pip in need if importlib.util.find_spec(mod) is None]
    if missing:
        return "%s missing; pip install %s" % (", ".join(missing), " ".join(missing))
    here = os.path.dirname(os.path.abspath(__file__))
    seen = adopt_nested_unpack(here)
    dirs = [os.path.join(here, "textures"), os.path.join(here, "portview", "cache")]
    def have(f):
        return any(os.path.exists(os.path.join(d, f)) for d in dirs)
    absent = [f for f in ESSENTIAL if not have(f)]
    if absent:
        return ("its essential assets are missing (%s); unpack portview-essential.7z in this directory "
                "(a portview-essential/ folder made by your unpacker is fine; or let portview.py --setup do it; see textures/LICENSE.md)%s"
                % (", ".join(absent), ("; found %s in %s but no portview/cache inside it holding them" % (", ".join(seen), here))
                   if seen else "; no portview-essential* folder in %s" % here))
    return None


# What portview cannot run without: the star catalogue, the ephemeris and the land/water mask (the flat Earth is
# drawn from it).  Everything else -- the Milky Way, the night lights, the Blue Marble months and the sites' imagery --
# improves the picture and is looked for in portview-optional.7z; without it the sky is stars alone and the Earth a
# flat land and water.
ESSENTIAL = ("hipparcos.npy", "de440s.bsp", "watermask.png")


def optional_missing(here):
    """What the optional archive would add that is not here, as short phrases (empty when all is)."""
    dirs = [os.path.join(here, "textures"), os.path.join(here, "portview", "cache")]
    def have(f):
        return any(os.path.exists(os.path.join(d, f)) for d in dirs)
    out = [what for f, what in (("milkyway_8k.npy", "the Milky Way"), ("nightlights.jpg", "the night lights"))
           if not have(f)]
    if not any(f.startswith("bluemarble_") for d in dirs if os.path.isdir(d) for f in os.listdir(d)):
        out.append("the Blue Marble Earth")
    if not have(os.path.join("nightlights500", "BlackMarble_2016_A1_gray.jpg")):
        out.append("the 500 m city lights")
    if not have(os.path.join("sites", "zza", "ring.json")):
        out.append("the other sites' imagery")
    return out


if __name__ == "__main__":
    if "--setup" in sys.argv[1:]:       # unpack (and fetch) the picture archives; needs nothing the rest of portview does
        _here = os.path.dirname(os.path.abspath(__file__))
        _spec = importlib.util.spec_from_file_location("portview_setup_assets", os.path.join(_here, "portview", "setup_assets.py"))
        _mod = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        _i = sys.argv.index("--setup")
        _rc = _mod.main(sys.argv[_i + 1:], _here, {"essential": ESSENTIAL, "optional_missing": optional_missing})
        _why = preflight()
        _opt = optional_missing(_here)
        print("portview: not ready -- " + _why if _why else "portview: ready" + (", basic (without %s)" % ", ".join(_opt) if _opt else ""))
        sys.exit(_rc or (1 if _why else 0))
    _why = preflight()
    if "--gl-probe" in sys.argv[1:] and _why is not None and _why.startswith("its essential assets"):
        _why = None                     # --setup asks this before any asset is installed; it needs the modules, not the assets
    if "--check" in sys.argv[1:]:
        if _why is None:
            _opt = optional_missing(os.path.dirname(os.path.abspath(__file__)))
            print("portview: ready" if not _opt else
                  "portview: ready, basic (without %s; portview-optional.7z adds them: portview.py --setup)" % ", ".join(_opt))
        else:
            print("portview: not started -- " + _why)
        sys.exit(0 if _why is None else 1)
    if _why is not None and not {"-h", "--help"} & set(sys.argv[1:]):     # --help needs no assets
        print("portview: not started -- " + _why)
        sys.exit(1)

PROBE_STARS = bool(os.environ.get('PORTVIEW_PROBE'))     # log what the Earth pass puts in front of the brightest point of light (see _probe_stars)
import numpy as np                     # noqa: E402 (after the cheap check above)

from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtCore import Qt
from PyQt6.QtOpenGLWidgets import QOpenGLWidget

# Linux desktops under Wayland (WSLg among them): Qt draws through XWayland
# with GLX, but PyOpenGL, seeing WAYLAND_DISPLAY, would look for an EGL
# context and find none.  And under WSL, Mesa falls back to software unless
# told to use the GPU through Direct3D 12.  (Both before OpenGL or Qt load.)
if sys.platform.startswith('linux'):
    # Unset, Qt 6 picks Wayland wherever WAYLAND_DISPLAY is set (WSLg sets
    # it): choose X11 when there is a display, as simulatePASS does (and the
    # window layouts need X11 windows anyway); then PyOpenGL must use GLX.
    # A Wayland choice made on purpose gets EGL to match.
    if not os.environ.get('QT_QPA_PLATFORM') and os.environ.get('DISPLAY'):
        os.environ['QT_QPA_PLATFORM'] = 'xcb'
    qpa = os.environ.get('QT_QPA_PLATFORM', '')
    if qpa.startswith('xcb'):
        os.environ.setdefault('PYOPENGL_PLATFORM', 'glx')
    elif qpa.startswith('wayland'):
        os.environ.setdefault('PYOPENGL_PLATFORM', 'egl')
    try:
        with open('/proc/version') as _f:
            if 'microsoft' in _f.read().lower():
                os.environ.setdefault('GALLIUM_DRIVER', 'd3d12')
    except OSError:
        pass
    # A Raspberry Pi 5 (BCM2712: Pi 5, Pi 500, Compute Module 5): its v3d driver
    # stops at desktop GL 3.1 (the GPU has no tessellation or double-precision
    # shaders), so the 4.1 core context asked for below is refused.  Have Mesa
    # offer 4.1, as MEDS2.py does.  Matched on the chip, not on "Raspberry Pi",
    # since a later Pi's GPU may not need it; a value already set is kept.
    try:
        with open('/proc/device-tree/compatible', 'rb') as _f:
            if b'brcm,bcm2712' in _f.read().split(b'\0'):
                os.environ.setdefault('MESA_GL_VERSION_OVERRIDE', '4.1')
                os.environ.setdefault('MESA_GLSL_VERSION_OVERRIDE', '410')
    except OSError:
        pass

try:
    from OpenGL import GL
except ImportError as e:
    print("portview: a module it needs is missing (%s).\n"
          "  pip install PyOpenGL" % e.name)
    sys.exit(1)

# Every line this program prints carries the wall seconds since it started
# ("[  12.34s] portview: ...") once the arguments are read -- not for --check,
# whose one line is parsed -- so a run's stages (the textures' uploads, the
# truth's arrival, its date) can be measured from its log instead of inferred.
import builtins
_T0 = time.monotonic()
STAMP = {'on': False}


def print(*args, **kw):               # noqa: A001 -- deliberately shadows
    if STAMP['on'] and args and isinstance(args[0], str):
        args = ("[%7.2fs] %s" % (time.monotonic() - _T0, args[0]),) + args[1:]
    builtins.print(*args, **kw)


HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "portview", "cache")
# The textures: textures/ in the repository (the small ones) and, unpacked there from portview-textures.7z, the large
# ones (textures/LICENSE.md says what each is and where it came from).  portview/cache/ is where fetch_assets.py
# prepares them (and the data that are not textures: the ephemeris, the star catalogue, the ISS model); a texture
# found in neither place is looked for in the first.
TEXTURES_DIR = os.path.join(HERE, "textures")


def texture_path(*parts):
    for base in (TEXTURES_DIR, CACHE):
        p = os.path.join(base, *parts)
        if os.path.exists(p):
            return p
    return os.path.join(TEXTURES_DIR, *parts)


MILKYWAY = texture_path("milkyway_8k.npy")
HIPPARCOS = os.path.join(CACHE, "hipparcos.npy")
SITES_DIR = texture_path("sites")
ISS_MODEL = os.path.join(CACHE, "models", "iss")
def vehicle_models(chosen=()):
    """{key: NORAD id} for the prepared vehicle models (portview/vehicles/,
    by fetch_assets.py): each whose model.json names a NORAD id, unless one
    of chosen is a variant of the same vehicle (its model.json's
    'variant_of', e.g. Hubble as deployed in 1990), which then stands in
    for it."""
    import json
    out, variants = {}, {}
    d = os.path.join(CACHE, "models")
    for key in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        try:
            with open(os.path.join(d, key, "model.json")) as f:
                meta = json.load(f)
        except (OSError, ValueError):
            continue
        if meta.get('norad'):
            out[key] = int(meta['norad'])
        elif meta.get('variant_of'):
            variants[key] = int(meta['variant_of'])
    for key in chosen:
        if key not in variants:
            sys.exit("portview: no vehicle variant %r (variants: %s)" % (key, ", ".join(sorted(variants))
                                                                        or "none"))
        out = {k: n for k, n in out.items() if n != variants[key]}
        out[key] = variants[key]
    return out
def history_model(key):
    """{NORAD id: Model} of one installed historical station model (portview/history_models.py): in the frame the sim places its
    station in -- the ISS about its structural origin (the mesh is about its CG, so shifted by coordinates.json's
    mesh_to_station_translation_m), Mir about its CG (as it is)."""
    import json
    d = os.path.join(CACHE, "history", key)
    if not os.path.isfile(os.path.join(d, "model.json")):
        sys.exit("portview: --history-model %s: not installed (portview/history_models.py --need ... --install --source ...)" % key)
    meta = json.load(open(os.path.join(d, "model.json")))
    norad = int(meta['variant_of'])
    shift = None
    if norad == ISS_NORAD:
        shift = json.load(open(os.path.join(d, "coordinates.json")))["mesh_to_station_translation_m"]
    return {norad: Model(d, shift=shift)}
GANTRY_MODEL = os.path.join(CACHE, "models", "gantry")
# Launch pads.  vehdyn (PASS's nav-base I-loads, CGNCOM.hal) stands the
# stack nose up with the belly (+Z, the ET's side) north, so the port side and
# its crew hatch face west -- toward the Fixed Service Structure, which is on
# the pad's west side (NASA KSC, "Launch Complexes 39-A and 39-B"), its access
# arm reaching east to the hatch; the RSS swings round to the payload bay on
# the south.  The gantry model has its FSS on its +N side, so it is turned
# -90 deg (its north to the west); GANTRY_STACK is where, in its own frame,
# the ET's axis stands (estimated: FSS centre +26 m to the hatch, the hatch
# 2.2 m west of the Orbiter's line, that line 9.1 m south of the ET's axis).
# Each pad: the ET axis's place (lat, lon, deg) and the model's heading.  For
# 39A, vehdyn's nav base (PAD_LAT_RAD 0.49931150, PAD_LON_RAD -1.4068068:
# 28.6084416 N, 80.6040922 W, on PASS's ellipsoid) plus 9.12 m north, the
# Orbiter's line to the ET's axis.  39B's: the ET axis found by matching 39A's pad (+-150 m of it) against 39B's in the
# 2010 NAIP patches (patch_lc39a/b.jpg; same orientation, normalised cross-correlation 0.62, the next rotation 0.39; the
# 100 m and 150 m templates agree to ~1 m): 21.6 m north of the published, arc-second-rounded 28.62722 -80.62083 that was
# here, which had the gantry far from where the Orbiter stands.  The nav base is 9.12 m south of it (tools/make_sts081_flight.py).
GANTRY_STACK = (8.9, 12.6)               # model east, north (m)
# The model's base is the pad's surface, 48 ft above sea level (the pads are
# raised 15 m on their hardstands; its MLP deck, on 22 ft pedestals and 25 ft
# deep, 16 m above that).  Heights here are sea-level heights, as PASS's site
# heights are (the SLF's 8.3 ft), not true ellipsoidal ones (KSC's geoid is
# ~29 m below the ellipsoid).  Over the flat ground drawn at the site's height
# the pad's mound isn't modelled, so the gantry stands on a 12 m step.
PAD_SURFACE_M = 48 * 0.3048
PAD_SURFACE_FT = {'lc39a': 48.0, 'lc39b': 55.0}   # the concrete pad above sea level (owner: 39A 48 ft, 39B 55 ft)
PADS = {'lc39a': (28.608524, -80.604092, -90.0), 'lc39b': (28.627412, -80.620845, -90.0)}
DE440S = os.path.join(CACHE, "de440s.bsp")
MOON_IMAGE = texture_path("moon.jpg")
NIGHTLIGHTS = texture_path("nightlights.jpg")
WATERMASK = texture_path("watermask.png")


def bluemarble_path(month):
    return texture_path("bluemarble_%02d.jpg" % month)

FULL_SIZE = 768                    # --size units: 768 is the design (full) window
FRAME_PX = 4                       # the frame drawn around each view, logical px, any --size
FRAME_SRGB = (0.62, 0.62, 0.62)
MCAST_GROUP = "239.255.1.1"
TRUTH_OFFSET = 98
STATION_OFFSET = 92         # panelO6's control port: 'station fwd|aft|all' arrives here
# Which views each flight station sees; a view not shown is MINIMIZED and not
# drawn, and shown again is restored -- nothing is destroyed or created, so a
# change of station is as fast as the window manager (owner, 2026-10-12).
STATION_SEES = {"fwd": ("front", "up", "left", "right"), "aft": ("aft", "cctv"), "all": None}
TARGET_OFFSET = 109                # TGT1: other vehicles, from yaGPC2 (not 81-85, the GPCs' discretes; not 96, the crew scripts' progress)
ISS_NORAD = 25544
ISS_PMA2 = (15.655, 0.0, 5.562)          # its docking face on its axis, ISS frame (m), measured off the model's own PMA-2 (face ring X 15.655, barrel centre Z 5.562); --test vbar aims there
TRUTH_DOUBLES_MIN = 15
TRUTH_DOUBLES_MAX = 30
STALE_S = 2.0                      # wall seconds without truth before "STALE"
MU_EARTH = 3.986004418e14          # m^3/s^2, only for extrapolating ~0.05 s
OMEGA_EARTH = 7.2921159e-5         # rad/s, the same

D2R = math.pi / 180.0

# J2000 -> M50 (B1950), exactly yaGPC2's src/startrk.c J2000_TO_B1950.
J2000_TO_M50 = np.array([
    [0.9999256782, 0.0111820610, 0.0048579479],
    [-0.0111820611, 0.9999374784, -0.0000271474],
    [-0.0048579477, -0.0000271765, 0.9999881997]])

UNIX_J2000 = 946728000.0          # 2000-01-01 12:00 TT, near enough for stars


def _dir(az, el):
    """Body-frame unit vector at azimuth az (deg, right of the nose) and
    elevation el (deg, above the body X-Y plane; body Z is down)."""
    a, e = az * D2R, el * D2R
    return (math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), -math.sin(e))


# Ron's shapes: the front view 2:1, the others square at its height, all at
# the same angle per pixel; that height the forward window's own, 29 deg (10 up
# to 19 down, below), so 29 deg square and 54.7 deg across the front.
VIEW_VFOV = 29.0
SIDE_HFOV = VIEW_VFOV
FRONT_HFOV = 2.0 * math.degrees(math.atan(2.0 * math.tan(math.radians(VIEW_VFOV / 2.0))))

# The crew's eyes, body axes (m) from vehdyn's body origin, the Orbiter's dry
# CG at X_o 1100, Y_o 0, Z_o 375 in (vehdyn.c DRY_CG_XO/ZO; body =
# (-(X_o - 1100), Y_o, -(Z_o - 375)) * 0.0254).  TRU1's r is the current
# centre of mass, offset from it by TRU1 [27-29] (the whole stack's on the
# pad: ~12.7 m), which the views subtract.
# The eye, approximately: the pilots' design eye ~X_o 520, Z_o 470, for every
# view (the overhead windows, X_o 542.5 per SFOM vol. 12 fig. 2.1-3, are just
# behind and above their heads).  It matters most on the pad and near another
# vehicle.
def _structural(xo, yo, zo):
    return (-(xo - 1100.0) * 0.0254, yo * 0.0254, -(zo - 375.0) * 0.0254)


EYE_FWD = _structural(520.0, 0.0, 470.0)


# THE ORBITER'S OWN SHADOW AND DOCKING LIGHTS, on a target near it (the Orbiter itself is not drawn: its windows and cameras are inside it).
# Coarse, from the published dimensions (structural inches, _structural): the solids that stand between the Sun and a target held above the payload
# bay -- the fuselage and its sill (the bay is open above Z_o 480, so a solid box up to the sill hides the same rays), the forward fuselage, the aft
# end, the wings (a double delta, roughly) and the tail.  Hard-edged, no penumbra; the target does not shadow itself or the Orbiter.  The shadow
# takes the direct sunlight off a target surface (earthshine stays).  OFF BY DEFAULT (owner, 2026-11-28: it showed nothing useful): NSTS_PORTVIEW_SHADOW=1 turns it on.
# The docking lamps are ON by default (they, with the CCTV's automatic light compensation, give the night picture); NSTS_PORTVIEW_ODS_LIGHTS=0 turns them off.
def _hull_planes(vs):
    """The faces of the convex solid whose vertices are vs (n, d: inside is n.p <= d), at most 8."""
    vs = [np.asarray(v, float) for v in vs]
    c = sum(vs) / len(vs)
    out = []
    for i in range(len(vs)):
        for j in range(i + 1, len(vs)):
            for k in range(j + 1, len(vs)):
                n = np.cross(vs[j] - vs[i], vs[k] - vs[i])
                ln = float(np.linalg.norm(n))
                if ln < 1e-9:
                    continue
                n = n / ln
                d = float(np.dot(n, vs[i]))
                if float(np.dot(n, c)) > d:
                    n, d = -n, -d
                if all(float(np.dot(n, v)) <= d + 1e-6 for v in vs) and \
                        not any(np.allclose(n, o[0], atol=1e-5) and abs(d - o[1]) < 1e-5 for o in out):
                    out.append((n, d))
    return out[:8]


def _box_pts(x0, x1, y0, y1, z0, z1):
    return [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]


def _prism_xy(poly, z0, z1):
    return [(x, y, z) for x, y in poly for z in (z0, z1)]


def _prism_xz(poly, y0, y1):
    return [(x, y, z) for x, z in poly for y in (y0, y1)]


ORBITER_SOLIDS_IN = [
    _box_pts(236, 576, -70, 70, 300, 470),                                                      # forward fuselage
    _box_pts(576, 1307, -102, 102, 250, 480),                                                   # the fuselage to the payload-bay sill
    _box_pts(1307, 1528, -100, 100, 255, 480),                                                  # the aft end
    _prism_xy([(600, 100), (900, 210), (1240, 468), (1307, 468), (1307, 100)], 245, 285),       # the starboard wing
    _prism_xy([(600, -100), (900, -210), (1240, -468), (1307, -468), (1307, -100)], 245, 285),  # the port wing
    _prism_xz([(1100, 480), (1307, 480), (1307, 796), (1230, 796)], -12, 12),                   # the tail
]
# The docking lights of the 1993 centerline-camera test (NASA TM-104783 sec 2.5, Fig 3): two inside the docking adapter (the centerline lights), two
# on the docking truss (both on the starboard side), the overhead docking light on the forward bulkhead (the bulkhead flood points aft, into the
# bay: left out).  The report gives lumens and beam spread only for the docking light (2150 lm, 40 deg to 10 % of the peak) and the RMA light (2097 lm,
# 50 deg), which it treats as interchangeable with the overhead light; the others are taken as the docking light.  POSITIONS are read off Figure 3's
# sketch -- the report gives none -- and are approximate; the report warns that this is STS-71's configuration.  (xo, yo, zo, aim xo, yo, zo, lumens, beam deg)
ODS_LIGHTS_IN = [
    (649, -22, 440, 0, 0, 1, 2150.0, 40.0),            # the port centerline light
    (649, 22, 440, 0, 0, 1, 2150.0, 40.0),             # the starboard centerline light
    (600, 95, 465, 49, -95, 75, 2150.0, 40.0),         # the port-most truss light, aimed up the ring's axis
    (700, 95, 465, -51, -95, 75, 2150.0, 40.0),        # the starboard-most truss light
    (576, 0, 470, 0, 0, 1, 2097.0, 50.0),              # the overhead docking light
]
CCTV_ALC = os.environ.get("CCTV_ALC", "1") != "0"                 # the aft monitor's automatic light compensation (ON by default again, owner 2026-11-28: its adjustments are subtle but present), see ViewWidget._cctv_alc
CCTV_ALC_TARGET = float(os.environ.get("CCTV_ALC_TARGET", "0.12"))    # the mean linear luminance it works toward
CCTV_ALC_MAX = float(os.environ.get("CCTV_ALC_MAX", "40"))            # its greatest gain (about 5 stops)
SUN_LUX = 127000.0                                     # the Sun's illuminance at 1 AU, for the lamps' scale against the shader's sun term


def _orbiter_shadow_planes():
    k = 0.0254
    pl = np.zeros((64, 4), np.float32)
    n = 0
    for sol in ORBITER_SOLIDS_IN:
        vs = [np.array(_structural(*v)) for v in sol]
        for i, (nn, d) in enumerate(_hull_planes(vs)):
            pl[n * 8 + i] = (*nn, d)
        n += 1
    return n, pl


def _ods_lights():
    """-> (positions m body (n,3), aim unit (n,3), peak cd (n,), cos exponent (n,))."""
    pos, aim, cd, ex = [], [], [], []
    for x, y, z, ax, ay, az, lm, beam in ODS_LIGHTS_IN:
        pos.append(_structural(x, y, z))
        a = np.array([-ax, ay, -az], float)
        aim.append(a / np.linalg.norm(a))
        e = math.log(0.1) / math.log(math.cos(math.radians(beam / 2.0)))      # 10 % of the peak at the beam's edge
        ex.append(e)
        cd.append(lm * (e + 1.0) / (2.0 * math.pi))
    return np.array(pos), np.array(aim), np.array(cd), np.array(ex)


# EXTERIOR LIGHTS, individually switched from the "Exterior Lights" window (the L key in any view).
#   ods       the docking lights of TM-104783 (the two centerline lights in the docking adapter and the two on the docking truss);
#   overhead  the overhead docking light on the forward payload-bay bulkhead, aimed along -Z (JSC-10589 sec 3.3.8: a 230 W metal-halide spotlight on
#             panel A1, ~1,200 cd, a 10 deg beam to half intensity, "sufficient to determine target attitude at 700 ft"; TM-104783's 1993 figures for
#             the same light, used here, are 2097 lm over 50 deg, about 8,100 cd on axis -- the two sources disagree);
#   stream    the portable xenon searchlight ("streamlight", JSC-10589: one million candlepower, on a camera bracket at an overhead window, optional,
#             first flown on 51-A; carried on STS-76).  WHETHER STS-81 CARRIED IT IS NOT ESTABLISHED, so it is off by default.  Its beam is not given:
#             20 deg to 10 % of the peak is assumed, the window's transmission is taken as 0.5 (the handbook says only that use is "constrained by window
#             transmissivity"), and it is aimed at the target (the crew held it on it);
#   mir       the target's running lights: NASA's History of Space Shuttle Rendezvous says "18 lights of varying intensity and character (flashing and
#             non-flashing) distributed across Mir" served the star tracker.  Nothing else about them is documented: their places (here the 18 most
#             rule: ten steady at the solar arrays' tips, eight flashing -- four on the Docking Module's base, four round the core cylinder, after the owner's
#             reading of flight video), colour (white), flash (1 Hz for 0.15 s, in different phases), their pointing outward (seen from the side each faces)
#             and intensity (the slider; 100 cd to start) are a DISPLAY AID.
STREAM_POS_IN = (560.0, 0.0, 470.0)       # the aft station's overhead window (the 'aft' view's eye)
STREAM_CD, STREAM_T, STREAM_BEAM = 1.0e6, 0.5, 20.0
STREAM_REF_CD, STREAM_REF_M = 1.0e8, 152.4   # the constant-brightness streamlight (a DISPLAY AID, not the real lamp): the intensity that gives, at the target, what 100,000,000 cd gives at 500 ft, at any range
NAV_N = 18
NAV_D_FULL_M = 152.4                          # 500 ft: beyond it the lamp discs are the slider's physical size; inside it they keep that size's angular width
NAV_GLOW_FLASH = float(os.environ.get("NSTS_PORTVIEW_NAV_FLASH", "40.0"))     # the flashing lights' brightness: the owner's video has them overwhelming the low-light camera
NAV_PX_STEADY, NAV_PX_FLASH, NAV_PX_MIN = 6.0, 11.0, 2.0      # their discs' least width on the screen (px): a point core at 537 ft was as dim as a star (the owner's night run)
NAV_GLOW = 12.0                              # the running lights' glow at 150 m and 100 cd (a display setting)


def _ext_lights_init():
    on = os.environ.get("NSTS_PORTVIEW_ODS_LIGHTS", "1") != "0"
    st = dict(ods=on, overhead=on, stream=False, stream_const=True, mir=True, mir_cd=100.0, mir_d=0.75)
    t = os.environ.get("NSTS_PORTVIEW_LIGHTS")          # a test hook: the names of the lights that are on ("none" for none)
    if t:
        names = [x.strip() for x in t.split(",")]
        for k in ('ods', 'overhead', 'stream', 'mir'):
            st[k] = k in names
        st['stream_const'] = 'stream_real' not in names
        if 'stream_real' in names:
            st['stream'] = True                          # the real 1 Mcd lamp, not the constant-brightness display aid
    return st


EXT_LIGHTS = _ext_lights_init()


def nav_lights_def(model):
    """The target's 18 running lights, in the model's frame: (points (18,3), outward directions (18,3), flashing (18,) bool, period s (18,), on-fraction (18,)),
    cached on the model.  Ten STEADY lights at the solar arrays' tips (the farthest-apart points of the arrays' cells) and eight FLASHING ones on the modules' bodies:
    two on Kvant-1, four round the core at mid-length, two at the docking end (the Docking Module's base).
    EVIDENCE (the owner's video, STS-63 Flight Day 4, 28:19-29:03, the Orbiter's low-light camera looking at Mir from Kristall's end; brightness of each lamp
    measured over 430 frames at 10/s): steady lamps at both tips of the core's arrays; a flashing lamp on Kvant-1 (period 1.30 s, lit 45% of it), one on the core at
    mid-length (0.78 s, 22%) and one at Kristall's outer end, the docking area (0.84 s, 40%), all on the side facing the camera.  ASSUMED: the lamps on the sides
    the video does not show (placed by symmetry), the other arrays' tips, and that the 1995 lamps were still so in 1997 (Kristall's end carried the Docking Module
    by then).  Each lamp points outward, so it shows only from the side it faces and lights nothing of Mir."""
    d = getattr(model, 'navDef', None)
    if d is not None:
        return d
    mp = getattr(model, 'matpos', {})
    pts, nrm, fl, per, duty = [], [], [], [], []
    cells = [v for k, v in mp.items() if k.startswith('cells')]
    if cells:
        v = np.vstack(cells).astype(np.float64)
        chosen = [int(np.argmax(np.linalg.norm(v, axis=1)))]
        dmin = np.linalg.norm(v - v[chosen[0]], axis=1)
        while len(chosen) < 10:
            q = int(np.argmax(dmin))
            chosen.append(q)
            dmin = np.minimum(dmin, np.linalg.norm(v - v[q], axis=1))
        for q in chosen:
            pts.append(v[q])
            nrm.append(v[q] / max(float(np.linalg.norm(v[q])), 1e-6))
            fl.append(False)
            per.append(1.0)
            duty.append(1.0)
    body = [mp[k].astype(np.float64) for k in ('hull white', 'blanket', 'blanket flat', 'metal', 'dark') if k in mp and len(mp[k])]
    if body:
        body = np.vstack(body)
        ax = np.array([0.05, -0.5])                              # the station's long axis (the model's x) in (y, z)
        def on_hull(x0, ang):
            """The body's outermost point at station x0 in the direction ang (deg from +y toward +z), within the pressurised modules' radius."""
            u = np.array([math.cos(math.radians(ang)), math.sin(math.radians(ang))])
            sel = body[np.abs(body[:, 0] - x0) < 0.6]
            rr = sel[:, 1:3] - ax
            keep = (np.linalg.norm(rr, axis=1) < 2.7) & ((rr @ u) > 0.8 * np.linalg.norm(rr, axis=1))
            if not np.any(keep):
                return None
            sel, rr = sel[keep], rr[keep]
            return sel[int(np.argmax(rr @ u))], np.array([0.0, u[0], u[1]])
        for x0, angs, pr, dt in ((-12.5, (90.0, 270.0), 1.30, 0.45),                 # Kvant-1: the camera's side (+z) and its opposite
                                 (-5.0, (90.0, 0.0, 270.0, 180.0), 0.78, 0.22)):      # the core at mid-length: the camera's side first
            for a in angs:
                r = on_hull(x0, a)
                if r is not None:
                    pts.append(r[0]); nrm.append(r[1]); fl.append(True); per.append(pr); duty.append(dt)
    dm = mp.get('dm skin')
    if dm is not None and len(dm):
        dm = dm.astype(np.float64)
        axd = np.array([float(np.mean(dm[:, 0])), float(np.mean(dm[:, 1]))])        # the Docking Module's axis runs along the model's z, its base toward the Shuttle
        z1 = float(np.max(dm[:, 2])) - 0.3
        for a in (0.0, 180.0):
            u = np.array([math.cos(math.radians(a)), math.sin(math.radians(a))])
            sel = dm[np.abs(dm[:, 2] - z1) < 0.6]
            if not len(sel):
                sel = dm
            q = sel[int(np.argmax((sel[:, :2] - axd) @ u))]
            n = np.array([0.5 * u[0], 0.5 * u[1], 1.0])                              # toward the approaching Orbiter and a little outward
            pts.append(q); nrm.append(n / np.linalg.norm(n)); fl.append(True); per.append(0.84); duty.append(0.40)
    model.navDef = (np.array(pts, np.float32), np.array(nrm, np.float32), np.array(fl, bool), np.array(per, np.float64), np.array(duty, np.float64))
    return model.navDef


def nav_lights_on(t, fl, per, duty):
    """Which are lit at time t (s): the steady ones always, a flashing one for its on-fraction of its own period (each in its own phase)."""
    on = np.ones(len(fl), bool)
    for i in range(len(fl)):
        if fl[i]:
            on[i] = (((t / per[i]) + 0.37 * i) % 1.0) < duty[i]
    return on



# The views.  'fwd' is the line of sight and 'up' the top of the picture, in
# body axes; 'w' x 'h' the window in logical pixels at --size 768, and 'hfov'
# its horizontal field of view (deg) at that size.  The lines of sight are the
# centres of the windows' fields of view from the crew's design eye points,
# SFOM vol. 12, Crew Systems (JSC-12770), fig. 3.28-5:
#   front: the forward windows W3/W4, 18 deg outboard to 14 deg inboard,
#          10 deg up to 19 deg down: straight ahead, 4.5 deg down.
#   up:    the overhead windows W7/W8, 35 deg forward to 45 deg aft of the
#          zenith: 5 deg aft of straight up, seen as the pilots see them, from
#          their seats facing forward with heads tipped back (top of the
#          picture toward the tail; right is right, as in the other views):
#          for the Earth below while the Orbiter flies upside down (Ron).
#   left, right: the side windows W1/W6, 71-103 deg outboard, 6 deg up to
#          18-28 deg down: 88 deg out, 8 deg down.
#   aft:   the aft flight deck's overhead windows W11/W12, from the aft
#          station (eye ~X_o 560, Z_o 470), facing aft with the head tipped
#          back: 10 deg aft of the zenith, the top of the picture toward the
#          nose -- where the crew watched the ISS from the R-bar to the
#          +V-bar.  APPROXIMATE.
#   cl:    the ODS centerline camera, on the docking ring's axis at X_o 649.00,
#          Z_o 422.85 (rndz_instruments.py's CLCAM_XO/ZO: Shuttle Systems
#          Handbook Vol 3, SCOM 2.20), looking out along the ring's axis
#          (body -Z), the top of the picture the nose; a 30 deg field.  The
#          rendezvous's last legs are flown on it.
#   cctv:  the same camera as the crew saw it on the aft station's MON 1
#          (panel A3): the CTVC's own 4:3 NTSC picture at its zoom (40.0 deg
#          for the corridor, 10.1 for the alignment, 74.4 with none), the
#          monitor's green crosshair and data, and the CC 9-17 transparency
#          taped over the screen.  See CCTV below.
VIEWS = {
    'front': dict(title="CDR/PLT Forward View", fwd=_dir(0, -4.5), up=(0, 0, -1),
                  w=1536, h=768, hfov=FRONT_HFOV, eye=EYE_FWD),
    'up': dict(title="CDR/PLT Overhead View", fwd=_dir(180, 85), up=(-1, 0, 0),
               w=768, h=768, hfov=SIDE_HFOV, eye=EYE_FWD),
    'left': dict(title="CDR Side View", fwd=_dir(-88, -8), up=(0, 0, -1),
                 w=768, h=768, hfov=SIDE_HFOV, eye=EYE_FWD),
    'right': dict(title="PLT Side View", fwd=_dir(88, -8), up=(0, 0, -1),
                  w=768, h=768, hfov=SIDE_HFOV, eye=EYE_FWD),
    'aft': dict(title="Aft Station Overhead View", fwd=_dir(180, 80), up=(1, 0, 0),
                w=768, h=768, hfov=SIDE_HFOV, eye=_structural(560.0, 0.0, 470.0)),
    'cl': dict(title="ODS Centerline Camera", fwd=(0, 0, -1), up=(1, 0, 0),
               w=768, h=768, hfov=30.0, eye=_structural(649.0, 0.0, 422.85)),
    'cctv': dict(title="MON1", fwd=(0, 0, -1), up=(1, 0, 0),
                 w=768, h=576, hfov=40.0, eye=_structural(649.0, 0.0, 422.85), cctv=True),
}

# THE AFT MONITOR'S PICTURE (the 'cctv' view): STS-134's docking setup, from
# the documents gathered in forClaude/docs/apds-cctv-aft-findings.md (B):
#   - the camera: a CTVC, colour, 3-CCD, NTSC (RS-170A), so 4:3, behind the
#     ODS hatch window (APAS p4; SCOM p163).  Its fields (GPO p114 Table
#     3.9-2): full zoom 10.1 x 7.6 deg, the corridor setting 40.0 x 30.8, no
#     zoom 74.4 x 59.9.  STS-134 docked at 40.0 with the corridor scale and
#     checked alignment at 10.1 (RNDZ p154).
#   - set up ALC AVG, GAM BLK STR ON, COLOR BAL SUN (RNDZ p154); the black
#     stretch's gamma is 2.0 (SCOM p163).  Here: the low end of the picture
#     lifted by a gamma-2 curve fading out by mid-grey.
#   - the CTVC's resolution and lens distortion are NOT documented: drawn as
#     a broadcast NTSC camera, ~480 visible lines and ~330 TV lines of
#     horizontal resolution (a slight horizontal softness), faint scan
#     lines, no distortion.  Choices, not data.
#   - the monitor (A3 MON 1, a 10-inch colour CTVM, MON 1 - CENTERLINE): an
#     electronic GREEN crosshair drawn by the monitor, green lens data
#     (zoom/focus/iris) at the top and camera data (ID, pan/tilt, temp) at
#     the bottom, USCAN ON so the whole frame shows (SCOM p172-173).
#   - over the screen, a TRANSPARENCY, CC 9-17 "C/L CAMERA CORRIDOR AND
#     ALIGNMENT" (RNDZ p315): a 10 x 8 grid on the crosshair, axis ticks 1-5
#     across and 1-3 up, a small centre square, two circles -- the 5 and 8
#     deg corridors at 40 deg (an inference from the card's scale, not
#     printed on it).  Fixed to the screen, not the scene; black ink.
CCTV = dict(zoom=40.0, overlay='corridor', reticle=True, data=True, alc=None)
CCTV_ZOOMS = {10.1: 7.6, 40.0: 30.8, 74.4: 59.9}         # HFOV -> VFOV, deg (GPO p114)


def unit(v):
    v = np.asarray(v, float)
    return v / np.linalg.norm(v)


def view_basis(spec):
    """Camera -> body: columns right, up, line of sight."""
    f = unit(spec['fwd'])
    u = unit(np.asarray(spec['up'], float) - np.dot(spec['up'], f) * f)
    r = np.cross(f, u)
    return np.column_stack([r, u, f])


# --------------------------------------------------------------------------
# Quaternions: [w x y z], body -> M50, as in TRU1.

def quat_to_matrix(q):
    w, x, y, z = q
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
        [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
        [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])


def matrix_to_quat(m):
    t = m[0, 0] + m[1, 1] + m[2, 2]
    if t > 0:
        s = 2.0 * math.sqrt(1.0 + t)
        q = [0.25 * s, (m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s,
             (m[1, 0] - m[0, 1]) / s]
    else:
        i = int(np.argmax([m[0, 0], m[1, 1], m[2, 2]]))
        j, k = (i + 1) % 3, (i + 2) % 3
        s = 2.0 * math.sqrt(1.0 + m[i, i] - m[j, j] - m[k, k])
        q = [0.0, 0.0, 0.0, 0.0]
        q[0] = (m[k, j] - m[j, k]) / s
        q[1 + i] = 0.25 * s
        q[1 + j] = (m[j, i] + m[i, j]) / s
        q[1 + k] = (m[k, i] + m[i, k]) / s
    q = np.array(q)
    return q / np.linalg.norm(q)


def quat_mul(a, b):
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return np.array([w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
                     w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
                     w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
                     w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2])


def quat_advance(q, w_body, dt):
    """q (body -> M50) after turning at body rates w_body for dt."""
    w = np.asarray(w_body, float)
    a = np.linalg.norm(w) * dt
    if a < 1e-12:
        return np.asarray(q, float)
    ax = w / np.linalg.norm(w)
    dq = np.concatenate([[math.cos(a / 2)], ax * math.sin(a / 2)])
    return quat_mul(q, dq)


# --------------------------------------------------------------------------
# The truth state.

class Truth(object):
    """One TRU1 datagram."""
    __slots__ = ('t', 'gmt', 'q', 'w', 'r', 'v', 'unix', 'm50_to_ef', 'cg', 'a', 'v_seen')

    @classmethod
    def parse(cls, d):
        if len(d) < 4 + 8 * TRUTH_DOUBLES_MIN or d[:4] != b"TRU1":
            return None
        n = min((len(d) - 4) // 8, TRUTH_DOUBLES_MAX)
        v = struct.unpack(">%dd" % n, d[4:4 + 8 * n])
        s = cls()
        s.t, s.gmt = v[0], v[1]
        s.q = np.array(v[2:6])
        s.w = np.array(v[6:9])
        s.r = np.array(v[9:12])
        s.v = np.array(v[12:15])
        s.unix = v[17] if n > 17 and v[17] >= 0 else None
        s.m50_to_ef = np.array(v[18:27]).reshape(3, 3) if n >= 27 else None
        # The centre of mass r and v describe, from the dry CG, body axes (m):
        # the whole stack's on the pad and in ascent; moves with propellant.
        s.cg = np.array(v[27:30]) if n >= 30 else np.zeros(3)
        # A packet sent before the vehicle model has a state (seen at the start of a run: position 1,500 km below the
        # surface, 170,000 km/s) is no pose.  Taking it moved the eye away from the pad, so the pad's imagery was
        # dropped for the landing site's and the launch showed flat colour and a bare gantry.
        rn, vn = float(np.linalg.norm(s.r)), float(np.linalg.norm(s.v))
        if not (5.0e6 < rn < 1.0e9 and vn < 5.0e4):
            return None
        s.a = None                     # acceleration, from successive datagrams
        s.v_seen = None                # velocity, as the positions show it
        return s


class VehicleClock(object):
    """Vehicle time now, from the datagrams' own vehicle time stamps.

    The target is a least-squares line, vehicle time against wall time, through
    the last FIT_S of datagrams, which averages out their arrival jitter.  The
    time shown follows the target at the fitted rate, speeding up or slowing
    down by at most SLEW of it to close any gap, so the picture never jerks.
    A jump (restore, a new run, time going backward) resets it, and it never
    runs more than HOLD_S of vehicle time past the newest datagram, so a
    paused vehicle holds still.  Both limits are for a vehicle running at real
    time and scale with the rate: at --rate 10, 0.12 s of vehicle time is
    12 ms of wall time, and every late datagram stopped the clock and then
    snapped it on -- a picture that jerked."""
    FIT_S = 3.0
    RESET_S = 0.5
    HOLD_S = 0.12
    SLEW = 0.1

    def __init__(self):
        self.pts = []              # (wall, vehicle t)
        self.a = self.rate = None  # target(wall) = a + rate * wall
        self.last_t = None
        self.shown = self.shownAt = None

    def _reset(self):
        # The rate is kept: a run at --rate 10 measured as 1 (the first
        # guess) fell 0.5 s behind within 50 ms and reset again, before
        # ever fitting -- so it ran at 1x, snapping on about once a second.
        self.pts = []
        self.a = None
        self.shown = None

    def _scale(self):
        return max(1.0, self.rate or 1.0)

    def datagram(self, t, wall):
        if self.last_t is not None and (t < self.last_t or t - self.last_t > 5.0 * self._scale()
                                        or (self.rate is not None and
                                            abs(t - self.a - self.rate * wall) > self.RESET_S * self._scale())):
            self._reset()
        self.last_t = t
        self.pts.append((wall, t))
        while wall - self.pts[0][0] > self.FIT_S:
            self.pts.pop(0)
        n = len(self.pts)
        if n < 2:
            self.rate = self.rate or 1.0
            self.a = t - self.rate * wall
            return
        w0 = self.pts[0][0]
        sw = sum(p[0] - w0 for p in self.pts) / n
        st = sum(p[1] for p in self.pts) / n
        cov = sum((p[0] - w0 - sw) * (p[1] - st) for p in self.pts)
        var = sum((p[0] - w0 - sw) ** 2 for p in self.pts)
        if var > 1e-8 and wall - w0 > 0.05:
            self.rate = max(0.0, cov / var)
        self.a = st - self.rate * (sw + w0)

    def now(self, wall):
        if self.a is None:
            return None
        k = self._scale()
        target = min(self.a + self.rate * wall, self.last_t + self.HOLD_S * k)
        if self.shown is None or abs(target - self.shown) > self.RESET_S * k:
            self.shown, self.shownAt = target, wall
            return target
        dw = wall - self.shownAt
        step = self.rate * dw
        gap = target - (self.shown + step)
        lim = self.SLEW * step
        step += max(-lim, min(lim, gap))
        hold = max(self.shown, self.last_t + self.HOLD_S * k)
        self.shown, self.shownAt = min(self.shown + max(0.0, step), hold), wall
        return self.shown


class FrameState(object):
    """Everything a frame is drawn from, once per tick for all the views."""
    __slots__ = ('ok', 'stale', 't', 'gmt', 'unix', 'C', 'r', 'v', 'r_j2k',
                 'm50_to_ef', 'sky', 'targets', 'cg')

    def __init__(self):
        self.ok = False
        self.stale = False
        self.sky = None                # SkyBodies, when the date is known
        self.targets = {}              # NORAD id -> (M50 position, body -> M50)


class Target(object):
    """One TGT1 datagram: another vehicle (the ISS), from yaGPC2's vehicle
    dynamics: vehicle t, NORAD id, M50 position (m) and velocity (m/s) of its
    centre of mass, and its attitude, quaternion body -> M50 (w x y z)."""
    __slots__ = ('t', 'id', 'r', 'v', 'q', 'a', 'v_seen', 'w', 'rel_b', 'rel_q', 'rel_vb', 'rel_w')

    @classmethod
    def parse(cls, d):
        if len(d) < 4 + 8 * 12 or d[:4] != b"TGT1":
            return None
        v = struct.unpack(">12d", d[4:4 + 8 * 12])
        s = cls()
        s.t, s.id = v[0], int(v[1])
        s.r, s.v, s.q = np.array(v[2:5]), np.array(v[5:8]), np.array(v[8:12])
        s.a = s.v_seen = s.w = None
        s.rel_b = s.rel_q = s.rel_vb = s.rel_w = None
        return s

    def at(self, t):
        """Position and attitude at vehicle time t (the attitude turns too
        slowly, ~0.07 deg/s in LVLH, to matter between datagrams).  Carried
        forward EXACTLY as extrapolate() carries the Orbiter -- the velocity
        its positions show and the acceleration seen between its last two
        datagrams -- so that two vehicles moving together (docked, or close
        in) stay together on the screen: by two different extrapolations at
        7.7 km/s, a difference of a few mm/s between vehdyn's v and how r
        moves was a sawtooth of the target in the centerline camera."""
        dt = t - self.t
        if self.a is not None:
            g = self.a
        else:
            rn = np.linalg.norm(self.r)
            g = -MU_EARTH * self.r / rn ** 3
        v = self.v_seen if self.v_seen is not None else self.v
        # Its attitude turned on too, at the body rate its last two datagrams
        # show, as the Orbiter's is at TRU1's: held, the ISS lags the
        # Orbiter (turning together at the orbital rate, 0.065 deg/s, when
        # docked) by up to 0.005 deg at each datagram, which across the 17 m
        # from its centre to PMA-2 jumps the centerline target a few lines.
        q = self.q if self.w is None else quat_advance(self.q, self.w, dt)
        return self.r + v * dt + 0.5 * g * dt * dt, quat_to_matrix(unit(q))


def extrapolate(s, t):
    """The state of datagram s carried forward to vehicle time t."""
    dt = t - s.t
    fs = FrameState()
    fs.ok = True
    fs.t = t
    fs.gmt = s.gmt + dt
    fs.unix = None if s.unix is None else s.unix + dt
    # The acceleration seen between the last two datagrams: right on the pad
    # (held up, not falling), under thrust and in orbit alike.  Free fall would
    # sag the stack ~7 cm between datagrams and snap it back, a jitter of the
    # gantry 22 m outside the commander's window.
    if s.a is not None:
        g = s.a
    else:
        rn = np.linalg.norm(s.r)
        g = -MU_EARTH * s.r / rn ** 3 if rn > 1e6 else np.zeros(3)
    # And the velocity the positions themselves show, where there is one: on
    # the pad vehdyn's v (omega x r about M50's pole) differs from how r moves
    # (about the true pole, 0.6 deg away) by 1.5 m/s -- 8 cm between datagrams.
    v = s.v_seen if s.v_seen is not None else s.v
    fs.r = s.r + v * dt + 0.5 * g * dt * dt
    fs.v = v + g * dt
    fs.r_j2k = J2000_TO_M50.T @ fs.r
    fs.cg = s.cg
    fs.C = quat_to_matrix(unit(quat_advance(s.q, s.w, dt)))     # body -> M50
    # The Earth turns too: carrying the position forward but not the Earth
    # would slide the ground under the Orbiter by up to ~20 m (0.05 s at
    # 408 m/s at KSC) and snap it back at each datagram.
    if s.m50_to_ef is None:
        fs.m50_to_ef = None
    else:
        th = OMEGA_EARTH * dt
        fs.m50_to_ef = np.array([[math.cos(th), math.sin(th), 0.0],
                                 [-math.sin(th), math.cos(th), 0.0],
                                 [0.0, 0.0, 1.0]]) @ s.m50_to_ef
    return fs


def mcast_socket(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    except (AttributeError, OSError):
        pass
    s.bind(('', port))
    iface = os.environ.get('NSTS_BUS_IFACE', '127.0.0.1')
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                 socket.inet_aton(MCAST_GROUP) + socket.inet_aton(iface))
    s.setblocking(False)
    return s


class TruthFeed(QtCore.QObject):
    """TRU1 from yaGPC2, read as each datagram arrives."""

    def __init__(self, port_base):
        super().__init__()
        self.port = port_base + TRUTH_OFFSET
        self.sock = mcast_socket(self.port)
        self.latest = None
        self.latestAt = -1e9
        self.clock = VehicleClock()
        self.notifier = QtCore.QSocketNotifier(
            self.sock.fileno(), QtCore.QSocketNotifier.Type.Read, self)
        self.notifier.activated.connect(self._read)
        self.targets = {}                 # id -> (Target, wall time received)
        self.truthAt = {}                 # recent TRU1s by vehicle time, to pair with TGT1s
        self.relPrev = {}                 # id -> the last Target placed against a TRU1
        self.tsock = mcast_socket(port_base + TARGET_OFFSET)
        self.tnotifier = QtCore.QSocketNotifier(
            self.tsock.fileno(), QtCore.QSocketNotifier.Type.Read, self)
        self.tnotifier.activated.connect(self._read_targets)

    def _read_targets(self, *_):
        while True:
            try:
                d = self.tsock.recv(65536)
            except (BlockingIOError, OSError):
                break
            g = Target.parse(d)
            if g is not None:
                prev = self.targets.get(g.id)
                if prev is not None and prev[0].t - 10.0 < g.t <= prev[0].t:
                    continue                  # a repeat or a late one (a restore jumps back further)
                if prev is not None and 0.0 < g.t - prev[0].t < 1.0:
                    h = g.t - prev[0].t
                    g.a = (g.v - prev[0].v) / h
                    g.v_seen = (g.r - prev[0].r) / h + 0.5 * g.a * h     # at g.t, as Truth's
                    # body rate from the two attitudes: dq = conj(q0) q1
                    q0 = unit(prev[0].q)
                    dq = quat_mul(np.array([q0[0], -q0[1], -q0[2], -q0[3]]), unit(g.q))
                    if dq[0] < 0:
                        dq = -dq
                    sn = float(np.linalg.norm(dq[1:]))
                    ang = 2.0 * math.atan2(sn, float(dq[0]))
                    g.w = (dq[1:] / sn * ang / h) if sn > 1e-15 else np.zeros(3)
                self.targets[g.id] = (g, time.monotonic())

    def _relate(self, g):
        """g's pose in the Orbiter's body frame, from the TRU1 of the same
        vehicle time (yaGPC2 sends both on the same tick), and its rates
        from the previous one's.  False until that TRU1 is here."""
        if g.rel_b is not None:
            return True
        tr = getattr(self, "truthAt", {}).get(round(g.t, 6))     # (TestFeed has none)
        if tr is None:
            return False
        if not hasattr(self, "relPrev"):
            self.relPrev = {}
        Co = quat_to_matrix(unit(tr.q))
        g.rel_b = Co.T @ (g.r - tr.r)
        g.rel_q = unit(matrix_to_quat(Co.T @ quat_to_matrix(unit(g.q))))
        p = self.relPrev.get(g.id)
        if p is not None and 0.0 < g.t - p.t < 1.0:
            h = g.t - p.t
            g.rel_vb = (g.rel_b - p.rel_b) / h
            q0 = p.rel_q
            dq = quat_mul(np.array([q0[0], -q0[1], -q0[2], -q0[3]]), g.rel_q)
            if dq[0] < 0:
                dq = -dq
            sn = float(np.linalg.norm(dq[1:]))
            g.rel_w = (dq[1:] / sn * 2.0 * math.atan2(sn, float(dq[0])) / h) if sn > 1e-15 else np.zeros(3)
        self.relPrev[g.id] = g
        return True

    def _target_states(self, fs, wall):
        # Each vehicle is placed RELATIVE TO THE ORBITER as it was at the
        # same vehicle time, carried forward by the relative rates, and only
        # the Orbiter is extrapolated: whatever extrapolating the Orbiter
        # gets wrong, the other vehicle shares, so two vehicles fixed to each
        # other (docked) are fixed on the screen -- extrapolating each from
        # its own v, a and w did not hold MON1's target still docked, where
        # the Orbiter's published rates are not those of its constrained
        # pose.  A vehicle with no TRU1 of its time yet is carried on its own.
        for k, (g, at) in list(self.targets.items()):
            if wall - at > STALE_S:
                del self.targets[k]
            elif fs.ok and self._relate(g):
                dt = fs.t - g.t
                rb = g.rel_b + (g.rel_vb * dt if g.rel_vb is not None else 0.0)
                rq = g.rel_q if g.rel_w is None else quat_advance(g.rel_q, g.rel_w, dt)
                fs.targets[k] = (fs.r + fs.C @ rb, fs.C @ quat_to_matrix(unit(rq)))
            else:
                fs.targets[k] = g.at(fs.t)

    def _read(self, *_):
        while True:
            try:
                d = self.sock.recv(65536)
            except (BlockingIOError, OSError):
                break
            s = Truth.parse(d)
            if s is not None:
                wall = time.monotonic()
                prev = self.latest
                if prev is not None and s.t <= prev.t and s.t > prev.t - 10.0:
                    continue                  # a repeat or a late one (a restore jumps back further)
                self.truthAt[round(s.t, 6)] = s
                if len(self.truthAt) > 64:
                    for key in sorted(self.truthAt)[:-64]:
                        del self.truthAt[key]
                if prev is not None and 0.0 < s.t - prev.t < 1.0:
                    h = s.t - prev.t
                    s.a = (s.v - prev.v) / h
                    s.v_seen = (s.r - prev.r) / h + 0.5 * s.a * h     # at s.t
                    # Two datagrams a few hundredths of a second apart that put the vehicle far apart (the state
                    # loading at the start of a run, a restore) are a jump, not a velocity: carried forward by it
                    # (5.5e8 ft/s seen) the eye left the pad, which dropped the pad's imagery for the landing
                    # site's.  The positions' velocity differs from the packet's by metres per second at most
                    # (1.5 m/s on the pad), and no vehicle here accelerates at 100 g.
                    if float(np.linalg.norm(s.v_seen - s.v)) > 100.0:
                        s.v_seen = None
                    if float(np.linalg.norm(s.a)) > 1000.0:
                        s.a = None
                self.clock.datagram(s.t, wall)
                self.latest, self.latestAt = s, wall

    def describe(self):
        return "port %d" % self.port

    def state(self):
        wall = time.monotonic()
        t = self.clock.now(wall)
        if self.latest is None or t is None:
            return FrameState()
        fs = extrapolate(self.latest, t)
        fs.stale = wall - self.latestAt > STALE_S
        self._target_states(fs, wall)
        return fs


class TestFeed(TruthFeed):
    """No yaGPC2: a synthetic circular orbit (400 km, 51.6 deg), sent through
    the same datagram, clock and extrapolation path as the real feed.

    mode 'lvlh': nose along the velocity, belly to the Earth.
    mode 'baydown': nose along the velocity, payload bay to the Earth (the
    overhead windows look straight down).
    mode (ra, dec): inertial hold, nose at that J2000 direction (deg) and
    the top of the forward view toward the celestial north pole.
    mode 'sun', 'moon', 'venus', ...: the same, at that body's direction from
    the Earth's centre at the start.
    mode ('hover', lat, lon, alt_m, heading, pitch): fixed over the ground (on
    PASS's ellipsoid, degrees and metres), nose at that heading and pitch, wings
    level: for looking at a landing site.
    mode 'vbar': the final approach to the ISS on the +V-bar, as STS-134
    docked: the ISS (TGT1, synthetic) target_range metres behind along the
    velocity, in its +XVV Z-nadir attitude; the Orbiter ahead of it with its
    payload bay (-Z) toward it and its nose up, so the overhead windows look
    at PMA-2.  With approach_from, it starts that far off and closes as the
    Shuttle's approaches did, range rate = range / 1000 per second (the
    corridor's rule of thumb; 1 m/s at 1 km), to target_range, and holds
    there: station-keeping.  A demonstration, not the flight software's
    rendezvous.
    mode 'flyaround': the Orbiter circling the ISS in the orbit's plane at
    target_range metres, from the +V-bar up over the top and round, one lap
    in lap_s seconds, its payload bay (-Z) toward the station all the way,
    as the Shuttle's fly-arounds after undocking were flown.  Scripted, as
    'vbar' is."""
    PERIOD_S = 0.05
    APPROACH_TAU_S = 1000.0

    def __init__(self, mode, rate=1.0, unix0=None, ephemeris=None, alt_km=400.0, lon=None,
                 target_range=100.0, target_id=ISS_NORAD, approach_from=None, lap_s=5400.0,
                 phase_deg=0.0):
        QtCore.QObject.__init__(self)
        self.targets = {}
        self.target_range = target_range
        self.sight = 'up'                   # the view whose sight line the target is on
        self.offset = (0.0, 0.0)            # m off it, that view's right and up
        self.approach_from = approach_from
        self.lap_s = lap_s
        self.phase_deg = phase_deg
        self.target_id = target_id
        self.unix0 = time.time() if unix0 is None else unix0
        if isinstance(mode, str) and mode not in ('lvlh', 'baydown', 'hover', 'vbar', 'flyaround'):
            d = unit(ephemeris.at(self.unix0).pos[mode])
            mode = (math.degrees(math.atan2(d[1], d[0])) % 360.0,
                    math.degrees(math.asin(d[2])))
        self.mode = mode
        self.rate = rate
        self.latest = None
        self.latestAt = -1e9
        self.clock = VehicleClock()
        self.R = 6378137.0 + alt_km * 1e3
        self.n = math.sqrt(MU_EARTH / self.R ** 3)
        self.inc = 51.6 * D2R
        self.raan = 0.0
        if lon is not None:            # start over that longitude (on the equator)
            x = gmst_matrix(self.unix0) @ np.array([1.0, 0.0, 0.0])
            self.raan = lon * D2R - math.atan2(x[1], x[0])
        self.t = 0.0
        # The test's time runs with the wall clock (times the rate), not a
        # step per timer firing: at --test-rate 10 the timer is due every
        # 5 ms, and drawing delays it, so stepping made the time run at 1x to
        # 60x by turns -- a fly-around that jerked.
        self.wall0 = time.monotonic()
        self.timer = QtCore.QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._send)
        self.timer.start(max(10, int(round(1000 * self.PERIOD_S / rate))))
        self._send()

    def describe(self):
        return "test orbit"

    def _flyaround_dir(self, t, r, v):
        """The direction from the crew to the vehicle: the Orbiter on a circle
        round it in the orbit's plane, starting ahead on the +V-bar and going
        up over the top."""
        z = -unit(r)
        x = np.cross(unit(np.cross(v, r)), z)
        th = 2.0 * math.pi / self.lap_s * t + math.radians(self.phase_deg)
        return -(math.cos(th) * x + math.sin(th) * z)

    def _target_at(self, t):
        """The vehicle's place (M50, m) at test time t: on the overhead
        view's sight line from the forward crew station (14.7 m ahead of the
        centre of mass and 2.4 m above it -- from which aiming at it missed
        a vehicle 25 m off by 30 deg), at the approach's range or the
        fly-around's."""
        r, v = self._orbit(t)
        C = self._attitude(t)
        sv = VIEWS[self.sight]
        eye = r + C @ np.asarray(sv['eye'], float)
        if self.mode == 'flyaround':
            return eye + self.target_range * self._flyaround_dir(t, r, v)
        los = unit(C @ np.asarray(sv['fwd'], float))
        B = view_basis(sv)                  # camera -> body: right, up, line of sight
        eye = eye + C @ (B[:, 0] * self.offset[0] + B[:, 1] * self.offset[1])
        aim = np.zeros(3)
        if self.target_id == ISS_NORAD:     # the docking port, not the middle
            z = -unit(r)
            y = unit(np.cross(v, r))
            aim = np.column_stack([np.cross(y, z), y, z]) @ np.asarray(ISS_PMA2)
        return eye + self._range(t)[0] * los - aim

    def _range(self, t):
        """The target's distance (m) and its rate (m/s) at test time t."""
        hold = self.target_range
        if not self.approach_from or self.approach_from <= hold:
            return hold, 0.0
        r = self.approach_from * math.exp(-t / self.APPROACH_TAU_S)
        return (r, -r / self.APPROACH_TAU_S) if r > hold else (hold, 0.0)

    def _orbit(self, t):
        if isinstance(self.mode, tuple) and self.mode[0] == 'hover':
            r, _, m = self._hover(t)
            w = np.array([0.0, 0.0, 7.2921159e-5])
            return m.T @ r, m.T @ np.cross(w, r)
        u = self.n * t
        cO, sO, ci, si = math.cos(self.raan), math.sin(self.raan), math.cos(self.inc), math.sin(self.inc)
        P = np.array([cO, sO, 0.0])
        Q = np.array([-sO * ci, cO * ci, si])
        r = self.R * (math.cos(u) * P + math.sin(u) * Q)
        v = self.R * self.n * (-math.sin(u) * P + math.cos(u) * Q)
        return r, v

    def _hover(self, t):
        """Earth-fixed position and body axes, and the M50 -> Earth-fixed matrix."""
        _, lat, lon, alt, hdg, pitch = self.mode
        e2 = 1.0 - (EARTH_B / EARTH_A) ** 2
        la, lo = math.radians(lat), math.radians(lon)
        Nr = EARTH_A / math.sqrt(1.0 - e2 * math.sin(la) ** 2)
        r = np.array([(Nr + alt) * math.cos(la) * math.cos(lo), (Nr + alt) * math.cos(la) * math.sin(lo),
                      (Nr * (1.0 - e2) + alt) * math.sin(la)])
        east = np.array([-math.sin(lo), math.cos(lo), 0.0])
        north = np.array([-math.sin(la) * math.cos(lo), -math.sin(la) * math.sin(lo), math.cos(la)])
        up = np.cross(east, north)
        h, p = math.radians(hdg), math.radians(pitch)
        fwd = math.cos(h) * north + math.sin(h) * east
        x = math.cos(p) * fwd + math.sin(p) * up
        y = math.cos(h) * east - math.sin(h) * north
        return r, np.column_stack([x, y, np.cross(x, y)]), gmst_matrix(self.unix0 + t)

    def _attitude(self, t):
        if isinstance(self.mode, tuple) and self.mode[0] == 'hover':
            r, axes, m = self._hover(t)
            return m.T @ axes
        if self.mode == 'flyaround':        # the overhead view's sight line at it, nose out of plane
            r, v = self._orbit(t)
            y = unit(np.cross(v, r))
            d = self._flyaround_dir(t, r, v)
            los = np.asarray(VIEWS['up']['fwd'], float)
            los = los / np.linalg.norm(los)
            e2b = unit(np.array([1.0, 0.0, 0.0]) - los[0] * los)
            e2i = unit(y - np.dot(y, d) * d)
            B = np.column_stack([los, e2b, np.cross(los, e2b)])
            I = np.column_stack([d, e2i, np.cross(d, e2i)])
            return I @ B.T
        if self.mode in ('lvlh', 'baydown', 'vbar'):
            r, v = self._orbit(t)
            z = -unit(r)
            y = unit(np.cross(v, r))
            if self.mode == 'baydown':
                z, y = -z, -y
            if self.mode == 'vbar':          # -Z (bay) aft along -V, nose up
                x_l = np.cross(y, z)
                return np.column_stack([-z, y, x_l])
            return np.column_stack([np.cross(y, z), y, z])
        ra, dec = self.mode
        j = np.array([math.cos(dec * D2R) * math.cos(ra * D2R),
                      math.cos(dec * D2R) * math.sin(ra * D2R),
                      math.sin(dec * D2R)])
        x = unit(J2000_TO_M50 @ j)
        north = J2000_TO_M50 @ np.array([0.0, 0.0, 1.0])
        z = -unit(north - np.dot(north, x) * x)
        return np.column_stack([x, np.cross(z, x), z])

    def _send(self):
        t = self.t = (time.monotonic() - self.wall0) * self.rate
        r, v = self._orbit(t)
        C = self._attitude(t)
        h = 1e-3
        dC = (self._attitude(t + h) - self._attitude(t - h)) / (2 * h)
        W = C.T @ dC                                   # skew(w), body rates
        w = np.array([W[2, 1], W[0, 2], W[1, 0]])
        m50_to_ef = gmst_matrix(self.unix0 + t)
        vals = ([t, t] + list(matrix_to_quat(C)) + list(w) + list(r) + list(v)
                + [0.0, 0.0, self.unix0 + t] + list(m50_to_ef.ravel()))
        s = Truth.parse(b"TRU1" + struct.pack(">27d", *vals))
        wall = time.monotonic()
        self.clock.datagram(s.t, wall)
        self.latest, self.latestAt = s, wall
        if self.mode in ('vbar', 'flyaround'):
            z = -unit(r)
            y = unit(np.cross(v, r))
            x = np.cross(y, z)
            lvlh = np.column_stack([x, y, z])          # the ISS: +XVV, Z nadir
            p = self._target_at(t)
            pv_ = (self._target_at(t + h) - self._target_at(t - h)) / (2 * h)
            g = Target.parse(b"TGT1" + struct.pack(
                ">12d", t, self.target_id, *p, *pv_, *matrix_to_quat(lvlh)))
            self.targets[g.id] = (g, wall)


# --------------------------------------------------------------------------
# The Sun, Moon and planets: JPL DE440s through Skyfield, geocentric J2000
# (ICRF), apparent from the Earth's centre (light time).  Refreshed every
# REFRESH_S of vehicle time and carried between refreshes by their velocities;
# each frame then takes them to the Orbiter (the Moon's parallax from LEO is up
# to a degree).

R_SUN = 6.957e8
R_MOON = 1.7374e6
R_EARTH = 6378137.0

# Ron's colours (PortviewThoughts.md), sRGB.
PLANETS = (('venus', 'venus', 0xFAF6E8), ('mars', 'mars barycenter', 0xD47A4A),
           ('jupiter', 'jupiter barycenter', 0xE3D5C1),
           ('saturn', 'saturn barycenter', 0xEADAA2))


def srgb_hex_to_linear(h):
    c = np.array([(h >> 16) & 255, (h >> 8) & 255, h & 255]) / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


class SkyBodies(object):
    """Geocentric J2000 positions (m) of the Sun, Moon and planets, and the
    planets' magnitudes, at a Unix time."""
    __slots__ = ('pos', 'mag')


class Ephemeris(object):
    REFRESH_S = 1.0

    def __init__(self, path):
        from skyfield.api import load
        from skyfield.magnitudelib import planetary_magnitude
        self._mag = planetary_magnitude
        self.ts = load.timescale(builtin=True)
        self.eph = load(path)
        self.earth = self.eph['earth']
        self.names = [('sun', 'sun'), ('moon', 'moon')] + [(n, b) for n, b, _ in PLANETS]
        self.t0 = None

    def _refresh(self, unix):
        t = self.ts.utc(1970, 1, 1, 0, 0, unix)
        e = self.earth.at(t)
        self.p0, self.v0, self.mag = {}, {}, {}
        for name, body in self.names:
            a = e.observe(self.eph[body])
            self.p0[name] = np.array(a.position.m)
            self.v0[name] = np.array(a.velocity.m_per_s)
            if name not in ('sun', 'moon'):
                self.mag[name] = float(self._mag(a))
        self.t0 = unix

    def at(self, unix):
        if self.t0 is None or abs(unix - self.t0) > self.REFRESH_S:
            self._refresh(unix)
        dt = unix - self.t0
        b = SkyBodies()
        b.pos = {n: self.p0[n] + self.v0[n] * dt for n in self.p0}
        b.mag = self.mag
        return b


# --------------------------------------------------------------------------
# GL resources shared by every view (one share group:
# Qt.ApplicationAttribute.AA_ShareOpenGLContexts).  Programs, textures and
# buffers are shared; vertex arrays and framebuffers are per view.

FULLSCREEN_VS = """
#version 410 core
out vec2 vNdc;
void main() {
    vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
    vNdc = p * 2.0 - 1.0;
    gl_Position = vec4(vNdc, 0.0, 1.0);
}
"""

# The Milky Way's diffuse light, in linear radiance, into the view's
# floating-point buffer.
MILKYWAY_FS = """
#version 410 core
in vec2 vNdc;
out vec4 fragColor;
uniform sampler2D uMap;
uniform mat3 uCamToJ2k;     // camera (right, up, line of sight) -> J2000
uniform vec2 uTan;          // tan of the half fields of view
uniform float uGain;
const float PI = 3.14159265358979;
void main() {
    vec3 d = normalize(uCamToJ2k * vec3(vNdc * uTan, 1.0));
    float ra = atan(d.y, d.x);
    float dec = asin(clamp(d.z, -1.0, 1.0));
    vec2 uv = vec2(0.5 - ra / (2.0 * PI), 0.5 - dec / PI);
    // Gradients taken across the RA = 12h seam would pick the smallest mip
    // level for one column of pixels; unwrap them.
    vec2 gx = dFdx(uv), gy = dFdy(uv);
    gx.x -= round(gx.x);
    gy.x -= round(gy.x);
    fragColor = vec4(textureGrad(uMap, uv, gx, gy).rgb * uGain, 1.0);
}
"""

# Stars as points.  A star of magnitude uMagRef (at the current exposure)
# just fills its core pixel; fainter ones are dimmer, brighter ones grow, as
# the eye and a camera see them.
STARS_VS = """
#version 410 core
in vec3 aDir;               // J2000 unit vector
in float aMag;
in vec3 aCol;               // linear colour, luminance ~1
uniform mat3 uJ2kToCam;
uniform vec2 uTan;
uniform float uMagRef;
uniform float uCore;        // core radius, physical pixels
uniform float uFlux;        // a star's light kept as its core is tightened (--star-core)
uniform float uCut;         // relative brightness below which a star is skipped
uniform float uMaxPx;       // the largest a point may grow to (its glare), physical pixels across
uniform float uGrowExp, uGrowMax;   // how a point grows with its brightness: L^exp, to at most this many cores across
out vec3 vCol;
void main() {
    vec3 d = uJ2kToCam * aDir;
    float L = pow(10.0, -0.4 * (aMag - uMagRef));
    if (d.z <= 0.0 || L < uCut) {
        gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
        gl_PointSize = 0.0;
        return;
    }
    gl_Position = vec4(d.xy / d.z / uTan, 0.0, 1.0);
    float grow = clamp(pow(L, uGrowExp), 1.0, uGrowMax);   // Sirius ~2, Venus ~3: points, not disks
    float sz = max(min(2.0 * uCore * grow + 2.0, uMaxPx), 2.0 * uCore + 2.0);
    float g = (sz - 2.0) / (2.0 * uCore);       // the growth it was allowed: the light stays the same
    gl_PointSize = sz;
    vCol = aCol * uFlux * L / (g * g);
}
"""

STARS_FS = """
#version 410 core
in vec3 vCol;
out vec4 fragColor;
void main() {
    vec2 q = gl_PointCoord * 2.0 - 1.0;
    float r2 = dot(q, q);
    if (r2 > 1.0) discard;
    fragColor = vec4(vCol * exp(-3.0 * r2), 1.0);
}
"""

# The view's buffer to the screen: clip (keeping the hue) and encode sRGB.
PRESENT_FS = """
#version 410 core
out vec4 fragColor;
uniform sampler2D uHdr, uEarth, uEarthTrans;
uniform ivec2 uOffset;              // the view's corner in the window (inside its frame)
uniform int uCctv;                  // 1: the aft monitor's camera picture (see CCTV)
uniform float uCctvGain;            // the camera's automatic light compensation (CCTV_ALC): 1 = none
uniform ivec2 uSize;                // the view, device px
vec3 toSrgb(vec3 c) {
    c = max(c, 0.0);
    c /= max(1.0, max(c.r, max(c.g, c.b)));    // saturate keeping the hue
    return mix(12.92 * c, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055,
               step(0.0031308, c));
}
vec3 scene(ivec2 p) {               // the linear picture at a pixel (as main's below)
    p = clamp(p, ivec2(0), uSize - 1);
    vec3 front = texelFetch(uEarth, p, 0).rgb;
    float sky = dot(front, vec3(0.2126, 0.7152, 0.0722));
    return texelFetch(uHdr, p, 0).rgb * texelFetch(uEarthTrans, p, 0).rgb
           * exp(-sky / 0.002) + front;
}
vec3 cctv(ivec2 p) {
    // ~330 TV lines across a 4:3 picture's height: a five-tap horizontal
    // blur a little under a 640-pixel line's pixel wide; a touch vertically.
    float s = max(1.0, float(uSize.x) / 640.0);
    vec3 c = vec3(0.0);
    float wt[5] = float[](1.0, 4.0, 6.0, 4.0, 1.0);
    for (int i = -2; i <= 2; i++)
        c += wt[i + 2] * scene(p + ivec2(int(round(float(i) * s * 0.6)), 0));
    c /= 16.0;
    c = mix(c, 0.5 * (scene(p + ivec2(0, 1)) + scene(p - ivec2(0, 1))), 0.15);
    c *= uCctvGain;
    vec3 o = toSrgb(c);
    // GAM BLK STR ON: the shadows lifted by a gamma-2 curve, fading out by
    // mid-grey (SCOM p163).
    o = mix(o, sqrt(o), 0.6 * (1.0 - smoothstep(0.0, 0.5, o)));
    // NTSC colour: a little less saturated.
    float y = dot(o, vec3(0.299, 0.587, 0.114));
    o = mix(vec3(y), o, 0.88);
    // ~480 visible lines: a faint line structure where the screen has the
    // pixels to show it (two or more a line).
    float per = float(uSize.y) / 480.0;
    if (per >= 2.0)
        o *= 0.93 + 0.07 * cos(6.2831853 * float(p.y) / per);
    return o;
}
void main() {
    ivec2 p = ivec2(gl_FragCoord.xy) - uOffset;
    if (uCctv == 1) {
        fragColor = vec4(cctv(p), 1.0);
        return;
    }
    vec4 fr = texelFetch(uEarth, p, 0);
    vec3 front = fr.rgb;
    // A star or the Milky Way can't show through a daylit sky: the air's own
    // light, many thousands of times brighter, masks it.  Fade what lies
    // behind as that pixel's sky brightens (twilight about half way); the
    // same in every view, and nothing at all in space or a night sky.
    float sky = dot(front, vec3(0.2126, 0.7152, 0.0722));
    vec3 c = texelFetch(uHdr, p, 0).rgb * texelFetch(uEarthTrans, p, 0).rgb
           * exp(-sky / 0.002) + front;
    // The screen has 8 bits a channel: a sky whose colour changes a level
    // every few degrees shows rings at each step.  Dither it away with about
    // a level of triangular noise, fixed to the pixel so it doesn't crawl.
    uint h = uint(p.x) * 1973u + uint(p.y) * 9277u + 26699u;     // PCG hash
    h = h * 747796405u + 2891336453u;
    h = ((h >> ((h >> 28u) + 4u)) ^ h) * 277803737u;
    h ^= h >> 22u;
    float n1 = float(h & 0xffffu) / 65535.0, n2 = float(h >> 16u) / 65535.0;
    vec3 o = toSrgb(c);
    // Only on the sky and the Earth: not on a vehicle (alpha is the part of
    // the pixel no vehicle covers), whose fine detail needs no help.
    o += (n1 + n2 - 1.0) / 255.0 * step(0.5 / 255.0, max(o.r, max(o.g, o.b)))   // black stays black
       * clamp(fr.a, 0.0, 1.0);
    fragColor = vec4(o, 1.0);
}
"""


def compile_program(vs, fs, gs=None):
    def sh(kind, src):
        s = GL.glCreateShader(kind)
        GL.glShaderSource(s, src)
        GL.glCompileShader(s)
        if not GL.glGetShaderiv(s, GL.GL_COMPILE_STATUS):
            raise RuntimeError(GL.glGetShaderInfoLog(s).decode())
        return s
    p = GL.glCreateProgram()
    stages = [sh(GL.GL_VERTEX_SHADER, vs), sh(GL.GL_FRAGMENT_SHADER, fs)]
    if gs is not None:
        stages.append(sh(GL.GL_GEOMETRY_SHADER, gs))
    for s in stages:
        GL.glAttachShader(p, s)
    GL.glLinkProgram(p)
    if not GL.glGetProgramiv(p, GL.GL_LINK_STATUS):
        raise RuntimeError(GL.glGetProgramInfoLog(p).decode())
    return p


def uniforms(prog, *names):
    return {n: GL.glGetUniformLocation(prog, n) for n in names}


def make_float_texture(rgb):
    """An (H, W, 3) float16 map, mipmapped, in a compact float format."""
    h, w, _ = rgb.shape
    tid = GL.glGenTextures(1)
    GL.glBindTexture(GL.GL_TEXTURE_2D, tid)
    GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
    GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_R11F_G11F_B10F, w, h, 0,
                    GL.GL_RGB, GL.GL_HALF_FLOAT, np.ascontiguousarray(rgb))
    GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 4)          # Qt's default, for its text
    GL.glGenerateMipmap(GL.GL_TEXTURE_2D)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER,
                       GL.GL_LINEAR_MIPMAP_LINEAR)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_REPEAT)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)
    try:
        GL.glTexParameterf(GL.GL_TEXTURE_2D, 0x84FE,       # MAX_ANISOTROPY
                           min(8.0, GL.glGetFloatv(0x84FF)))
    except GL.GLError:
        pass
    return tid


def make_srgb_texture(rgb):
    """An (H, W, 3) uint8 sRGB image, mipmapped, decoded to linear on sampling."""
    h, w, _ = rgb.shape
    tid = GL.glGenTextures(1)
    GL.glBindTexture(GL.GL_TEXTURE_2D, tid)
    GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
    GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_SRGB8, w, h, 0, GL.GL_RGB,
                    GL.GL_UNSIGNED_BYTE, np.ascontiguousarray(rgb))
    GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 4)          # Qt's default, for its text
    GL.glGenerateMipmap(GL.GL_TEXTURE_2D)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER,
                       GL.GL_LINEAR_MIPMAP_LINEAR)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
    for wrap in (GL.GL_TEXTURE_WRAP_S, GL.GL_TEXTURE_WRAP_T):
        GL.glTexParameteri(GL.GL_TEXTURE_2D, wrap, GL.GL_CLAMP_TO_EDGE)
    try:                                 # thin panel lines seen at a slant: "crawling ants"
        GL.glTexParameterf(GL.GL_TEXTURE_2D, 0x84FE, min(8.0, GL.glGetFloatv(0x84FF)))
    except GL.GLError:
        pass
    return tid


def load_rgb(path):
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    return np.asarray(Image.open(path).convert('RGB'))


# Texture memory.  'full': the Earth's maps uncompressed at full size (about
# 1.2 GB of textures in all).  'reduced', for GPUs with under REDUCED_BELOW of
# their own memory (a 2 GB card thrashes with four views): the large maps at
# half size and DXT1-compressed, the Milky Way at half size (about 0.5 GB).
# Unified-memory GPUs (Apple, Intel) report nothing and get 'full'.
TEXTURES = {'mode': 'full'}
TERRAIN = {'on': True}                  # the ground's heights near a site (--terrain)
THIN = {'gain': 0.2}                  # the brightness a hair-thin triangle keeps (--thin-gain)
STAR_CORE = {'f': 1.0, 'gain': 1.0}     # the stars' core radius, in pixels (--star-core), and their brightness (--star-gain)
MSAA = {'samples': 4}                   # the Earth-and-vehicles pass's samples a pixel (--msaa)
REDUCED_BELOW_KB = 3 * 1024 * 1024
# 'full' takes about 1.4 GB of textures: two 16384 x 8192 Earth maps
# (530 MB each, mipmapped), the site rings and the Milky Way.
FULL_NEEDS_FREE_KB = 1600 * 1024


BM500_QUARTER_PX = 10800


def bm500_unusable(exts, largest):
    """Why this GL cannot show the 500 m Blue Marble (BC1 quarters of 10800 pixels), or None.  One test for portview and for
    portview.py --setup, which asks it (--gl-probe) before downloading or converting any month."""
    if "GL_EXT_texture_compression_s3tc" not in exts:
        return "this GL has no S3TC (BC1) compressed textures"
    if largest < BM500_QUARTER_PX:
        return "this GL's largest texture is %d pixels, under the %d the tiles need" % (largest, BM500_QUARTER_PX)
    return None


def gl_probe():
    """portview.py --gl-probe [--json]: make the same kind of GL context portview draws with, off screen, and say whether the
    500 m Blue Marble months are worth installing on this computer.  --json (what --setup reads): one line, {"ok": true,
    "renderer": ..., "version": ..., "bm500": null or why not, "bm500Note": null or a caution}, or {"ok": false, "why": ...}."""
    import json
    as_json = "--json" in sys.argv[1:]

    def report(d):
        if as_json:
            print(json.dumps(d))
            return
        if not d["ok"]:
            print("portview --gl-probe: could not open an OpenGL 4.1 context here (%s).\n"
                  "Run this from the desktop session where portview itself will run; portview needs that context to draw at all."
                  % d["why"])
            return
        print("Graphics: %s, OpenGL %s; largest texture %d pixels; S3TC (BC1) textures %s."
              % (d["renderer"], d["version"], d["maxTexture"], "yes" if d["s3tc"] else "no"))
        if d["bm500"]:
            print("The 500 m Blue Marble: NOT usable on this computer (%s).\n"
                  "Do not download or install the portview-bm500-MM.7z months here: portview would never show them, and converting\n"
                  "them would take time and about 2.4 GB of disk a month for nothing.  portview shows the Earth with the ordinary\n"
                  "Blue Marble instead (portview-optional.7z)." % d["bm500"])
        elif d.get("bm500Note"):
            print("The 500 m Blue Marble: this card can show it, but %s." % d["bm500Note"])
        else:
            print("The 500 m Blue Marble: usable on this computer.  It is worth installing the months of the missions you fly\n"
                  "(May for STS-134, January for STS-81): about 350 MB to download and 2.4 GB of disk each once converted, which\n"
                  "portview.py --setup does (a few minutes a month on a desktop, up to half an hour on a small computer).")
    try:
        fmt = QtGui.QSurfaceFormat()
        fmt.setVersion(4, 1)
        fmt.setProfile(QtGui.QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        QtGui.QSurfaceFormat.setDefaultFormat(fmt)
        app = QtGui.QGuiApplication(sys.argv[:1])
        surface = QtGui.QOffscreenSurface()
        surface.setFormat(fmt)
        surface.create()
        ctx = QtGui.QOpenGLContext()
        ctx.setFormat(fmt)
        if not ctx.create() or not ctx.makeCurrent(surface):
            report({"ok": False, "why": "no OpenGL 4.1 context could be made"})
            return 1
        exts = {GL.glGetStringi(GL.GL_EXTENSIONS, i).decode() for i in range(GL.glGetIntegerv(GL.GL_NUM_EXTENSIONS))}
        largest = int(GL.glGetIntegerv(GL.GL_MAX_TEXTURE_SIZE))
        kb, _ = gpu_memory_kb()
        note = None
        if kb is not None and 0 < kb < REDUCED_BELOW_KB and os.environ.get("NSTS_PORTVIEW_BM500") != "on":   # not a nonsense figure
            note = ("with only %.1f GB of graphics memory portview uses its reduced textures and leaves the 500 m tiles off "
                    "(NSTS_PORTVIEW_BM500=on turns them on, at the risk of a slow picture); installing them is probably not "
                    "worthwhile" % (kb / 1048576.0))
        report({"ok": True, "renderer": GL.glGetString(GL.GL_RENDERER).decode(errors="replace"),
                "version": GL.glGetString(GL.GL_VERSION).decode(errors="replace"),
                "maxTexture": largest, "s3tc": "GL_EXT_texture_compression_s3tc" in exts,
                "bm500": bm500_unusable(exts, largest), "bm500Note": note})
        ctx.doneCurrent()
        del app
        return 0
    except Exception as e:
        report({"ok": False, "why": "%s: %s" % (type(e).__name__, e)})
        return 1


def gpu_memory_kb():
    """The GPU's memory, kB, where the driver says (NVIDIA, AMD): (total,
    free now), either None if not said; (None, None) for shared memory.
    The total alone chose 'full' or 'reduced' until a 2 GB NVS 510 with
    1.4 GB already in use failed its uploads in silence (2026-10-10)."""
    try:
        exts = {GL.glGetStringi(GL.GL_EXTENSIONS, i).decode()
                for i in range(GL.glGetIntegerv(GL.GL_NUM_EXTENSIONS))}
        if 'GL_NVX_gpu_memory_info' in exts:
            return (int(GL.glGetIntegerv(0x9048)),     # TOTAL_AVAILABLE_MEMORY_NVX
                    int(GL.glGetIntegerv(0x9049)))     # CURRENT_AVAILABLE_VIDMEM_NVX
        if 'GL_ATI_meminfo' in exts:
            return None, int(np.asarray(GL.glGetIntegerv(0x87FC)).ravel()[0])   # TEXTURE_FREE_MEMORY
    except GL.GLError:
        pass
    return None, None


GL_ERROR_NAMES = {0x0500: "GL_INVALID_ENUM", 0x0501: "GL_INVALID_VALUE", 0x0502: "GL_INVALID_OPERATION",
                  0x0505: "GL_OUT_OF_MEMORY", 0x0506: "GL_INVALID_FRAMEBUFFER_OPERATION"}


def gl_errors():
    """Every GL error pending (glGetError until none), as names."""
    out = []
    for _ in range(16):
        e = GL.glGetError()
        if e == GL.GL_NO_ERROR:
            break
        out.append(GL_ERROR_NAMES.get(int(e), "0x%04X" % int(e)))
    return out


GL_LIMITS = {'max_tex': None}           # GL_MAX_TEXTURE_SIZE, read once in the GL thread (0: unknown)


def max_texture_size():
    """The largest texture side the GPU takes, px (0 if it would not say).  16384 on a desktop GPU; 4096 on a
    Raspberry Pi 5, which refuses (GL_INVALID_VALUE) every 8192 and 16384 px map.  Needs a current context."""
    if GL_LIMITS['max_tex'] is None:
        try:
            GL_LIMITS['max_tex'] = int(np.asarray(GL.glGetIntegerv(GL.GL_MAX_TEXTURE_SIZE)).ravel()[0])
        except (GL.GLError, TypeError, ValueError):
            GL_LIMITS['max_tex'] = 0
        gl_errors()
    return GL_LIMITS['max_tex']


def half_image(img):
    """img at half size, its own type kept.  8-bit images are summed in 16 bits, not converted to float: a
    16384 x 8192 Blue Marble as float32 is 1.6 GB, too much for a 4 GB Pi."""
    if img.dtype != np.uint8:
        return halve(img).astype(img.dtype)
    h, w = img.shape[0] // 2 * 2, img.shape[1] // 2 * 2
    a = img[:h, :w]
    s = a[0::2, 0::2].astype(np.uint16)
    s += a[1::2, 0::2]
    s += a[0::2, 1::2]
    s += a[1::2, 1::2]
    s += 2                                         # rounds, as clip(halve(img) + 0.5) did
    s >>= 2
    return s.astype(np.uint8)


def upload(what, make, img, *a, **kw):
    """make(img, ...), a texture, checked: a failed upload or mipmap pass
    (out of memory, or a driver refusing to compress on upload) used to leave
    an incomplete texture that sampled black -- the Earth's mask with no
    imagery in it, and nothing said.  Now it is said, loudly, and tried again:
    without on-upload compression if the failure was not for memory, else at
    half size, down to 1/8.  An image larger than the GPU's largest texture is
    halved to fit first, with one line said, rather than failing and being
    retried (which also turned off on-upload compression for every texture)."""
    gl_errors()                                    # not ours: clear them
    lim, fit, w0, h0 = max_texture_size(), 1, img.shape[1], img.shape[0]
    while lim and max(img.shape[:2]) > lim:
        img = half_image(img)
        fit *= 2
    if fit > 1:
        print("portview: %s %dx%d is larger than this GPU's largest texture (%d px): uploading it at 1/%d size" % (
            what, w0, h0, lim, fit), file=sys.stderr, flush=True)
    scale = 1
    for _ in range(5):
        tid, why = None, None
        try:
            tid = make(img, *a, **kw)
            errs = gl_errors()
            if errs:
                why = ", ".join(errs)
        except GL.GLError as e:
            why = GL_ERROR_NAMES.get(int(getattr(e, 'err', 0) or 0), "GLError %s" % getattr(e, 'err', '?'))
            gl_errors()
        if why is None:
            if scale > 1:
                print("portview: %s uploaded at 1/%d size" % (what, scale * fit), file=sys.stderr, flush=True)
            return tid
        if tid is not None:
            GL.glDeleteTextures(1, [tid])
        if "OUT_OF_MEMORY" not in why and not TEXTURES.get('nocompress'):
            next_try = "trying again without on-upload compression (from here on)"
            TEXTURES['nocompress'] = True
        elif scale < 8:
            next_try = "trying half size"
        else:
            next_try = "giving up: it will draw black (a 1 x 1 black texture in its place)"
        print("portview: TEXTURE UPLOAD FAILED: %s %dx%d (%s); %s" % (
            what, img.shape[1], img.shape[0], why, next_try), file=sys.stderr, flush=True)
        if next_try.startswith("giving up"):
            return black_texture()
        if next_try == "trying half size":
            img = half_image(img)
            scale *= 2
    return black_texture()


def black_texture():
    """A 1 x 1 black texture: what a texture that could not be uploaded
    becomes, so that every draw path still binds a real id."""
    tid = GL.glGenTextures(1)
    GL.glBindTexture(GL.GL_TEXTURE_2D, tid)
    GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA8, 1, 1, 0, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE,
                    np.zeros(4, np.uint8))
    for p, v in ((GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST), (GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)):
        GL.glTexParameteri(GL.GL_TEXTURE_2D, p, v)
    return tid


def halve(a):
    """An image at half size (2 x 2 box average), any channels and type."""
    h, w = a.shape[0] // 2 * 2, a.shape[1] // 2 * 2
    a = a[:h, :w].astype(np.float32)
    b = 0.25 * (a[0::2, 0::2] + a[1::2, 0::2] + a[0::2, 1::2] + a[1::2, 1::2])
    return b


def make_earth_texture(rgb):
    """A large sRGB map of the Earth, mipmapped, wrapping east-west.  Not
    compressed: DXT1's 4x4 blocks show as squares when the map is magnified
    (low over the ground), and the memory (530 MB for 16384 x 8192) is there --
    unless TEXTURES says 'reduced'."""
    reduced = TEXTURES['mode'] == 'reduced'
    if reduced:
        rgb = np.clip(halve(rgb) + 0.5, 0, 255).astype(np.uint8)
    h, w, _ = rgb.shape
    tid = GL.glGenTextures(1)
    GL.glBindTexture(GL.GL_TEXTURE_2D, tid)
    GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
    GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, 0x8C4C if reduced and not TEXTURES.get('nocompress')
                    else GL.GL_SRGB8,                                       # DXT1 sRGB
                    w, h, 0, GL.GL_RGB, GL.GL_UNSIGNED_BYTE, np.ascontiguousarray(rgb))
    GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 4)
    GL.glGenerateMipmap(GL.GL_TEXTURE_2D)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR_MIPMAP_LINEAR)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_REPEAT)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)
    try:
        GL.glTexParameterf(GL.GL_TEXTURE_2D, 0x84FE, min(8.0, GL.glGetFloatv(0x84FF)))
    except GL.GLError:
        pass
    return tid


FLAT_LAND = (92, 104, 70)               # the flat Earth, where there is no Blue Marble: sRGB of a middling land
FLAT_WATER = (10, 30, 66)               # and of the sea


def flat_earth():
    """The Earth in two colours, from the land and water mask (255 water): 4096 x 2048, the mask's edges
    softened by its own anti-aliasing and the halving."""
    m = halve(load_gray(WATERMASK).astype(np.float32))
    w = (m / 255.0)[..., None]
    land = np.array(FLAT_LAND, np.float32)
    sea = np.array(FLAT_WATER, np.float32)
    return np.clip(land + (sea - land) * w + 0.5, 0, 255).astype(np.uint8)


def load_gray(path):
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    return np.asarray(Image.open(path).convert('L'))


def make_mask_array(layers):
    """One-channel 0-255 pictures of one size as the layers of an array texture, mipmapped, filtered (the near and far night-lights pictures)."""
    n, h, w = layers.shape
    tid = GL.glGenTextures(1)
    GL.glBindTexture(GL.GL_TEXTURE_2D_ARRAY, tid)
    GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
    GL.glTexImage3D(GL.GL_TEXTURE_2D_ARRAY, 0, GL.GL_R8, w, h, n, 0, GL.GL_RED, GL.GL_UNSIGNED_BYTE, np.ascontiguousarray(layers))
    GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 4)
    GL.glGenerateMipmap(GL.GL_TEXTURE_2D_ARRAY)
    GL.glTexParameteri(GL.GL_TEXTURE_2D_ARRAY, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR_MIPMAP_LINEAR)
    GL.glTexParameteri(GL.GL_TEXTURE_2D_ARRAY, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
    GL.glTexParameteri(GL.GL_TEXTURE_2D_ARRAY, GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE)
    GL.glTexParameteri(GL.GL_TEXTURE_2D_ARRAY, GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)
    return tid


def make_mask_texture(a):
    """A one-channel 0-255 map, mipmapped, filtered."""
    h, w = a.shape
    tid = GL.glGenTextures(1)
    GL.glBindTexture(GL.GL_TEXTURE_2D, tid)
    GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
    GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_R8, w, h, 0, GL.GL_RED, GL.GL_UNSIGNED_BYTE,
                    np.ascontiguousarray(a))
    GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 4)
    GL.glGenerateMipmap(GL.GL_TEXTURE_2D)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR_MIPMAP_LINEAR)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_REPEAT)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)
    return tid


def make_height_array(layers):
    """Heights (n, h, w float32) as an R32F texture array, linear, clamped."""
    n, h, w = layers.shape
    tid = GL.glGenTextures(1)
    GL.glBindTexture(GL.GL_TEXTURE_2D_ARRAY, tid)
    GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 4)
    GL.glTexImage3D(GL.GL_TEXTURE_2D_ARRAY, 0, GL.GL_R32F, w, h, n, 0, GL.GL_RED, GL.GL_FLOAT,
                    np.ascontiguousarray(layers, dtype=np.float32))
    for p, v in ((GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR), (GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR),
                 (GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE), (GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)):
        GL.glTexParameteri(GL.GL_TEXTURE_2D_ARRAY, p, v)
    return tid


def make_ring_texture(rgb, compress):
    """A site ring: sRGB, mipmapped, clamped at its edges (it fades out
    before them).  The innermost, magnified close to the ground, uncompressed;
    the others DXT1 (1/6 the memory)."""
    h, w, _ = rgb.shape
    tid = GL.glGenTextures(1)
    GL.glBindTexture(GL.GL_TEXTURE_2D, tid)
    GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
    compress = (compress or TEXTURES['mode'] == 'reduced') and not TEXTURES.get('nocompress')
    GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, 0x8C4C if compress else GL.GL_SRGB8,
                    w, h, 0, GL.GL_RGB, GL.GL_UNSIGNED_BYTE, np.ascontiguousarray(rgb))
    GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 4)
    GL.glGenerateMipmap(GL.GL_TEXTURE_2D)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR_MIPMAP_LINEAR)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
    for wrap in (GL.GL_TEXTURE_WRAP_S, GL.GL_TEXTURE_WRAP_T):
        GL.glTexParameteri(GL.GL_TEXTURE_2D, wrap, GL.GL_CLAMP_TO_EDGE)
    try:
        GL.glTexParameterf(GL.GL_TEXTURE_2D, 0x84FE, min(8.0, GL.glGetFloatv(0x84FF)))
    except GL.GLError:
        pass
    return tid


def make_lut_texture(rgb):
    h, w, _ = rgb.shape
    tid = GL.glGenTextures(1)
    GL.glBindTexture(GL.GL_TEXTURE_2D, tid)
    GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
    GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGB32F, w, h, 0, GL.GL_RGB, GL.GL_FLOAT,
                    np.ascontiguousarray(rgb))
    GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 4)
    for p, v in ((GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR), (GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR),
                 (GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE), (GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)):
        GL.glTexParameteri(GL.GL_TEXTURE_2D, p, v)
    return tid


def bv_to_rgb(bv):
    """Linear RGB of stars of colour index B-V, luminance ~1, softened toward
    white as the eye sees star colours.  Temperature by Ballesteros (2012),
    then a black body's colour (Planck at the sRGB primaries' wavelengths)."""
    bv = np.clip(bv, -0.4, 2.0)
    T = 4600.0 * (1.0 / (0.92 * bv + 1.7) + 1.0 / (0.92 * bv + 0.62))
    lam = np.array([611e-9, 549e-9, 464e-9])
    c2 = 1.4388e-2
    rgb = 1.0 / (lam[None, :] ** 5 * (np.exp(c2 / (lam[None, :] * T[:, None])) - 1.0))
    rgb /= rgb @ np.array([0.2126, 0.7152, 0.0722])[:, None]
    return 0.5 * rgb + 0.5


from OpenGL.raw.GL.VERSION.GL_1_3 import glCompressedTexImage3D as _raw_img3      # raw pointers: PyOpenGL's wrappers reject the mapped
from OpenGL.raw.GL.VERSION.GL_1_3 import glCompressedTexSubImage3D as _raw_sub3     # blocks, and no data at all


class FineEarth(object):
    """THE 500 m BLUE MARBLE, OPTIONAL.  NASA's Blue Marble NG at 500 m is eight 21600 x 21600 pictures a month, each 90 x 90 degrees, for
    all twelve months; they are distributed as NASA's JPEGs, one archive a month (portview-bm500-MM.7z, cache/bm500/raw/), and converted once
    on the user's machine into quarters of 10800 x 10800 in BC1 (cache/bm500/bc1q/) by portview/convert_bm500.py, which is started here in the
    background when the flight's month has pictures not yet converted.  The quarters near the eye -- those within ~2200 km of the sub-point,
    nearest first, as many as the video memory allows (NSTS_PORTVIEW_BM500_TILES, in tiles; the NVIDIA memory query when there is one) -- are
    streamed a few megabytes a frame into the layers of ONE array texture (one sampler: macOS allows a fragment shader 16 and the Earth's
    already uses 13), and the Earth shader (bmFine) uses a quarter once it is complete, the ordinary map elsewhere and until then.  The month
    is the flight's, or NSTS_PORTVIEW_BM500_MONTH's (flightwizard.py offers the nearest one installed).  Without the files, or with
    NSTS_PORTVIEW_BM500=off, nothing changes.  Where the resolution matters (the pixel a few hundred metres across, under the track) the
    quarter is used; toward the horizon, where a pixel is kilometres, its mipmaps are the coarse map's equal."""
    UNIT = 16
    WHAT = "500 m Blue Marble"
    ENV = "NSTS_PORTVIEW_BM500"             # off | on | auto, and ENV_TILES the most quarter tiles on the GPU (in tiles of four)
    ENV_TILES = "NSTS_PORTVIEW_BM500_TILES"
    UNIFORMS = ("uBm", "uBmAny", "uBmLayer")
    SPARE_MIB = 85.0                        # video memory a quarter takes (BC1, 10800 square, mipmapped, plus its share of the rest)
    MOST = 16                               # quarters at once, at the most, when the card says how much memory it has
    PIECES = 32                             # the quarters: 8 columns x 4 rows, 45 degrees square
    BAND_BYTES = 24 * 2 ** 20
    REACH = 2200e3 / 6371e3
    TILES = ("A1", "B1", "C1", "D1", "A2", "B2", "C2", "D2")

    def __init__(self):
        self.on = None                      # decided at the first tick (it needs the GL context)
        self.month = None
        self.max_layers = 6
        self.storage = True                 # GL_ARB_texture_storage
        self.tex = None                     # the array texture, made when the first quarter's size is known
        self.shape = None                   # its (width, height, levels, format)
        self.free = []                      # its layers not in use
        self.tiles = {}                     # piece -> dict(layer, offs, level, row, done, mm)
        self.dummy = None
        self.bad = set()
        self.converter = None
        self.converted = set()              # months a conversion has been started for, this run
        try:
            self.forced = int(os.environ.get("NSTS_PORTVIEW_BM500_MONTH", "0"))
        except ValueError:
            self.forced = 0

    def tile_of(self, piece):
        """(tile name, quarter 0-3) of a piece: the pieces run west to east from 180 W, north to south."""
        col, row = piece % 8, piece // 8
        return self.TILES[(row // 2) * 4 + col // 2], (row % 2) * 2 + col % 2

    def path(self, month, piece):
        return os.path.join(CACHE, "bm500", "bc1q", "bm500_%02d_%s%d.bm5" % ((month,) + self.tile_of(piece)))

    @staticmethod
    def source(month, tile):
        return os.path.join(CACHE, "bm500", "raw", "world.2004%02d.3x21600x21600.%s.jpg" % (month, tile))

    def _decide(self):
        self.on = False
        if os.environ.get(self.ENV, "auto") == "off" or (TEXTURES['mode'] == 'reduced' and not TEXTURES.get('fine') and os.environ.get(self.ENV) != "on"):
            return
        if not self._files_here():
            return
        try:
            exts = {GL.glGetStringi(GL.GL_EXTENSIONS, i).decode() for i in range(GL.glGetIntegerv(GL.GL_NUM_EXTENSIONS))}
            largest = int(GL.glGetIntegerv(GL.GL_MAX_TEXTURE_SIZE))
        except Exception:
            return
        why = bm500_unusable(exts, largest)
        if why:
            print("portview: no %s (%s)" % (self.WHAT, why))
            return
        self.storage = "GL_ARB_texture_storage" in exts
        n = 4 * int(os.environ.get(self.ENV_TILES, "0"))
        free_mib = -1.0
        if not n:
            n = min(6, self.MOST)
            if "GL_NVX_gpu_memory_info" in exts:
                try:
                    free_mib = GL.glGetIntegerv(0x9049) / 1024.0                   # CURRENT_AVAILABLE_VIDMEM_NVX, KiB
                    n = int(min(self.MOST, (free_mib - 1200.0 - self._reserve_mib()) // self.SPARE_MIB))            # none when the room is not there: paging a quarter in every frame is worse than the ordinary map
                except Exception:
                    pass
        if TEXTURES['mode'] == 'full' and os.environ.get(self.ENV) != "on" and "GL_NVX_gpu_memory_info" in exts:
            try:
                if GL.glGetIntegerv(0x9047) / 1024.0 < 6000.0:           # GPU_MEMORY_INFO_DEDICATED_VIDMEM_NVX: the full textures leave no room for a tile
                    print("portview: no %s beside the full textures on this card (use the default, or %s=on to force it)" % (self.WHAT, self.ENV))
                    return
            except Exception:
                pass
        if n < 1:
            print("portview: no %s (%.0f MiB of video memory free)" % (self.WHAT, free_mib))
            return
        self.max_layers = min(n, self.PIECES)
        self.on = True
        print("portview: the %s will be streamed in (up to %d quarter tiles on the GPU)" % (self.WHAT, self.max_layers))

    def _files_here(self):
        """Any pictures or converted quarters at all."""
        return any(os.path.isdir(os.path.join(CACHE, "bm500", d)) for d in ("raw", "bc1q"))

    LIGHTS_MIB = 4 * 85.0                   # what the city lights' four quarters take (FineLights), set aside out of this layer's room

    def _reserve_mib(self):
        """Video memory to leave for another layer's tiles: the city lights' (when there are any to show), which matter more at night than this layer's
        farthest quarters do."""
        return self.LIGHTS_MIB if os.environ.get("NSTS_PORTVIEW_NIGHT500", "auto") != "off" and FineLights.files_here() else 0.0

    def _any(self, month):
        """Pictures or quarters for this month (or whatever this layer is keyed by)."""
        return any(os.path.exists(self.source(month, t)) or os.path.exists(os.path.join(CACHE, "bm500", "bc1q", "bm500_%02d_%s0.bm5" % (month, t)))
                   for t in self.TILES)

    def _none_text(self, month):
        return "no 500 m pictures for month %d (portview-bm500-%02d.7z): the ordinary map" % (month, month)

    def _convert(self, month, order):
        """Start portview/convert_bm500.py for this month's pictures not yet converted, nearest first.  It runs on its own and outlives the
        window if need be (a quarter once made is kept); a quarter is used as soon as its file appears."""
        if month in self.converted or (self.converter is not None and self.converter.poll() is None):
            return
        tiles = []
        for piece in order:
            tile = self.tile_of(piece)[0]
            if tile in tiles or not os.path.exists(self.source(month, tile)):
                continue
            if not all(os.path.exists(os.path.join(CACHE, "bm500", "bc1q", "bm500_%02d_%s%d.bm5" % (month, tile, q))) for q in range(4)):
                tiles.append(tile)
        self.converted.add(month)
        if not tiles:
            return
        log = os.path.join(CACHE, "bm500", "convert.log")
        try:
            with open(log, "a") as out:
                self.converter = subprocess.Popen([sys.executable, "-u", os.path.join(HERE, "portview", "convert_bm500.py"), "--month", str(month),
                                                   "--tiles", ",".join(tiles)] + (["--detach"] if os.name == "nt" else []),
                                                  stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as e:
            print("portview: cannot start the 500 m conversion: %s" % e)
            return
        print("portview: converting this month's 500 m pictures %s, once, in the background (a few minutes; progress in %s)"
              % (", ".join(tiles), log))

    def _drop(self, piece):
        t = self.tiles.pop(piece, None)
        if t is not None:
            self.free.append(t["layer"])

    def _forget(self):
        """Every piece off the GPU and the array with them."""
        self.tiles.clear()
        if self.tex is not None:
            GL.glDeleteTextures([self.tex])
        self.tex, self.shape, self.free = None, None, []

    def tick(self, o_ef, month):
        if self.on is None:
            self._decide()
        if not self.on or month is None:
            return
        month = self.forced or month
        if month != self.month:
            self.tiles.clear()
            self.free = list(range(self.max_layers)) if self.tex is not None else []
            self.month = month
            if not self._any(month):
                print("portview: " + self._none_text(month))
        lon = math.degrees(math.atan2(o_ef[1], o_ef[0]))
        lat = math.degrees(math.atan2(o_ef[2], math.hypot(o_ef[0], o_ef[1])))
        if os.environ.get("NSTS_PORTVIEW_BM500_LOG") and time.time() - getattr(self, "_logT", 0.0) > 20.0:
            self._logT = time.time()
            print("portview: 500 m layer: eye at lon %.1f lat %.1f; resident %s" % (lon, lat, sorted(self.tiles)))
        span = 45.0
        near = []
        for piece in range(self.PIECES):
            lo, la = -180.0 + span * (piece % 8), 90.0 - span * (piece // 8 + 1)
            d = (lon - lo) % 360.0                       # the nearest longitude in the quarter, wrapping
            cl = lon if d <= span else (lo if (360.0 - d) < (d - span) else lo + span)
            ca = max(la, min(la + span, lat))
            a1, a2 = math.radians(lat), math.radians(ca)
            dl = math.radians(lon - cl)
            ang = math.acos(max(-1.0, min(1.0, math.sin(a1) * math.sin(a2) + math.cos(a1) * math.cos(a2) * math.cos(dl))))
            near.append((ang, piece))
        near.sort()
        self._convert(month, [p for _, p in near])
        want = [p for ang, p in near if ang <= self.REACH and os.path.exists(self.path(month, p))][:self.max_layers]
        for piece in list(self.tiles):
            if piece not in want and len(self.tiles) >= self.max_layers:
                self._drop(piece)
        loading = [i for i, t in self.tiles.items() if not t["done"]]
        if not loading:
            for piece in want:
                if piece not in self.tiles and len(self.tiles) < self.max_layers and piece not in self.bad:
                    if self._guard(piece, self._begin):
                        loading = [piece]
                    break
        for piece in loading:
            self._guard(piece, self._step)

    def _guard(self, piece, fn):
        """fn(piece), and if the GL or the file refuses, the piece is given up for this run: the ordinary map there."""
        try:
            fn(piece)
            return True
        except Exception as e:
            print("portview: the %s piece %d failed (%s); the ordinary map there" % (self.WHAT, piece, (str(e).splitlines() or [type(e).__name__])[0][:100]))
            self.bad.add(piece)
            self._drop(piece)
            return False

    def _allocate(self, w, h, levels, fmt):
        """The array texture, with as many of max_layers as the GL will give."""
        block = 8                                          # BC1
        while True:
            tid = GL.glGenTextures(1)
            GL.glBindTexture(GL.GL_TEXTURE_2D_ARRAY, tid)
            try:
                if self.storage:
                    GL.glTexStorage3D(GL.GL_TEXTURE_2D_ARRAY, levels, fmt, w, h, self.max_layers)
                else:
                    for lv in range(levels):
                        lw, lh = max(1, w >> lv), max(1, h >> lv)
                        _raw_img3(GL.GL_TEXTURE_2D_ARRAY, lv, fmt, lw, lh, self.max_layers, 0, ((lw + 3) // 4) * ((lh + 3) // 4) * block * self.max_layers, None)
                break
            except Exception:
                GL.glDeleteTextures([tid])
                if self.max_layers <= 1:
                    raise
                self.max_layers //= 2
        GL.glTexParameteri(GL.GL_TEXTURE_2D_ARRAY, GL.GL_TEXTURE_MAX_LEVEL, levels - 1)
        GL.glTexParameteri(GL.GL_TEXTURE_2D_ARRAY, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR_MIPMAP_LINEAR)
        GL.glTexParameteri(GL.GL_TEXTURE_2D_ARRAY, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
        GL.glTexParameteri(GL.GL_TEXTURE_2D_ARRAY, GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE)
        GL.glTexParameteri(GL.GL_TEXTURE_2D_ARRAY, GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)
        try:
            GL.glTexParameterf(GL.GL_TEXTURE_2D_ARRAY, 0x84FE, min(8.0, GL.glGetFloatv(0x84FF)))
        except GL.GLError:
            pass
        self.tex, self.shape, self.free = tid, (w, h, levels, fmt), list(range(self.max_layers))

    def _begin(self, piece):
        path = self.path(self.month, piece)
        with open(path, "rb") as f:
            head = f.read(20)
            assert head[:4] == b"BM5\0"
            w, h, levels, fmt = struct.unpack("<4I", head[4:20])
            offs, pos = [], 20
            for lv in range(levels):
                f.seek(pos)
                n = struct.unpack("<I", f.read(4))[0]
                offs.append((pos + 4, n))
                pos += 4 + n
        if self.shape is not None and self.shape != (w, h, levels, fmt):
            raise ValueError("%s is not the others' size" % os.path.basename(path))
        if self.tex is None:
            self._allocate(w, h, levels, fmt)
        if not self.free:
            return
        mm = np.memmap(path, dtype=np.uint8, mode="r")
        self.tiles[piece] = dict(layer=self.free.pop(), offs=offs, level=levels - 1, row=0, done=False, mm=mm)

    def _step(self, piece):
        t = self.tiles.get(piece)
        if t is None:
            return
        w, h, _, fmt = self.shape
        block = 8
        budget = self.BAND_BYTES
        GL.glBindTexture(GL.GL_TEXTURE_2D_ARRAY, self.tex)
        while budget > 0 and t["level"] >= 0:
            lv = t["level"]
            lw, lh = max(1, w >> lv), max(1, h >> lv)
            off, n = t["offs"][lv]
            blocks_w = (lw + 3) // 4
            brow = max(4, (budget // max(1, blocks_w * block)) * 4)          # rows (a multiple of 4) that fit the budget
            y0 = t["row"]
            y1 = min(lh, y0 + brow)
            b0, b1 = y0 // 4, (y1 + 3) // 4
            data = np.ascontiguousarray(t["mm"][off + b0 * blocks_w * block: off + b1 * blocks_w * block])
            _raw_sub3(GL.GL_TEXTURE_2D_ARRAY, lv, 0, y0, t["layer"], lw, y1 - y0, 1, fmt, data.nbytes, data.ctypes.data_as(ctypes.c_void_p))
            budget -= data.nbytes
            if y1 >= lh:
                t["level"] -= 1
                t["row"] = 0
            else:
                t["row"] = y1
        if t["level"] < 0:
            t["done"] = True
            t["mm"] = None
            print("portview: %s piece %d on the GPU" % (self.WHAT, piece))

    def bind(self, U):
        """The array (a one-texel stand-in until there is one: a sampler left on a 2D texture's unit stops the draw) and which layer holds what."""
        if self.dummy is None:
            self.dummy = GL.glGenTextures(1)
            GL.glActiveTexture(GL.GL_TEXTURE0 + self.UNIT)
            GL.glBindTexture(GL.GL_TEXTURE_2D_ARRAY, self.dummy)
            GL.glTexImage3D(GL.GL_TEXTURE_2D_ARRAY, 0, GL.GL_RGBA8, 1, 1, 1, 0, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, np.zeros(4, np.uint8))
            GL.glTexParameteri(GL.GL_TEXTURE_2D_ARRAY, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR)
        layers = np.full(self.PIECES, -1, np.int32)
        for piece, t in self.tiles.items():
            if t["done"]:
                layers[piece] = t["layer"]
        GL.glActiveTexture(GL.GL_TEXTURE0 + self.UNIT)
        GL.glBindTexture(GL.GL_TEXTURE_2D_ARRAY, self.tex if self.tex is not None else self.dummy)
        GL.glUniform1i(U[self.UNIFORMS[0]], self.UNIT)
        GL.glUniform1i(U[self.UNIFORMS[1]], int((layers >= 0).any()))
        GL.glUniform1iv(U[self.UNIFORMS[2]], self.PIECES, layers)
        GL.glActiveTexture(GL.GL_TEXTURE0)


class FineLights(FineEarth):
    """THE 500 m CITY LIGHTS, OPTIONAL.  NASA's Black Marble 2016 at 500 m (the lights alone, eight greyscale 21600 x 21600 pictures in the Blue
    Marble's own tiling, cache/nightlights500/, in portview-optional.7z) in place of the 3 km map's smudges wherever a pixel of the view is
    smaller than the 3 km map's.  Converted once by portview/convert_bm500.py --lights into the same BC1 quarters (cache/bm500/nl/), streamed into
    ONE array texture by the machinery of the Blue Marble's, nearest first, at most four quarters (a quarter is 45 degrees: the whole view from
    orbit is within four); the shader (nlFine) uses a quarter once it is complete, the 3 km lights elsewhere and until then.  Not keyed by month.
    NSTS_PORTVIEW_NIGHT500=off turns it off (=on forces it), NSTS_PORTVIEW_NIGHT500_TILES sets the quarters on the GPU."""
    UNIT = 17
    WHAT = "500 m city lights"
    ENV = "NSTS_PORTVIEW_NIGHT500"
    ENV_TILES = "NSTS_PORTVIEW_NIGHT500_TILES"
    UNIFORMS = ("uNl", "uNlAny", "uNlLayer")
    MOST = 4

    def __init__(self, day=None):
        FineEarth.__init__(self)
        self.forced = 0
        self.day = day                          # the Blue Marble's layer: its quarters are counted out of the video memory first

    def _reserve_mib(self):
        """The room was set aside out of the Blue Marble's (and the card's free memory is read after its array is made)."""
        return -self.LIGHTS_MIB if self.day is not None and self.day.on else 0.0

    def path(self, month, piece):
        return os.path.join(CACHE, "bm500", "nl", "nl500_%s%d.bm5" % self.tile_of(piece))

    @staticmethod
    def source(month, tile):
        return os.path.join(CACHE, "nightlights500", "BlackMarble_2016_%s_gray.jpg" % tile)

    @staticmethod
    def files_here():
        return os.path.isdir(os.path.join(CACHE, "nightlights500")) or os.path.isdir(os.path.join(CACHE, "bm500", "nl"))

    def _files_here(self):
        return self.files_here()

    def _any(self, month):
        return any(os.path.exists(self.source(0, t)) or os.path.exists(os.path.join(CACHE, "bm500", "nl", "nl500_%s0.bm5" % t)) for t in self.TILES)

    def _none_text(self, month):
        return "no 500 m city lights (portview-optional.7z has them; or portview/fetch_assets.py): the 3 km map"

    def _convert(self, month, order):
        if month in self.converted or (self.converter is not None and self.converter.poll() is None):
            return
        tiles = []
        for piece in order:
            tile = self.tile_of(piece)[0]
            if tile in tiles or not os.path.exists(self.source(0, tile)):
                continue
            if not all(os.path.exists(os.path.join(CACHE, "bm500", "nl", "nl500_%s%d.bm5" % (tile, q))) for q in range(4)):
                tiles.append(tile)
        self.converted.add(month)
        if not tiles:
            return
        os.makedirs(os.path.join(CACHE, "bm500"), exist_ok=True)
        log = os.path.join(CACHE, "bm500", "convert-lights.log")
        try:
            with open(log, "a") as out:
                self.converter = subprocess.Popen([sys.executable, "-u", os.path.join(HERE, "portview", "convert_bm500.py"), "--lights",
                                                   "--tiles", ",".join(tiles)] + (["--detach"] if os.name == "nt" else []),
                                                  stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as e:
            print("portview: cannot start the 500 m lights conversion: %s" % e)
            return
        print("portview: converting the 500 m city lights %s, once, in the background (a few minutes; progress in %s)" % (", ".join(tiles), log))


class Resources(object):
    """Programs, textures and buffers, made once in the first view's context."""
    _instance = None

    def __init__(self, milkyway, stars, moon, site, others=()):
        self.milkyway = milkyway
        self.stars = stars
        self.moon = moon
        self.site = site                       # the Site whose imagery is on the GPU now, or None
        self.allSites = ([site] if site is not None else []) + list(others)    # --site ksc,zza: taken in turn
        self.stream = None                     # SiteStream, while another site's textures are on their way
        self.tickFs = None
        self.starsEpoch = None
        self.ready = False

    @classmethod
    def get(cls):
        return cls._instance

    def build(self):
        if self.ready:
            return
        self.mwProg = compile_program(FULLSCREEN_VS, MILKYWAY_FS)
        self.mwU = uniforms(self.mwProg, "uMap", "uCamToJ2k", "uTan", "uGain")
        if TEXTURES['mode'] == 'auto':
            kb, free = gpu_memory_kb()
            TEXTURES['mode'] = ('reduced' if (kb is not None and kb < REDUCED_BELOW_KB)
                                or (free is not None and free < FULL_NEEDS_FREE_KB) else 'full')
            # The 500 m Blue Marble does not fit beside the full textures on a card under ~6 GB: the driver then pages textures over the PCIe
            # bus every frame (a 4 GB P1000: 4 frames/s, 3 GB/s of traffic, 2026-11-28).  With the reduced textures and a tile it runs at 60.
            if (TEXTURES['mode'] == 'full' and kb is not None and kb < 6 * 1024 * 1024
                    and os.environ.get("NSTS_PORTVIEW_BM500", "auto") != "off"
                    and any(os.path.isdir(os.path.join(CACHE, "bm500", d)) and os.listdir(os.path.join(CACHE, "bm500", d)) for d in ("raw", "bc1q"))):
                TEXTURES['mode'] = 'reduced'
                TEXTURES['fine'] = True
                print("portview: reduced textures, to leave room for the 500 m Blue Marble tiles (NSTS_PORTVIEW_BM500=off: the full textures, no tiles)")
            print("portview: GPU memory %s; textures %s" % (
                "unreported (shared)" if kb is None and free is None else
                "%s, %s free" % ("%.1f GB" % (kb / 1048576.0) if kb is not None else "total unreported",
                                 "%.1f GB" % (free / 1048576.0) if free is not None else "none said"),
                TEXTURES['mode']))
            if kb is None and free is None:
                # no automatic action: a shared-memory GPU (Mesa Intel) may still manage full textures
                print("portview: WARNING: GPU memory is unreported.  If out-of-window views are not seen "
                      "(or portview exits), then the '--textures reduced' command-line switch may be needed.")
        if TEXTURES['mode'] == 'reduced':
            self.milkyway = halve(self.milkyway).astype(np.float16)
        self.mwTex = upload("Milky Way", make_float_texture, self.milkyway)
        self.milkyway = None                   # on the GPU now
        self.starProg = compile_program(STARS_VS, STARS_FS)
        self.starU = uniforms(self.starProg, "uJ2kToCam", "uTan", "uMagRef",
                              "uCore", "uFlux", "uCut", "uMaxPx", "uGrowExp", "uGrowMax")
        self.starVbo = GL.glGenBuffers(1)
        self.starCount = len(self.stars)
        self.planetVbo = GL.glGenBuffers(1)
        disk = ("uD", "uR", "uU", "uTanR", "uTan")
        self.sunProg = compile_program(DISK_VS, SUN_FS)
        self.sunU = uniforms(self.sunProg, "uColor", *disk)
        self.moonProg = compile_program(DISK_VS, MOON_FS)
        self.moonU = uniforms(self.moonProg, "uTex", "uDw", "uRw", "uUw", "uMoon", "uSun",
                              "uGain", "uEarthshine", *disk)
        self.moonTex = upload("Moon", make_srgb_texture, self.moon)
        self.moon = None
        self.earthProg = compile_program(FULLSCREEN_VS, EARTH_FS)
        self.earthU = uniforms(self.earthProg, "uCamToEF", "uOrigin", "uSun", "uTan", "uDay",
                               "uNight", "uTrans", "uWater", "uSunE", "uNightGain", "uLit", "uMoonGain", "uNightAmb",
                               "uMoonEF", "uCTop", "uCGround", "uSiteOn", "uCamEnu", "uEfToEnu",
                               "uRingNear", "uRingFar", "uRing0", "uRing1", "uRing2", "uRing3",
                               "uPatchCount", "uPatch", "uPatch0", "uPatch1", "uPatch2",
                               "uHgtOn", "uHgt", "uHgtP", "uPatchHgt", "uSiteEF", "uSiteH", "uSeaH", "uRwyA", "uRwyB", "uRwyC", "uRwyD",
                               "uInvR", "uHgtMax", "uFloodPos", "uFloodAim", "uFloodCd", "uFloodExp", "uFloodGain", "uFloodOn",
                               "uPadPos", "uPadAim", "uPadCdv", "uPadExp", "uPadOn",
                               "uBm", "uBmAny", "uBmLayer", "uNl", "uNlAny", "uNlLayer", "uOsm", "uOsmBox", "uOsmBoxFar")
        self.earthPlainProg = compile_program(FULLSCREEN_VS, EARTH_PLAIN_FS)
        self.earthPlainU = uniforms(self.earthPlainProg, "uCamToEF", "uOrigin", "uTan")
        self.transTex = make_lut_texture(transmittance_table())
        self.earthNightTex = upload("night lights", make_earth_texture,
                                    load_rgb(NIGHTLIGHTS) if os.path.exists(NIGHTLIGHTS)
                                    else np.zeros((2, 4, 3), np.uint8))
        self.waterTex = upload("water mask", make_mask_texture, load_gray(WATERMASK))
        # NIGHT LIGHTS NEAR THE SITE from OpenStreetMap and Black Marble (portview/osm_lights/osm_lights.py): the current site's lights.png/lights.json,
        # loaded and dropped with the site (sync_lights); one texture, whichever site the eye is at.
        self.osmTex, self.osmBox, self.osmBoxFar, self._lightsSite = 0, (0.0, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 0.0), None
        self.osmDummy = GL.glGenTextures(1)                       # a one-texel array for the sampler to point at while there is no picture
        GL.glBindTexture(GL.GL_TEXTURE_2D_ARRAY, self.osmDummy)
        GL.glTexImage3D(GL.GL_TEXTURE_2D_ARRAY, 0, GL.GL_R8, 1, 1, 1, 0, GL.GL_RED, GL.GL_UNSIGNED_BYTE, np.zeros(1, np.uint8))
        GL.glTexParameteri(GL.GL_TEXTURE_2D_ARRAY, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR)
        self.ringTex = []
        if self.site is not None and not self.site.bare:
            for k, img in enumerate(self.site.images):
                self.ringTex.append(upload("site ring %d" % k, make_ring_texture, img, compress=k > 0))
            self.patchTex = [upload("site patch", make_ring_texture, img, compress=False)
                             for img in self.site.patch_images]
            self.site.images = self.site.patch_images = None
        # The ground's heights; a 1-texel array stands in where there are none
        # (each sampler must still name a unit of its own type).
        empty = np.zeros((1, 1, 1), np.float32)
        site = self.site
        self.hgtTex = make_height_array(site.heights if site is not None and site.heights is not None
                                        else empty)
        self.hgtMax = float(site.heights.max()) + 1.0 if site is not None and site.heights is not None else 0.0
        self.patchHgtLayer = [-1, -1, -1]
        ph = [] if site is None else [a for a in site.patch_heights if a is not None]
        if site is not None:
            k = 0
            for i, a in enumerate(site.patch_heights):
                if a is not None:
                    self.patchHgtLayer[i] = k
                    self.hgtMax = max(self.hgtMax, float(a.max()) + 1.0)
                    k += 1
            site.heights = site.patch_heights = None
        self.hgtPTex = make_height_array(np.stack(ph) if ph else empty)
        self.emptyHgt = (make_height_array(empty), make_height_array(empty))    # in place of a dropped site's
        self.earthDayTex = None
        self.earthMonth = None
        self.fine = FineEarth()
        self.nfine = FineLights(self.fine)
        self.preloadMonth = None               # the flight's month, loaded in build()
        self.modelProg = compile_program(MODEL_VS, MODEL_FS, MODEL_GS)
        self.modelU = uniforms(self.modelProg, "uRot", "uTrans", "uTan", "uNear", "uFar", "uTex",
                               "uHasTex", "uColor", "uSunB", "uEyeB", "uEarthB", "uSunE",
                               "uSunVis", "uEarthLit", "uViewPx", "uThinGain",
                               "uLampPos", "uLampAim", "uLampCdv", "uLampExp", "uLampOn", "uLampGain",
                               "uSLampTex", "uSLampN", "uSLampCd", "uSLampReach", "uSLampCol", "uWash", "uFlPos", "uFlAim", "uFlCd", "uFlExp",
                               "uShN", "uShPl", "uShO", "uShR", "uShCg", "uOdsN", "uOdsPos", "uOdsAim", "uOdsI", "uOdsExp", "uOdsGain")
        self.glowProg = compile_program(GLOW_VS, GLOW_FS)
        self.glowU = uniforms(self.glowProg, "uRot", "uTrans", "uTan", "uNear", "uFar", "uPxPerM", "uSizeM", "uCol", "uGlow", "uSharp", "uMinPx")
        self.presentProg = compile_program(FULLSCREEN_VS, PRESENT_FS)
        self.presentU = uniforms(self.presentProg, "uHdr", "uEarth", "uEarthTrans", "uOffset",
                                 "uCctv", "uSize", "uCctvGain")
        self.set_star_epoch(2000.0)
        if self.preloadMonth:
            # during a hold there is no truth, and so no date, until the
            # countdown runs: the month's map is loaded now, so that the first
            # dated frame does not stop to compress and upload it
            self._load_month(self.preloadMonth)
        self.ready = True

    def set_month(self, unix):
        """The Blue Marble month of the flight (loaded on first need, ~1.5 s);
        the nearest prepared month if that one isn't."""
        self._load_month(time.gmtime(unix).tm_mon)

    def _load_month(self, month):
        if month == self.earthMonth:
            return
        have = [m for m in range(1, 13) if os.path.exists(bluemarble_path(m))]
        if not have:
            if self.earthDayTex is None:
                self.earthDayTex = upload("flat Earth", make_earth_texture, flat_earth())
                print("portview: no Blue Marble (portview-optional.7z has it): the Earth is flat land and water")
            self.earthMonth = month
            return
        use = min(have, key=lambda m: min(abs(m - month), 12 - abs(m - month)))
        if use != month:
            print("portview: Blue Marble month %d not prepared; using %d" % (month, use))
        if self.earthDayTex is not None:
            GL.glDeleteTextures([self.earthDayTex])
        self.earthDayTex = upload("Blue Marble", make_earth_texture, load_rgb(bluemarble_path(use)))
        self.earthMonth = month
        print("portview: Blue Marble month %d loaded" % month)

    def sync_lights(self):
        """The night-lights pictures of the site now current (cache/sites/NAME/lights.json: the near picture, lights.png, and the far, lights_far.png, which
        has the same number of pixels over three times the width), in place of the last site's: one array texture, the near one its layer 0.  About 38 MB
        a layer; small enough to go up in one call, so it does not go through SiteStream."""
        site = self.site
        if site is self._lightsSite:
            return
        self._lightsSite = site
        if self.osmTex:
            GL.glDeleteTextures([self.osmTex])
        self.osmTex, self.osmBox, self.osmBoxFar = 0, (0.0, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 0.0)
        if site is None or os.environ.get("NSTS_PORTVIEW_OSMLIGHTS", "on") == "off":
            return
        meta = os.path.join(site.path, "lights.json")
        if not os.path.exists(meta):
            return
        try:
            j = json.load(open(meta))
            pics = [j["near"]] + ([j["far"]] if "far" in j else [])
            stack = np.stack([load_gray(os.path.join(site.path, m["file"])) for m in pics])
            gl_errors()
            tid = make_mask_array(stack)
            if gl_errors():
                GL.glDeleteTextures([tid])
                raise ValueError("the card refused the texture (%d x %d x %d)" % (stack.shape[2], stack.shape[1], stack.shape[0]))
            self.osmTex = tid
            box = lambda m: (m["west"], m["east"], m["south"], m["north"])
            self.osmBox = box(pics[0])
            self.osmBoxFar = box(pics[1]) if len(pics) > 1 else (0.0, 0.0, 0.0, 0.0)
        except (OSError, ValueError, KeyError) as e:
            print("portview: no night lights for %s (%s)" % (site.name, e))

    def site_tick(self, o_ef, fs):
        """Once a frame (the views share it): move to the nearest site's imagery when the eye has left the one on
        the GPU.  The old site's textures are deleted once the eye is beyond its outer ring, and the new site's are
        uploaded over the following frames (SiteStream); until they are all there the ground is Blue Marble."""
        if len(self.allSites) < 2 or fs is self.tickFs or not self.ready:
            return
        self.tickFs = fs
        st = self.stream
        if st is not None:
            try:
                done = st.step(SITE_BUDGET_S)
            except Exception as e:
                st.delete()
                self.stream = None
                if not TEXTURES.get('nocompress'):       # a driver that will not take sub-images of a compressed
                    TEXTURES['nocompress'] = True        # texture (upload() does the same): uncompressed, 6x the memory
                    print("portview: site %s: %s; trying again without on-upload compression (from here on)" % (
                        st.site.name, e), file=sys.stderr, flush=True)
                    self.stream = SiteStream(st.site)
                    return
                print("portview: SITE %s FAILED to load: %s; the Earth near it is Blue Marble only" % (
                    st.site.name, e), file=sys.stderr, flush=True)
                self.allSites = [x for x in self.allSites if x is not st.site]
                return
            if done:
                self.site = st.site
                self.ringTex, self.patchTex = st.ring_tex, st.patch_tex
                self.hgtTex = st.hgt_tex or self.emptyHgt[0]
                self.hgtPTex = st.hgt_ptex or self.emptyHgt[1]
                self.hgtMax = st.hgt_max
                self.patchHgtLayer = st.patch_hgt_layer
                self.stream = None
                print("portview: site %s on the GPU after %.0f s (worst step %.0f ms)" % (
                    st.site.name, time.monotonic() - st.t_start, st.worst * 1000.0), flush=True)
            return
        # Leave a site only when the eye is beyond its outer ring; then take the other site whose ring the eye is
        # nearest to, once it is within SITE_LOAD_MARGIN of that ring.
        # 2026-12-18: the outer ring of KSC (2000 km) reaches Long Island, so an ECAL to Gabreski never left KSC's coarse imagery (no FOK
        # picture, the ground a blur, the heights KSC's coarse ones: the eye ended under it).  A site is left also when the eye is inside
        # another site's detailed rings (near_reach) and is not inside its own.
        if self.site is not None and float(np.linalg.norm(o_ef - self.site.ef)) <= self.site.reach:
            if float(np.linalg.norm(o_ef - self.site.ef)) <= self.site.near_reach:
                return
            if not any(float(np.linalg.norm(o_ef - x.ef)) <= x.near_reach for x in self.allSites if x is not self.site):
                return
            gap = [(float(np.linalg.norm(o_ef - x.ef)) - x.near_reach, x) for x in self.allSites if x is not self.site]
            g, target = min(gap, key=lambda c: c[0])
            if g > 0.0:
                return
        else:
            gap = [(float(np.linalg.norm(o_ef - x.ef)) - x.reach, x) for x in self.allSites if x is not self.site]
            g, target = min(gap, key=lambda c: c[0])
        if g < SITE_LOAD_MARGIN and target.bare:          # nothing to upload: its runway is drawn from now
            self.drop_site()
            self.site = target
            print("portview: leaving the imagery of %s; %s has none installed, only its runway is drawn" % (
                "none" if self.siteName is None else self.siteName, target.name), flush=True)
        elif g < SITE_LOAD_MARGIN:
            self.drop_site()
            self.stream = SiteStream(target)
            print("portview: leaving the imagery of %s; %s streaming in" % (
                "none" if self.siteName is None else self.siteName, target.name), flush=True)

    def drop_site(self):
        """Delete the imagery of the site on the GPU: the ground there is Blue Marble from now."""
        self.siteName = None if self.site is None else self.site.name
        ids = list(self.ringTex) + list(getattr(self, 'patchTex', []))
        if ids:
            GL.glDeleteTextures(ids)
        for t, e in ((self.hgtTex, self.emptyHgt[0]), (self.hgtPTex, self.emptyHgt[1])):
            if t != e:
                GL.glDeleteTextures([t])
        self.ringTex, self.patchTex = [], []
        self.hgtTex, self.hgtPTex = self.emptyHgt
        self.hgtMax = 0.0
        self.patchHgtLayer = [-1, -1, -1]
        self.site = None

    def set_star_epoch(self, year):
        """Carry the catalogue (epoch J1991.25) to the given year."""
        if self.starsEpoch is not None and abs(year - self.starsEpoch) < 0.5:
            return
        s = self.stars
        dt = year - 1991.25
        dec = np.radians(s['dec'] + s['pmdec'] / 3.6e6 * dt)
        ra = np.radians(s['ra'] + s['pmra'] / 3.6e6 * dt / np.maximum(np.cos(dec), 1e-6))
        data = np.empty((len(s), 7), np.float32)
        data[:, 0] = np.cos(dec) * np.cos(ra)
        data[:, 1] = np.cos(dec) * np.sin(ra)
        data[:, 2] = np.sin(dec)
        data[:, 3] = s['vmag']
        data[:, 4:7] = bv_to_rgb(s['bv'].astype(float))
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.starVbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, data.nbytes, data, GL.GL_STATIC_DRAW)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, 0)
        self.starsEpoch = year


# --------------------------------------------------------------------------
# Layers: drawn back to front into the view's linear buffer, each from the
# frame state and the view.  Later layers (Sun, Moon, planets, Earth,
# atmosphere, terrain, LEO objects) slot in here, each able to fade with the
# state (altitude, for ascent and entry).

class Exposure(object):
    """The eye's (or camera's) adaptation, shared by every view."""
    def __init__(self, ev, milkyway):
        self.ev = ev                    # stops; 0 = the design exposure
        self.milkyway = milkyway        # the Milky Way's gain relative to the stars

    @property
    def factor(self):
        return 2.0 ** self.ev


class MilkyWayLayer(object):
    GAIN = 1.0                          # map radiance -> display at EV 0

    def __init__(self, exposure):
        self.exposure = exposure

    def draw(self, res, view, fs):
        u = res.mwU
        GL.glUseProgram(res.mwProg)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, res.mwTex)
        GL.glUniform1i(u["uMap"], 0)
        cam_to_j2k = J2000_TO_M50.T @ fs.C @ view.basis
        GL.glUniformMatrix3fv(u["uCamToJ2k"], 1, GL.GL_TRUE, cam_to_j2k.astype(np.float32))
        GL.glUniform2f(u["uTan"], view.tanX, view.tanY)
        GL.glUniform1f(u["uGain"], self.GAIN * self.exposure.factor * self.exposure.milkyway)
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, 3)


# A disk on the sky (Sun, Moon): a quad around the body's direction, in the
# body's own (right, up) axes, with perspective-correct local coordinates.
DISK_VS = """
#version 410 core
uniform vec3 uD, uR, uU;    // camera frame: direction, right and up of the disk
uniform float uTanR;        // tan of the angular radius
uniform vec2 uTan;
out vec2 vS;
void main() {
    vec2 s = vec2(float(gl_VertexID & 1), float(gl_VertexID >> 1)) * 2.0 - 1.0;
    s *= 1.1;
    vec3 c = uD + uTanR * (s.x * uR + s.y * uU);
    vS = s;
    gl_Position = vec4(c.x / uTan.x, c.y / uTan.y, 0.0, c.z);
}
"""

DISK_EDGE_GLSL = """
float diskAlpha(vec2 s) {
    float r = length(s);
    float fw = max(fwidth(r), 1e-4);
    return clamp((1.0 - r) / fw + 0.5, 0.0, 1.0);
}
"""

SUN_FS = """
#version 410 core
in vec2 vS;
out vec4 fragColor;
uniform vec3 uColor;
""" + DISK_EDGE_GLSL + """
void main() {
    float a = diskAlpha(vS);
    if (a <= 0.0) discard;
    fragColor = vec4(uColor, a);
}
"""

# The Moon: the near-side image by the Lommel-Seeliger law (a dusty surface:
# flat at full Moon, no Lambert darkening toward the limb), lit by the part of
# the Sun's disk the Earth leaves uncovered at each point (lunar eclipses,
# with the umbra's red), plus earthshine on the night side.
MOON_FS = """
#version 410 core
in vec2 vS;
out vec4 fragColor;
uniform sampler2D uTex;
uniform vec3 uDw, uRw, uUw;     // J2000: direction to the Moon, its right and up
uniform vec3 uMoon, uSun;       // geocentric J2000, m
uniform float uGain, uEarthshine;
const float R_MOON = 1.7374e6, R_SUN = 6.957e8, R_EARTH_SHADOW = 6.378e6 * 1.02;
const float PI = 3.14159265358979;
""" + DISK_EDGE_GLSL + """
// The fraction of a disk of angular radius a uncovered by a disk of radius b,
// their centres sep apart (small angles, flat geometry).
float uncovered(float a, float b, float sep) {
    if (sep >= a + b) return 1.0;
    if (sep <= b - a) return 0.0;
    if (sep <= a - b) return 1.0 - (b * b) / (a * a);
    float a2 = a * a, b2 = b * b;
    float x = (sep * sep + a2 - b2) / (2.0 * sep);
    float y = sep - x;
    float area = a2 * acos(clamp(x / a, -1.0, 1.0)) - x * sqrt(max(a2 - x * x, 0.0))
               + b2 * acos(clamp(y / b, -1.0, 1.0)) - y * sqrt(max(b2 - y * y, 0.0));
    return 1.0 - area / (PI * a2);
}
void main() {
    float a = diskAlpha(vS);
    if (a <= 0.0) discard;
    vec2 s = vS / max(1.0, length(vS));
    vec3 n = s.x * uRw + s.y * uUw - sqrt(max(0.0, 1.0 - dot(s, s))) * uDw;
    vec3 p = uMoon + R_MOON * n;
    vec3 toSun = uSun - p;
    float dS = length(toSun), dE = length(p);
    float mu0 = dot(n, toSun / dS), mu = max(dot(n, -uDw), 1e-3);
    float lit = mu0 > 0.0 ? 2.0 * mu0 / (mu0 + mu) : 0.0;
    float sep = acos(clamp(dot(toSun / dS, -p / dE), -1.0, 1.0));
    float vis = uncovered(R_SUN / dS, R_EARTH_SHADOW / dE, sep);
    vec3 alb = texture(uTex, vec2(0.5 + 0.5 * s.x, 0.5 - 0.5 * s.y)).rgb;
    alb = mix(vec3(dot(alb, vec3(0.2126, 0.7152, 0.0722))), alb, 0.3);
    vec3 umbra = vec3(0.05, 0.012, 0.004);    // sunlight bent through the atmosphere
    vec3 c = alb * (uGain * lit * (vis + (1.0 - vis) * umbra) + uEarthshine);
    fragColor = vec4(c, a);
}
"""


class DiskLayer(object):
    """A body drawn as a disk: right/up axes from a pole direction."""

    def _axes(self, view, fs, d_j2k, pole_j2k):
        j2k_to_cam = (J2000_TO_M50.T @ fs.C @ view.basis).T
        u = pole_j2k - np.dot(pole_j2k, d_j2k) * d_j2k
        if np.linalg.norm(u) < 1e-9:
            u = np.array([0.0, 0.0, 1.0]) - d_j2k[2] * d_j2k
        u = unit(u)
        r = np.cross(d_j2k, u)
        return j2k_to_cam, r, u

    def _uniforms(self, U, view, j2k_to_cam, d, r, u, ang_radius):
        f32 = np.float32
        GL.glUniform3fv(U["uD"], 1, (j2k_to_cam @ d).astype(f32))
        GL.glUniform3fv(U["uR"], 1, (j2k_to_cam @ r).astype(f32))
        GL.glUniform3fv(U["uU"], 1, (j2k_to_cam @ u).astype(f32))
        GL.glUniform1f(U["uTanR"], math.tan(ang_radius))
        GL.glUniform2f(U["uTan"], view.tanX, view.tanY)

    @staticmethod
    def _draw():
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)    # opaque: hides stars
        GL.glDrawArrays(GL.GL_TRIANGLE_STRIP, 0, 4)
        GL.glDisable(GL.GL_BLEND)


class SunLayer(DiskLayer):
    RADIANCE = 1.0e4                     # far past white at any exposure

    def draw(self, res, view, fs):
        if fs.sky is None:
            return
        v = fs.sky.pos['sun'] - fs.r_j2k
        dist = np.linalg.norm(v)
        d = v / dist
        m, r, u = self._axes(view, fs, d, np.array([0.0, 0.0, 1.0]))
        GL.glUseProgram(res.sunProg)
        self._uniforms(res.sunU, view, m, d, r, u, math.asin(R_SUN / dist))
        GL.glUniform3f(res.sunU["uColor"], self.RADIANCE, self.RADIANCE, self.RADIANCE)
        self._draw()


class MoonLayer(DiskLayer):
    # Shown as the eye sees it, adapted to the Moon itself rather than to the
    # stars: a full Moon is bright but keeps its markings at any exposure.
    GAIN = 0.8
    EARTHSHINE = 0.004                   # at a full Earth (a new Moon)

    def draw(self, res, view, fs):
        if fs.sky is None:
            return
        moon, sun = fs.sky.pos['moon'], fs.sky.pos['sun']
        v = moon - fs.r_j2k
        dist = np.linalg.norm(v)
        d = v / dist
        m, r, u = self._axes(view, fs, d, moon_pole(fs.unix))
        GL.glUseProgram(res.moonProg)
        U = res.moonU
        self._uniforms(U, view, m, d, r, u, math.asin(R_MOON / dist))
        f32 = np.float32
        GL.glUniform3fv(U["uDw"], 1, d.astype(f32))
        GL.glUniform3fv(U["uRw"], 1, r.astype(f32))
        GL.glUniform3fv(U["uUw"], 1, u.astype(f32))
        GL.glUniform3fv(U["uMoon"], 1, moon.astype(f32))
        GL.glUniform3fv(U["uSun"], 1, sun.astype(f32))
        GL.glUniform1f(U["uGain"], self.GAIN)
        # The Earth's phase seen from the Moon is the complement of the Moon's.
        cos_phase = np.dot(unit(sun - moon), unit(-moon))
        GL.glUniform1f(U["uEarthshine"], self.EARTHSHINE * 0.5 * (1.0 + cos_phase))
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, res.moonTex)
        GL.glUniform1i(U["uTex"], 0)
        self._draw()


def moon_pole(unix):
    """The Moon's north pole, J2000 (IAU WGCCRE, secular terms only: the
    periodic ones are under 4 deg and only turn the image a little)."""
    T = (unix - UNIX_J2000) / (36525.0 * 86400.0)
    a, d = (269.9949 + 0.0031 * T) * D2R, (66.5392 + 0.0130 * T) * D2R
    return np.array([math.cos(d) * math.cos(a), math.cos(d) * math.sin(a), math.sin(d)])


class PointLayer(object):
    """Points through the star program: a shared buffer of
    (J2000 direction, magnitude, linear colour) and a vertex array per view."""
    MAG_REF = 3.0                       # just fills its core at EV 0
    CUT = 1e-3                          # skip points fainter than this, relative
    MAX_GLARE_DEG = 0.1                 # a bright point never grows past this across
    GROW_EXP, GROW_MAX = 0.2, 3.5       # a point's size grows as brightness^0.2, to 3.5 cores across

    def __init__(self, exposure, key):
        self.exposure = exposure
        self.key = key

    def draw_points(self, res, view, fs, vbo, count):
        vao = view.pointVaos.get(self.key)
        if vao is None:
            vao = view.pointVaos[self.key] = GL.glGenVertexArrays(1)
            GL.glBindVertexArray(vao)
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, vbo)
            for name, size, off in (("aDir", 3, 0), ("aMag", 1, 3), ("aCol", 3, 4)):
                loc = GL.glGetAttribLocation(res.starProg, name)
                GL.glEnableVertexAttribArray(loc)
                GL.glVertexAttribPointer(loc, size, GL.GL_FLOAT, GL.GL_FALSE, 28,
                                         GL.ctypes.c_void_p(4 * off))
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, 0)
        u = res.starU
        GL.glUseProgram(res.starProg)
        j2k_to_cam = (J2000_TO_M50.T @ fs.C @ view.basis).T
        GL.glUniformMatrix3fv(u["uJ2kToCam"], 1, GL.GL_TRUE, j2k_to_cam.astype(np.float32))
        GL.glUniform2f(u["uTan"], view.tanX, view.tanY)
        GL.glUniform1f(u["uMagRef"], self.MAG_REF + 2.5 * math.log10(self.exposure.factor))
        core = STAR_CORE['f']
        GL.glUniform1f(u["uCore"], core * view.devicePixelRatioF())
        GL.glUniform1f(u["uFlux"], STAR_CORE['gain'] * 4.0 / (core + 1.0) ** 2)   # the same total light as the standard core (1.0), times the gain
        GL.glUniform1f(u["uCut"], self.CUT)
        GL.glUniform1f(u["uGrowExp"], self.GROW_EXP)
        GL.glUniform1f(u["uGrowMax"], self.GROW_MAX)
        # a bright point's glare is limited in ANGLE, not pixels: a planet is under an arcminute, and a blob
        # of the Moon's size (0.5 deg) is not what an eye sees of Venus
        GL.glUniform1f(u["uMaxPx"], max(2.0, math.radians(self.MAX_GLARE_DEG) * (view.view_size()[0] / 2.0) / view.tanX
                                           * view.devicePixelRatioF()))
        GL.glEnable(GL.GL_PROGRAM_POINT_SIZE)
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_ONE, GL.GL_ONE)
        GL.glBindVertexArray(vao)
        GL.glDrawArrays(GL.GL_POINTS, 0, count)
        GL.glBindVertexArray(view.vao)
        GL.glDisable(GL.GL_BLEND)


class StarLayer(PointLayer):
    def __init__(self, exposure):
        super().__init__(exposure, 'stars')

    def draw(self, res, view, fs):
        if fs.unix is not None:
            res.set_star_epoch(2000.0 + (fs.unix - UNIX_J2000) / (365.25 * 86400.0))
        self.draw_points(res, view, fs, res.starVbo, res.starCount)


class PlanetLayer(PointLayer):
    """Venus, Mars, Jupiter and Saturn: points like the stars (at 10-40
    arcsec they are under a pixel), by their magnitudes, in Ron's colours."""

    def __init__(self, exposure):
        super().__init__(exposure, 'planets')
        self.colors = []
        for _, _, h in PLANETS:
            c = srgb_hex_to_linear(h)
            self.colors.append(c / np.dot(c, [0.2126, 0.7152, 0.0722]))

    def draw(self, res, view, fs):
        if fs.sky is None:
            return
        data = np.empty((len(PLANETS), 7), np.float32)
        for i, (name, _, _) in enumerate(PLANETS):
            data[i, 0:3] = unit(fs.sky.pos[name] - fs.r_j2k)
            data[i, 3] = fs.sky.mag[name]
            data[i, 4:7] = self.colors[i]
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, res.planetVbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, data.nbytes, data, GL.GL_DYNAMIC_DRAW)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, 0)
        self.draw_points(res, view, fs, res.planetVbo, len(PLANETS))


# --------------------------------------------------------------------------
# The Earth and its atmosphere.  One full-screen pass per view: each pixel's
# ray is intersected with PASS's ellipsoid (Fischer 1960: a = 6378166 m, f = 1/298.3) in
# PASS's Earth-fixed frame (TRU1's M50 -> Earth-fixed matrix), and the
# atmosphere along it is integrated: Rayleigh, Mie and ozone, single
# scattering, the Sun's light reaching each point through a precomputed
# transmittance table (Bruneton and Neyret's parameterization).  The result
# goes to the view's Earth buffers, a colour and the atmosphere's own
# transmittance; the final pass shows the sky through that transmittance and
# adds the colour, so stars, the Sun and the Moon dim and redden toward the
# limb.  (Dual-source blending would do it in one pass, but Apple's OpenGL on
# Metal falls back to software for it.)
# The same code serves later for views from inside the atmosphere.

# PASS's ellipsoid, CGNCOM.hal:109 (a 20,925,741.4698 ft, f 1/298.3), the SAME figure vehdyn.c uses for every position, height and ground
# (since a092abf09: it had used WGS-84's 6378137 m, 95 ft smaller, and this file the same).  test_earth_constants.py fails if they differ.
EARTH_A = 20925741.4698 * 0.3048
EARTH_F = 1.0 / 298.3
EARTH_B = EARTH_A * (1.0 - EARTH_F)
ATMOS_TOP = 100e3                     # m above the ellipsoid
# The moonless terrain glow is brighter from orbit (NIGHT_AMB_HIGH) than near the ground (EarthLayer.NIGHT_AMB, the landing
# site): the same glow that is a hint of land from 400 km is too much on the approach.
NIGHT_AMB_HIGH = float(os.environ.get("NSTS_NIGHT_TERRAIN_HIGH", "0.3"))
NIGHT_ALT_LO_KM, NIGHT_ALT_HI_KM = 15.0, 80.0
RAYLEIGH = np.array([5.802e-6, 13.558e-6, 33.1e-6])     # scattering, 1/m
RAYLEIGH_H = 8000.0
MIE_SCAT, MIE_EXT, MIE_H, MIE_G = 3.996e-6, 4.440e-6, 1200.0, 0.8
OZONE = np.array([0.650e-6, 1.881e-6, 0.085e-6])        # absorption, 1/m
TRANS_W, TRANS_H = 256, 64


def height_above_ellipsoid(r):
    """Height (m) of Earth-fixed r above PASS's ellipsoid (Bowring, one step:
    good to millimetres from the ground to orbit)."""
    e2 = 1.0 - (EARTH_B / EARTH_A) ** 2
    ep2 = (EARTH_A / EARTH_B) ** 2 - 1.0
    p = math.hypot(r[0], r[1])
    th = math.atan2(r[2] * EARTH_A, p * EARTH_B)
    lat = math.atan2(r[2] + ep2 * EARTH_B * math.sin(th) ** 3, p - e2 * EARTH_A * math.cos(th) ** 3)
    N = EARTH_A / math.sqrt(1.0 - e2 * math.sin(lat) ** 2)
    if abs(lat) < 1.0:
        return p / math.cos(lat) - N
    return r[2] / math.sin(lat) - N * (1.0 - e2)


def transmittance_table():
    """Transmittance to the top of the atmosphere, over (mu, r) in Bruneton
    and Neyret's mapping, RGB float32, rows by r."""
    Rg, Rt = EARTH_A, EARTH_A + ATMOS_TOP
    H = math.sqrt(Rt * Rt - Rg * Rg)
    xm = (np.arange(TRANS_W) + 0.5) / TRANS_W
    xr = (np.arange(TRANS_H) + 0.5) / TRANS_H
    rho = (H * xr)[:, None]
    r = np.sqrt(rho * rho + Rg * Rg)
    dmin, dmax = Rt - r, rho + H
    d = dmin + xm[None, :] * (dmax - dmin)
    mu = np.clip(np.where(d == 0, 1.0, (H * H - rho * rho - d * d) / (2 * r * d)), -1, 1)
    n = 500
    s = (np.arange(n) + 0.5) / n
    t = d[..., None] * s                                   # (h, w, n)
    rr = np.sqrt(r[..., None] ** 2 + t * t + 2 * r[..., None] * mu[..., None] * t)
    h = rr - Rg
    ds = (d / n)[..., None]
    tr = (np.exp(-h / RAYLEIGH_H) * ds).sum(-1)
    tm = (np.exp(-h / MIE_H) * ds).sum(-1)
    to = (np.clip(1 - np.abs(h - 25e3) / 15e3, 0, None) * ds).sum(-1)
    tau = (RAYLEIGH * tr[..., None] + MIE_EXT * tm[..., None] + OZONE * to[..., None])
    return np.exp(-tau).astype(np.float32)


# THE SEA'S ROUGHNESS FOR THE SUN'S AND MOON'S GLINT: the Blinn exponent of the reflection lobe (large = a calm sea, a narrow lobe) and its peak
# (this / pi, in the units of land's brightness).  Cox-Munk: the mean-square wave slope is 0.003 + 0.00512 U (U the wind, m/s), and an exponent
# of about 2 / slope^2: 200 is a calm 1.4 m/s, 60 a breeze of 6.  Settable for trying: NSTS_GLINT_EXP, NSTS_GLINT_PEAK.
GLINT_EXP = "%g" % float(os.environ.get("NSTS_GLINT_EXP", "200"))
GLINT_PEAK = "%g" % float(os.environ.get("NSTS_GLINT_PEAK", "8"))

EARTH_FS = """
#version 410 core
in vec2 vNdc;
layout(location = 0) out vec4 fragColor;
layout(location = 1) out vec4 fragTrans;     // what is behind passes x this
uniform mat3 uCamToEF;
uniform vec3 uOrigin;           // the eye, Earth-fixed, m
uniform vec3 uSun;              // the Sun's direction, Earth-fixed
uniform vec2 uTan;
uniform sampler2D uDay, uNight, uTrans, uWater;
uniform float uSunE, uNightGain, uLit, uMoonGain, uNightAmb;
uniform sampler2DArray uBm;         // the 500 m Blue Marble quarter tiles resident (FineEarth), a layer each
uniform int uBmAny;                 // any resident at all
uniform int uBmLayer[32];
uniform sampler2DArray uNl;         // the 500 m city lights quarter tiles resident (FineLights), a layer each
uniform int uNlAny;
uniform int uNlLayer[32];           // as uBmLayer
uniform sampler2DArray uOsm;        // night lights from OpenStreetMap near a site: 8-bit grey, display-referred; layer 0 the near picture, layer 1 the far
uniform vec4 uOsmBox;               // the near picture's west, east, south, north in degrees; east = west when there is none
uniform vec4 uOsmBoxFar;            // the far picture's (three times the width, the same pixels); east = west when there is none           // the layer holding quarter row * 8 + column (45 degrees square; rows from the north, columns from 180 W), or -1
uniform vec3 uFloodPos[8];          // the Shuttle Landing Facility's xenon floodlights, site east-north-up (m)
uniform vec3 uFloodAim[8];
uniform float uFloodCd, uFloodExp, uFloodGain;
uniform vec3 uPadPos[8];            // the launch pad's xenon searchlights, site east-north-up (m)
uniform vec3 uPadAim[8];
uniform float uPadCdv[8];           // each cluster's peak candela (0: no cluster in that slot)
uniform float uPadExp, uPadOn;
uniform int uFloodOn;
uniform vec3 uMoonEF;           // the Moon, Earth-fixed, m (its shadow: solar eclipses; moonlight)
uniform float uCTop, uCGround;  // |eye|^2 - radius^2, atmosphere top and ground (scaled space)
// A landing site's imagery: four nested rings, finest first.  Rings 0 and 1
// are placed from the eye's offset from the site (east, north, up; metres,
// from the CPU in double precision), exact to centimetres near the ground;
// rings 2 and 3, hundreds of kilometres across, by latitude and longitude.
uniform int uSiteOn;
uniform vec3 uCamEnu;
uniform mat3 uEfToEnu;
uniform vec4 uRingNear[2];      // u, v at the site; du/dEast, dv/dNorth (per m)
uniform vec4 uRingFar[2];       // lon0, lat0, lon1, lat1 (radians)
uniform sampler2D uRing0, uRing1, uRing2, uRing3;
// Fine patches (the runway at rollout, the launch pads): up to three, placed as rings 0-1.
uniform int uPatchCount;
uniform vec4 uPatch[3];         // as uRingNear
uniform sampler2D uPatch0, uPatch1, uPatch2;
// The ground's heights (m from the site's height), on rings 0-2's footprints
// (layers 0-2) and under some patches (uPatchHgt: a layer of uHgtP, or -1).
uniform int uHgtOn;
uniform sampler2DArray uHgt, uHgtP;
uniform int uPatchHgt[3];
uniform vec3 uSiteEF;           // the site, Earth-fixed (float: ring 2's placing only)
uniform float uSeaH;            // sea level above the ellipsoid there, m (the heights' zero)
uniform float uSiteH;           // the site's height above sea level, m
uniform vec2 uInvR;             // 1 / (2 x the radii of curvature east and north), at the site
uniform float uHgtMax;          // the highest ground, m from the site's height
// The runway's pavement where the site has no aerial photograph (a TAL site on Sentinel-2's 10 m pixels): drawn from PASS's own thresholds.
uniform vec4 uRwyA;             // centre east, north (m from the site); the unit vector along the runway, east, north
uniform vec4 uRwyB;             // half length of the pavement incl. overruns, half width, shoulder width, half the threshold-to-threshold length (0: none)
uniform vec4 uRwyC;             // 1 = concrete (the photograph's pavement is kept, only the paint is drawn); the designator at the -along end: digit, digit, letter (0 none, 1 L, 2 R, 3 C)
uniform vec4 uRwyD;             // the designator at the +along end: digit, digit, letter, (unused)
const float PI = 3.14159265358979;
const float R_SUN = 6.957e8, R_MOON = 1.7374e6, AU = 1.495978707e11;
// The fraction of a disk of angular radius a uncovered by a disk of radius b,
// their centres sep apart (small angles, flat geometry).
float uncovered(float a, float b, float sep) {
    if (sep >= a + b) return 1.0;
    if (sep <= b - a) return 0.0;
    if (sep <= a - b) return 1.0 - (b * b) / (a * a);
    float a2 = a * a, b2 = b * b;
    float x = (sep * sep + a2 - b2) / (2.0 * sep);
    float y = sep - x;
    float area = a2 * acos(clamp(x / a, -1.0, 1.0)) - x * sqrt(max(a2 - x * x, 0.0))
               + b2 * acos(clamp(y / b, -1.0, 1.0)) - y * sqrt(max(b2 - y * y, 0.0));
    return 1.0 - area / (PI * a2);
}
const float A = """ + repr(EARTH_A) + """, K = """ + repr(EARTH_A / EARTH_B) + """;
const float E2 = """ + repr(1.0 - (EARTH_B / EARTH_A) ** 2) + """;
const float RG = A, RT = A + """ + repr(ATMOS_TOP) + """;
const vec3 B_R = vec3(""" + ", ".join(repr(float(x)) for x in RAYLEIGH) + """);
const vec3 B_O = vec3(""" + ", ".join(repr(float(x)) for x in OZONE) + """);
const float B_MS = """ + repr(MIE_SCAT) + """, B_ME = """ + repr(MIE_EXT) + """;
const float H_R = """ + repr(RAYLEIGH_H) + """, H_M = """ + repr(MIE_H) + """, G = """ + repr(MIE_G) + """;

// Bicubic B-spline in four bilinear taps (Sigg and Hadwiger, GPU Gems 2 ch. 20).
vec3 bicubic(sampler2D t, vec2 uv) {
    vec2 size = vec2(textureSize(t, 0));
    vec2 p = uv * size - 0.5;
    vec2 f = fract(p);
    p -= f;
    vec4 nx = vec4(1.0, 2.0, 3.0, 4.0) - f.x, ny = vec4(1.0, 2.0, 3.0, 4.0) - f.y;
    vec4 sx = nx * nx * nx, sy = ny * ny * ny;
    vec4 wx = vec4(sx.x, sx.y - 4.0 * sx.x, sx.z - 4.0 * sx.y + 6.0 * sx.x, 0.0);
    wx.w = 6.0 - wx.x - wx.y - wx.z;
    vec4 wy = vec4(sy.x, sy.y - 4.0 * sy.x, sy.z - 4.0 * sy.y + 6.0 * sy.x, 0.0);
    wy.w = 6.0 - wy.x - wy.y - wy.z;
    vec4 c = p.xxyy + vec2(-0.5, 1.5).xyxy;
    vec4 s = vec4(wx.xz + wx.yw, wy.xz + wy.yw);
    vec4 o = (c + vec4(wx.yw, wy.yw) / s) / size.xxyy;
    vec3 a = textureLod(t, o.xz, 0.0).rgb, b = textureLod(t, o.yz, 0.0).rgb;
    vec3 d = textureLod(t, o.xw, 0.0).rgb, e = textureLod(t, o.yw, 0.0).rgb;
    float tx = s.x / (s.x + s.y), ty = s.z / (s.z + s.w);
    return mix(mix(e, d, tx), mix(b, a, tx), ty);
}

vec3 bicubicArr(sampler2DArray t, vec2 uv, float layer) {      // bicubic() for one layer of an array texture (the 500 m lights' quarter tiles)
    vec2 size = vec2(textureSize(t, 0).xy);
    vec2 p = uv * size - 0.5;
    vec2 f = fract(p);
    p -= f;
    vec4 nx = vec4(1.0, 2.0, 3.0, 4.0) - f.x, ny = vec4(1.0, 2.0, 3.0, 4.0) - f.y;
    vec4 sx = nx * nx * nx, sy = ny * ny * ny;
    vec4 wx = vec4(sx.x, sx.y - 4.0 * sx.x, sx.z - 4.0 * sx.y + 6.0 * sx.x, 0.0);
    wx.w = 6.0 - wx.x - wx.y - wx.z;
    vec4 wy = vec4(sy.x, sy.y - 4.0 * sy.x, sy.z - 4.0 * sy.y + 6.0 * sy.x, 0.0);
    wy.w = 6.0 - wy.x - wy.y - wy.z;
    vec4 c = p.xxyy + vec2(-0.5, 1.5).xyxy;
    vec4 s = vec4(wx.xz + wx.yw, wy.xz + wy.yw);
    vec4 o = (c + vec4(wx.yw, wy.yw) / s) / size.xxyy;
    vec3 a = textureLod(t, vec3(o.xz, layer), 0.0).rgb, b = textureLod(t, vec3(o.yz, layer), 0.0).rgb;
    vec3 d = textureLod(t, vec3(o.xw, layer), 0.0).rgb, e = textureLod(t, vec3(o.yw, layer), 0.0).rgb;
    float tx = s.x / (s.x + s.y), ty = s.z / (s.z + s.w);
    return mix(mix(e, d, tx), mix(b, a, tx), ty);
}

float ringWeight(vec2 uv) {     // 1 inside, fading to 0 over the outer 4% to the edge
    vec2 e = min(uv, 1.0 - uv);
    return smoothstep(0.0, 0.04, min(e.x, e.y));
}

// A map of the Earth: mipmapped as usual, but bicubic where it is magnified
// (a texel wider than a pixel, low over the ground), so it blurs softly
// instead of showing its texels.
vec3 earthSample(sampler2D t, vec2 uv, vec2 gx, vec2 gy) {
    vec2 size = vec2(textureSize(t, 0));
    float texelsPerPixel = max(length(gx * size), length(gy * size));
    vec3 m = textureGrad(t, uv, gx, gy).rgb;
    if (texelsPerPixel >= 1.0) return m;
    return mix(bicubic(t, uv), m, smoothstep(0.5, 1.0, texelsPerPixel));
}

// The 500 m Blue Marble where its quarter tile (45 degrees square) is resident, the ordinary map elsewhere.
vec3 bmFine(vec3 coarse, float lon, float lat, vec2 gx, vec2 gy) {
    if (uBmAny == 0) return coarse;
    float lonD = degrees(lon) + 180.0;
    float fromN = 90.0 - degrees(lat);
    int col = int(clamp(floor(lonD / 45.0), 0.0, 7.0));
    int row = int(clamp(floor(fromN / 45.0), 0.0, 3.0));
    int layer = uBmLayer[row * 8 + col];
    if (layer < 0) return coarse;
    // Where a pixel already spans more than a texel of the ordinary 16384 x 8192 map (high up, the limb, a sideways view) the 500 m map adds nothing,
    // and the lookup is skipped -- the pixels that need it are the ones under the Orbiter (the owner saw ~10 frames/s with it on every pixel).
    float cpp = max(length(gx * vec2(16384.0, 8192.0)), length(gy * vec2(16384.0, 8192.0)));
    if (cpp > 1.25) return coarse;
    vec2 uv = vec2((lonD - 45.0 * float(col)) / 45.0, (fromN - 45.0 * float(row)) / 45.0);
    vec2 scale = vec2(8.0, 4.0);                                     // the coarse map's whole 360 x 180 degrees to this quarter
    vec3 f = textureGrad(uBm, vec3(uv, float(layer)), gx * scale, gy * scale).rgb;   // one trilinear fetch: no bicubic on the fine map (its texel is 417 m)
    return mix(f, coarse, smoothstep(0.8, 1.25, cpp));              // fades in over the coarse map's magnified range: no seam
}

// The 500 m city lights where their quarter tile is resident, the 3 km map (uNight) elsewhere.  The same lookup as bmFine, against the night map's size.
vec3 nlFine(vec3 coarse, float lon, float lat, vec2 gx, vec2 gy) {
    if (uNlAny == 0) return coarse;
    float lonD = degrees(lon) + 180.0;
    float fromN = 90.0 - degrees(lat);
    int col = int(clamp(floor(lonD / 45.0), 0.0, 7.0));
    int row = int(clamp(floor(fromN / 45.0), 0.0, 3.0));
    int layer = uNlLayer[row * 8 + col];
    if (layer < 0) return coarse;
    vec2 csize = vec2(textureSize(uNight, 0));
    float cpp = max(length(gx * csize), length(gy * csize));        // texels of the 3 km map a pixel spans
    if (cpp > 1.25) return coarse;                                   // nothing to add from above that
    vec2 uv = vec2((lonD - 45.0 * float(col)) / 45.0, (fromN - 45.0 * float(row)) / 45.0);
    vec2 scale = vec2(8.0, 4.0);
    vec3 f = textureGrad(uNl, vec3(uv, float(layer)), gx * scale, gy * scale).rgb;
    // Magnified (a texel is 463 m: the pad, the runway, a low approach) the bilinear fetch shows the lights as hard-edged squares: the smooth B-spline instead
    vec2 nsize = vec2(textureSize(uNl, 0).xy);
    float tpp = max(length(gx * scale * nsize), length(gy * scale * nsize));
    if (tpp < 1.0) f = mix(bicubicArr(uNl, uv, float(layer)), f, smoothstep(0.5, 1.0, tpp));
    return mix(f, coarse, smoothstep(0.8, 1.25, cpp));
}

// OpenStreetMap's lights where there are any (the picture was made to carry Black Marble's own radiance at 500 m, so it replaces it), fading out over 1 km at its edge.
vec3 osmLights(vec3 coarse, float lon, float lat, vec2 gx, vec2 gy) {
    float lonD = degrees(lon), latD = degrees(lat);
    vec3 result = coarse;
    for (int k = 0; k < 2; k++) {                       // the far picture, then the near over it
        vec4 b = k == 0 ? uOsmBoxFar : uOsmBox;
        if (b.y <= b.x) continue;
        float inside = min(min(lonD - b.x, b.y - lonD), min(latD - b.z, b.w - latD));
        if (inside <= 0.0) continue;
        vec2 uv = vec2((lonD - b.x) / (b.y - b.x), (b.w - latD) / (b.w - b.z));
        vec2 sc = vec2(360.0 / (b.y - b.x), 180.0 / (b.w - b.z));
        float g = textureGrad(uOsm, vec3(uv, float(1 - k)), gx * sc, gy * sc).r;
        vec3 c = clamp(vec3(g) * vec3(1.111, 1.016, 0.875), 0.0, 1.0);        // the warm white of the other lights maps (convert_bm500.py LIGHTS_TINT)
        float edge = (b.y - b.x) * 0.02;                                       // fades out over 2% of the box at its edge (2 km near, 6 km far)
        result = mix(result, pow(c, vec3(2.2)), smoothstep(0.0, edge, inside));
    }
    return result;
}

vec3 ringSample(sampler2D t, vec2 uv, float w, vec3 under) {
    vec2 gx = dFdx(uv), gy = dFdy(uv);
    if (w <= 0.0) return under;
    return mix(under, earthSample(t, uv, gx, gy), w);
}

// Rings 1-3 are Sentinel-2's 2016 mosaic, whose open sea is blotched by its
// cloud masking: over water they give way to Blue Marble's plain ocean (the
// NAIP of ring 0 and the patches is kept; its shore water is good).
// A white stripe: 1 where |x - c| < w/2, antialiased over the pixel's footprint pix.
float stripe(float x, float c, float w, float pix) {
    return smoothstep(0.5 * w + pix, 0.5 * w - pix, abs(x - c));
}


// A 5x7 dot-matrix font for the runway designators: digits 0-9, then 10 = L, 11 = R, 12 = C.  Row 0 is the top; bit 4 the left column.
const int FONT[91] = int[91](
    14,17,19,21,25,17,14,   4,12,4,4,4,4,14,   14,17,1,2,4,8,31,   30,1,1,14,1,1,30,   2,6,10,18,31,2,2,
    31,16,30,1,1,17,14,   6,8,16,30,17,17,14,   31,1,2,4,8,8,8,   14,17,17,14,17,17,14,   14,17,17,15,1,2,12,
    16,16,16,16,16,16,31,   30,17,17,30,20,18,17,   15,16,16,16,16,16,15);
float glyphAt(int g, vec2 cell) {                  // cell: x 0..5 to the right, y 0..7 down; 1 where the glyph is painted
    if (cell.x < 0.0 || cell.x >= 5.0 || cell.y < 0.0 || cell.y >= 7.0) return 0.0;
    int bits = FONT[g * 7 + int(cell.y)];
    return float((bits >> (4 - int(cell.x))) & 1);
}
// The runway designator as a pilot landing there reads it: f metres in from the threshold, q to the pilot's right.  Numerals 18 m tall
// (60 ft) 8.5 m wide, the letter below them (nearer the pilot).
float designator(float f, float q, vec3 dg) {
    const float cw = 1.7, ch = 2.6;                  // cell width, height (m)
    float m = 0.0;
    float fn = 69.0, fl = 45.0;                      // the nearer edge of the numerals, of the letter
    // numerals: two glyphs side by side, centred
    for (int k = 0; k < 2; k++) {
        float q0 = (k == 0 ? -10.25 : 1.75);
        int g = int(k == 0 ? dg.x : dg.y);
        m = max(m, glyphAt(g, vec2((q - q0) / cw, (fn + 7.0 * ch - f) / ch)));
    }
    int lt = int(dg.z);
    if (lt > 0) m = max(m, glyphAt(9 + lt, vec2((q + 4.25) / cw, (fl + 7.0 * ch - f) / ch)));
    return m;
}

// THE RUNWAY, crisp.  The satellite's pixels are 10 m; at a rollout's eye height they are blurry blotches that do not even join up (owner,
// 2026-12-02).  Asphalt and shoulders, the white edge lines and centreline, and the threshold bars, over whatever the imagery shows.
vec3 runwaySurface(vec3 albedo, vec3 enu) {
    if (uRwyB.x <= 0.0) return albedo;
    vec2 d = enu.xy - uRwyA.xy;
    vec2 u = uRwyA.zw;
    float al = dot(d, u), cr = dot(d, vec2(-u.y, u.x));
    vec2 gx = vec2(dFdx(al), dFdx(cr)), gy = vec2(dFdy(al), dFdy(cr));
    float pix = max(0.04, 0.7 * max(length(gx), length(gy)));       // the pixel's footprint on the ground, m
    float hl = uRwyB.x, hw = uRwyB.y, sh = uRwyB.z, th = uRwyB.w;
    float inL = smoothstep(hl + pix, hl - pix, abs(al));
    float pave = inL * smoothstep(hw + pix, hw - pix, abs(cr));
    float shld = inL * smoothstep(hw + sh + pix, hw + sh - pix, abs(cr)) * (1.0 - pave);
    float fade = 1.0 - smoothstep(30.0, 150.0, pix);               // from high up the imagery is truer than a stripe 0.5 m wide
    vec3 asphalt = vec3(0.060, 0.060, 0.064);
    vec3 shoulder = vec3(0.150, 0.140, 0.120);
    float cf = uRwyC.x;                                              // a concrete runway keeps the photograph's pavement
    vec3 c = mix(albedo, shoulder, shld * 0.8 * (1.0 - cf));
    c = mix(c, asphalt, pave * mix(0.55, 1.0, fade) * (1.0 - cf));
    // markings only between the thresholds (the overruns carry none)
    float between = smoothstep(th + pix, th - pix, abs(al));
    float ac = abs(cr), mark = 0.0;
    mark = max(mark, stripe(ac, hw - 1.6, 0.45, pix));                                           // the edge lines
    float period = 50.0;                                                                          // a 30 m dash, a 20 m gap
    float f = mod(al + 0.5 * period, period);
    mark = max(mark, stripe(cr, 0.0, 0.9, pix) * smoothstep(-pix, pix, 30.0 - f) * smoothstep(-pix, pix, f));
    float fromThr = th - abs(al);                                                                 // metres in from the nearer threshold
    float bars = smoothstep(6.0 - pix, 6.0 + pix, fromThr) * smoothstep(36.0 + pix, 36.0 - pix, fromThr)
               * step(ac, hw - 3.0) * smoothstep(0.5 + pix / 3.6, 0.5 - pix / 3.6, fract(ac / 3.6));      // 1.8 m bars, 1.8 m gaps
    mark = max(mark, bars);
    if (cf > 0.5) {
        // aiming-point bars (305-351 m in, 9 m wide, 11 m off the centreline) and touchdown-zone pairs (152, 457, 610, 762 m)
        float ac2 = ac;
        float aim = smoothstep(305.0 - pix, 305.0 + pix, fromThr) * smoothstep(351.0 + pix, 351.0 - pix, fromThr)
                  * smoothstep(11.0 - pix, 11.0 + pix, ac2) * smoothstep(20.0 + pix, 20.0 - pix, ac2);
        mark = max(mark, aim);
        for (int i = 0; i < 4; i++) {
            float z0 = (i == 0 ? 152.0 : i == 1 ? 457.0 : i == 2 ? 610.0 : 762.0);
            float tz = smoothstep(z0 - pix, z0 + pix, fromThr) * smoothstep(z0 + 22.0 + pix, z0 + 22.0 - pix, fromThr)
                     * smoothstep(9.0 - pix, 9.0 + pix, ac2) * smoothstep(10.8 + pix, 10.8 - pix, ac2);
            tz = max(tz, smoothstep(z0 - pix, z0 + pix, fromThr) * smoothstep(z0 + 22.0 + pix, z0 + 22.0 - pix, fromThr)
                     * smoothstep(12.3 - pix, 12.3 + pix, ac2) * smoothstep(14.1 + pix, 14.1 - pix, ac2));
            mark = max(mark, tz);
        }
        // the designators: pilot's frame (f in from the threshold, q to the right) at each end
        float rt = (al < 0.0) ? -cr : cr;                           // right of a pilot landing on the nearer threshold
        float f = th - abs(al);
        vec3 dg = (al < 0.0) ? uRwyC.yzw : uRwyD.xyz;
        float dm = 0.0;
        for (int s = 0; s < 5; s++) {                                // five taps over the pixel's footprint
            vec2 o = (s == 0 ? vec2(0.0) : s == 1 ? vec2(1.0, 1.0) : s == 2 ? vec2(-1.0, 1.0) : s == 3 ? vec2(1.0, -1.0) : vec2(-1.0, -1.0)) * 0.4 * pix;
            dm += designator(f + o.x, rt + o.y, dg);
        }
        mark = max(mark, 0.2 * dm);
    }
    mark *= pave * between * fade;
    return mix(c, cf > 0.5 ? vec3(0.88, 0.88, 0.86) : vec3(0.62, 0.62, 0.60), mark);
}

vec3 siteImagery(vec3 albedo, float lon, float lat, vec3 enu, float water) {
    float land = 1.0 - water;
    if (uSiteOn == 0) return albedo;
    if (uSiteOn == 2) return runwaySurface(albedo, enu);           // a site with no imagery installed: its runway alone (BareSite)
    vec2 uv3 =vec2((lon - uRingFar[1].x) / (uRingFar[1].z - uRingFar[1].x),
                    (uRingFar[1].w - lat) / (uRingFar[1].w - uRingFar[1].y));
    vec2 uv2 = vec2((lon - uRingFar[0].x) / (uRingFar[0].z - uRingFar[0].x),
                    (uRingFar[0].w - lat) / (uRingFar[0].w - uRingFar[0].y));
    vec2 uv1 = uRingNear[1].xy + vec2(enu.x * uRingNear[1].z, -enu.y * uRingNear[1].w);
    vec2 uv0 = uRingNear[0].xy + vec2(enu.x * uRingNear[0].z, -enu.y * uRingNear[0].w);
    vec3 c = albedo;
    c = ringSample(uRing3, uv3, ringWeight(uv3) * land, c);
    c = ringSample(uRing2, uv2, ringWeight(uv2) * land, c);
    c = ringSample(uRing1, uv1, ringWeight(uv1) * land, c);
    c = ringSample(uRing0, uv0, ringWeight(uv0), c);
    if (uPatchCount > 0) {
        vec2 uvP = uPatch[0].xy + vec2(enu.x * uPatch[0].z, -enu.y * uPatch[0].w);
        c = ringSample(uPatch0, uvP, ringWeight(uvP), c);
    }
    if (uPatchCount > 1) {
        vec2 uvP = uPatch[1].xy + vec2(enu.x * uPatch[1].z, -enu.y * uPatch[1].w);
        c = ringSample(uPatch1, uvP, ringWeight(uvP), c);
    }
    if (uPatchCount > 2) {
        vec2 uvP = uPatch[2].xy + vec2(enu.x * uPatch[2].z, -enu.y * uPatch[2].w);
        c = ringSample(uPatch2, uvP, ringWeight(uvP), c);
    }
    return runwaySurface(c, enu);
}

// The ground's height at a point (east, north, up from the site; m from the
// site's height): the finest map there, blended at the rings' edges as the
// imagery is; sea level beyond ring 2.
float terrain(vec3 enu) {
    vec3 ef = uSiteEF + transpose(uEfToEnu) * enu;
    float lon = atan(ef.y, ef.x), lat = atan(ef.z, (1.0 - E2) * length(ef.xy));
    vec2 uv2 = vec2((lon - uRingFar[0].x) / (uRingFar[0].z - uRingFar[0].x),
                    (uRingFar[0].w - lat) / (uRingFar[0].w - uRingFar[0].y));
    vec2 uv1 = uRingNear[1].xy + vec2(enu.x * uRingNear[1].z, -enu.y * uRingNear[1].w);
    vec2 uv0 = uRingNear[0].xy + vec2(enu.x * uRingNear[0].z, -enu.y * uRingNear[0].w);
    float h = uSeaH - uSiteH;
    h = mix(h, textureLod(uHgt, vec3(uv2, 2.0), 0.0).r, ringWeight(uv2));
    h = mix(h, textureLod(uHgt, vec3(uv1, 1.0), 0.0).r, ringWeight(uv1));
    h = mix(h, textureLod(uHgt, vec3(uv0, 0.0), 0.0).r, ringWeight(uv0));
    for (int i = 0; i < 3; i++) {
        if (i >= uPatchCount || uPatchHgt[i] < 0) continue;
        vec2 uvP = uPatch[i].xy + vec2(enu.x * uPatch[i].z, -enu.y * uPatch[i].w);
        h = mix(h, textureLod(uHgtP, vec3(uvP, float(uPatchHgt[i])), 0.0).r, ringWeight(uvP));
    }
    return h;
}

// The ray's height over the site's level: up, plus the ground's fall away
// from the tangent plane with distance.
float rayHeight(vec3 p) {
    return p.z + p.x * p.x * uInvR.x + p.y * p.y * uInvR.y;
}

// Where the ray from the eye (uCamEnu) along dE (east, north, up) meets the
// ground, no farther than tFar (m): a march, its steps no longer than the gap
// to the ground could close in (ground slopes to 1:2.5, or ~2% of the range),
// then bisection.  The slope there (dh/dEast, dh/dNorth) for the shading.
bool terrainHit(vec3 dE, float tFar, out float tHit, out vec2 slope) {
    float t = 0.0, tPrev = 0.0;
    tHit = 0.0;
    slope = vec2(0.0);
    vec3 p = uCamEnu;
    // BELOW THE MAP BY A LITTLE (a rollout's wheels on a ground the elevation data draws a metre or three too high): LIFT the camera onto it
    // rather than drop the terrain, which drew the ground at sea level and put the Orbiter "a few hundred feet in the air looking down at
    // the end of the runway" (owner, 2026-12-02).  Really below it (more than 40 m): a map error, ignored as before.
    float lift = max(0.0, terrain(p) - rayHeight(p) + 2.0);
    if (lift > 40.0) return false;
    bool hit = false;
    // 480 steps: a ray skimming flat ground only grows its step by 2% (about 25 m at the 50th step), so 200 steps gave up near 500 m and the
    // far terrain was drawn as sea level in haze: from a rollout's eye height, slivers of sky between the lakebed and floating hills (owner, 2026-12-16).
    for (int i = 0; i < 480; i++) {
        p = uCamEnu + t * dE;
        float hr = rayHeight(p), gap = hr - (terrain(p) - lift);
        if (gap < 0.0) { hit = true; break; }
        float dU = dE.z + 2.0 * (p.x * dE.x * uInvR.x + p.y * dE.y * uInvR.y);
        if ((hr > uHgtMax && dU >= 0.0) || t > tFar) return false;
        tPrev = t;
        t += max(gap / (0.4 + max(-dU, 0.0)), max(0.5, 0.02 * t));
    }
    if (!hit) return false;
    float lo = tPrev, hi = t;
    for (int i = 0; i < 8; i++) {
        float mid = 0.5 * (lo + hi);
        vec3 q = uCamEnu + mid * dE;
        if (rayHeight(q) - (terrain(q) - lift) < 0.0) hi = mid; else lo = mid;
    }
    tHit = 0.5 * (lo + hi);
    vec3 q = uCamEnu + tHit * dE;
    float e = clamp(0.002 * tHit, 2.0, 300.0);
    slope = vec2(terrain(q + vec3(e, 0.0, 0.0)) - terrain(q - vec3(e, 0.0, 0.0)),
                 terrain(q + vec3(0.0, e, 0.0)) - terrain(q - vec3(0.0, e, 0.0))) / (2.0 * e);
    return true;
}

vec3 transmittance(float r, float mu) {     // to the top of the atmosphere
    float H = sqrt(RT * RT - RG * RG);
    float rho = sqrt(max(r * r - RG * RG, 0.0));
    float d = max(-r * mu + sqrt(max(r * r * (mu * mu - 1.0) + RT * RT, 0.0)), 0.0);
    float dmin = RT - r, dmax = rho + H;
    vec2 uv = vec2((d - dmin) / max(dmax - dmin, 1.0), rho / H);
    uv = 0.5 / vec2(""" + "%d.0, %d.0" % (TRANS_W, TRANS_H) + """) + uv * (1.0 - 1.0 / vec2(""" + "%d.0, %d.0" % (TRANS_W, TRANS_H) + """));
    return texture(uTrans, uv).rgb;
}

// Sunlight reaching radius r at cos(zenith angle of the Sun) mu: through the
// air, and fading out as the Sun's disk (0.27 deg) sets behind the Earth.
vec3 sunlight(float r, float mu) {
    float muH = -sqrt(max(1.0 - (RG / r) * (RG / r), 0.0));
    return transmittance(r, mu) * smoothstep(muH - 0.0047, muH + 0.0047, mu);
}

void main() {
    vec3 dirEF = normalize(uCamToEF * vec3(vNdc * uTan, 1.0));
    // Work where the ellipsoid is a sphere of radius A (z stretched by K).
    vec3 o = uOrigin * vec3(1.0, 1.0, K);
    vec3 d = normalize(dirEF * vec3(1.0, 1.0, K));
    vec3 sun = normalize(uSun * vec3(1.0, 1.0, K));
    float b = dot(o, d);
    float c = uCTop;                 // |o|^2 - RT^2, from the CPU in double precision
    float disc = b * b - c;
    // The ground point, wanted outside any branch for the texture gradients.
    // The near root as c / (-b + sqrt(disc)), with c = |o|^2 - RG^2 from the
    // CPU in double precision: exact to millimetres at a few metres' height,
    // where -b - sqrt(disc) loses everything to cancellation in float.
    float discG = b * b - uCGround;
    float tg = uCGround / max(-b + sqrt(max(discG, 0.0)), 1e-6);
    bool ground = discG >= 0.0 && b < 0.0 && uCGround > 0.0;
    // Near a site with its ground's heights, the ground is that (uCGround is
    // then sea level's, beyond them); scaled-space distance = true x kd.
    vec2 slope = vec2(0.0);
    if (uHgtOn == 1) {
        float kd = length(dirEF * vec3(1.0, 1.0, K));
        float tHit;
        vec2 sl;
        if (terrainHit(uEfToEnu * dirEF, ground ? tg / kd : 6.0e5, tHit, sl)) {
            tg = tHit * kd;
            ground = true;
            slope = sl;
        }
    }
    vec3 rel = max(tg, 0.0) * d * vec3(1.0, 1.0, 1.0 / K);     // eye to ground, Earth-fixed
    vec3 pg = uOrigin + rel;                                     // Earth-fixed
    float lon = atan(pg.y, pg.x);
    float lat = atan(pg.z, (1.0 - E2) * length(pg.xy));
    vec2 uv = vec2((lon + PI) / (2.0 * PI), (0.5 * PI - lat) / PI);
    vec2 gx = dFdx(uv), gy = dFdy(uv);
    gx.x -= round(gx.x);
    gy.x -= round(gy.x);
    vec3 albedo = earthSample(uDay, uv, gx, gy);
    albedo = bmFine(albedo, lon, lat, gx, gy);
    vec3 lights = osmLights(nlFine(earthSample(uNight, uv, gx, gy), lon, lat, gx, gy), lon, lat, gx, gy);
    float water = textureGrad(uWater, uv, gx, gy).r;
    albedo = siteImagery(albedo, lon, lat, uCamEnu + uEfToEnu * rel, water);
    if (disc < 0.0) discard;                       // misses the atmosphere
    float t0 = max(0.0, -b - sqrt(disc)), t1 = -b + sqrt(disc);
    if (t1 <= 0.0) discard;
    if (ground) t1 = tg;
    // In-scattering along the ray.
    float len = t1 - t0;
    int n = int(clamp(len / 25000.0, 8.0, 40.0));
    float ds = len / float(n);
    float nu = dot(d, sun);
    float pr = 3.0 / (16.0 * PI) * (1.0 + nu * nu);
    float pm = 3.0 / (8.0 * PI) * (1.0 - G * G) * (1.0 + nu * nu)
             / ((2.0 + G * G) * pow(1.0 + G * G - 2.0 * G * nu, 1.5));
    vec3 tau = vec3(0.0), inscat = vec3(0.0);
    for (int i = 0; i < n; i++) {
        vec3 p = o + (t0 + (float(i) + 0.5) * ds) * d;
        float r = length(p), h = r - RG;
        float rhoR = exp(-h / H_R), rhoM = exp(-h / H_M);
        float rhoO = max(0.0, 1.0 - abs(h - 25000.0) / 15000.0);
        vec3 ext = B_R * rhoR + B_ME * rhoM + B_O * rhoO;
        vec3 tv = exp(-(tau + 0.5 * ext * ds));
        vec3 ts = sunlight(r, dot(p, sun) / r);
        // single scattering, and a little more for the light scattered many times
        inscat += tv * ts * (B_R * rhoR * (pr + 0.02) + B_MS * rhoM * pm) * ds;
        tau += ext * ds;
    }
    vec3 trans = exp(-tau);
    vec3 color = inscat * uSunE;
    if (ground) {
        vec3 n = normalize(vec3(pg.xy, pg.z * K * K));        // geodetic normal
        mat3 enuToEf = transpose(uEfToEnu);                    // tilted by the ground's slope
        n = normalize(n - slope.x * enuToEf[0] - slope.y * enuToEf[1]);
        float mus = dot(n, uSun);
        vec3 ts = sunlight(RG, dot(normalize(o + tg * d), sun));
        vec3 toMoon = uMoonEF - pg;
        float dm = length(toMoon);
        float sep = acos(clamp(dot(toMoon / dm, uSun), -1.0, 1.0));
        ts *= uncovered(R_SUN / AU, R_MOON / dm, sep);
        // Lambertian ground (albedo / pi), in the same units as the air's light.
        vec3 direct = albedo / PI * max(mus, 0.0) * ts;
        vec3 sky = albedo / PI * vec3(0.05, 0.065, 0.09) * smoothstep(-0.12, 0.25, mus);
        // Sun glint on water: the GEBCO mask, bilinear, so coastlines stay smooth.
        vec3 hv = normalize(uSun - dirEF);
        float fres = 0.02 + 0.98 * pow(1.0 - max(dot(-dirEF, hv), 0.0), 5.0);
        // Wave slopes ~0.1 rad (Blinn exponent ~200): a peak about as bright as land.
        // NO HARD SWITCH AT THE HORIZON: the glint was cut by step(0, mus) where the Sun crosses the ground's horizon, but there `ts` (the
        // Sun's light through the air, fading over the Sun's disk) is still 0.5 and the Fresnel reflection is at its brightest -- so a
        // sunrise or sunset glint ended in a straight line (owner, 2026-12-02).  `ts` alone carries the fade.
        float spec = water * fres * pow(max(dot(n, hv), 0.0), """ + GLINT_EXP + """) * """ + GLINT_PEAK + """ / PI;
        // Moonlight, on the night side's scale with the city lights: the
        // ground lit by the Moon (its brightness by phase, Allen's lunar
        // magnitudes), and the Moon's glint on the sea.
        vec3 md = toMoon / dm;
        float mum = dot(n, md);
        float alpha = degrees(acos(clamp(-dot(md, uSun), -1.0, 1.0)));
        float phase = pow(10.0, -0.4 * (0.026 * alpha + 4.0e-9 * pow(alpha, 4.0)));
        vec3 tm = sunlight(RG, dot(normalize(o + tg * d), normalize(md * vec3(1.0, 1.0, K))));
        vec3 hm = normalize(md - dirEF);
        float fresm = 0.02 + 0.98 * pow(1.0 - max(dot(-dirEF, hm), 0.0), 5.0);
        float specm = water * fresm * pow(max(dot(n, hm), 0.0), """ + GLINT_EXP + """) * """ + GLINT_PEAK + """ / PI;      // the Moon's: `tm` carries the fade, as the Sun's `ts`
        vec3 moonlit = (albedo / PI * max(mum, 0.0) + specm) * tm * phase * uMoonGain;
        // And a faint terrain by starlight and airglow, a fraction of an overhead full Moon's, so that a
        // moonless night still shows the coast, the fields and the runway rather than flat black.
        vec3 ambient = albedo / PI * uNightAmb * uMoonGain;
        // The runway floodlights (8 xenon lamps at the head of the lit runway, aimed along it): each lamp's
        // candela falls off as a power of the cosine of the angle off its aim, onto the ground by Lambert's law.
        vec3 flood = vec3(0.0);
        if (uFloodOn == 1 && uSiteOn >= 1) {
            vec3 pe = uCamEnu + uEfToEnu * rel;
            if (uSiteOn == 2) pe.z = 0.0;      // a bare site's ground is the flat plane at its runway's height (measured: the drawn ground stands 8-14 m off the frame's plane there)
            float fe = 0.0;
            for (int i = 0; i < 8; i++) {
                vec3 tl = uFloodPos[i] - pe;
                float fd = length(tl);
                vec3 fw = tl / fd;
                fe += uFloodCd * pow(max(dot(-fw, uFloodAim[i]), 0.0), uFloodExp) * max(fw.z, 0.0) / (fd * fd);
            }
            flood = albedo / PI * fe * uFloodGain;
        }
        // The launch pad's searchlights (night launches), lighting the ground round the pad the same way.
        if (uPadOn > 0.5 && uSiteOn == 1) {
            vec3 pe = uCamEnu + uEfToEnu * rel;
            float fe = 0.0;
            for (int i = 0; i < 8; i++) {
                vec3 tl = uPadPos[i] - pe;
                float fd = length(tl);
                vec3 fw = tl / fd;
                fe += uPadCdv[i] * pow(max(dot(-fw, uPadAim[i]), 0.0), uPadExp) * max(fw.z, 0.0) / (fd * fd);
            }
            flood += albedo / PI * fe * uFloodGain;
        }
        vec3 night = (lights + moonlit + ambient) * uNightGain * (1.0 - smoothstep(-0.1, 0.02, mus))
                     + flood * (1.0 - smoothstep(-0.1, 0.02, mus));
        vec3 surf = (direct + sky + spec * ts) * uSunE * uLit + night;
        color += surf * trans;
        fragColor = vec4(color, 1.0);
        fragTrans = vec4(0.0);
    } else {
        fragColor = vec4(color, 1.0);
        fragTrans = vec4(trans, 1.0);
    }
}
"""

# Without a date or an Earth orientation, the Earth is still in the way: a
# plain dark ellipsoid hides what is behind it.
EARTH_PLAIN_FS = """
#version 410 core
in vec2 vNdc;
uniform mat3 uCamToEF;
uniform vec3 uOrigin;
uniform vec2 uTan;
layout(location = 0) out vec4 fragColor;
layout(location = 1) out vec4 fragTrans;
const float A = """ + repr(EARTH_A) + """, K = """ + repr(EARTH_A / EARTH_B) + """;
void main() {
    vec3 o = uOrigin * vec3(1.0, 1.0, K);
    vec3 d = normalize((uCamToEF * vec3(vNdc * uTan, 1.0)) * vec3(1.0, 1.0, K));
    float b = dot(o, d), c = dot(o, o) - A * A;
    if (b * b - c < 0.0 || -b - sqrt(b * b - c) <= 0.0) discard;
    fragColor = vec4(0.004, 0.006, 0.010, 1.0);
    fragTrans = vec4(0.0);
}
"""


def gmst_matrix(unix):
    """A rough M50 -> Earth-fixed rotation from the time alone (the Earth's
    rotation, no precession: ~0.7 deg off), for when TRU1 has no matrix."""
    d = unix / 86400.0 + 2440587.5 - 2451545.0
    th = math.radians((280.46061837 + 360.98564736629 * d) % 360.0)
    R = np.array([[math.cos(th), math.sin(th), 0.0], [-math.sin(th), math.cos(th), 0.0],
                  [0.0, 0.0, 1.0]])
    return R @ J2000_TO_M50.T


# THE PAVEMENT OF THE TAL SITES that have no aerial photograph (portview draws it over the satellite's blur; see runwaySurface in the ground
# shader): PASS's own two thresholds (sts134-abort-navaids-tacan.txt, radians), the paved width, the shoulder and the overrun beyond each
# threshold, m.  Ben Guerir: 200 ft wide with 25 ft shoulders and 1,000 ft concrete overruns (Flight Maps and Charts BEN-1 and the owner); the other
# two 150 ft, nothing else known.
PAVEMENT = {
    'ben': (0.56036454439163208, -0.13747072219848633, 0.56099367141723633, -0.13752233982086182, 30.48, 7.62, 304.8),
    # (NASA Facts "Space Shuttle Transoceanic Abort Landing Sites", 2006: Moron 200 ft wide, 50-ft shoulders, 1,000-ft overruns; Zaragoza's shuttle
    # runway 30L 197 ft wide, 1,000-ft overruns, shoulders not given)
    'mrn': (0.6490897536277771, -0.09789806604385376, 0.64855778217315674, -0.098137855529785156, 30.48, 15.24, 304.8),
    'zza': (0.72716414928436279, -0.018216226249933243, 0.72745633125305176, -0.018890902400016785, 30.02, 0.0, 304.8),
    # Edwards, the main runway 04/22 (today's 05R/23L), 300 ft wide, concrete: only its paint is drawn, over the photograph (the
    # photograph's 1.3-m pixels blur the bars and numerals once the eye is low).  The thresholds are tools/sites/edw.json's (EDW 04 first),
    # the designators as the 2007 imagery reads them: 04L and 22L.  The last three: concrete, designator at the first end, at the second.
    'edw': (math.radians(34.896006), math.radians(-117.902177), math.radians(34.916291), math.radians(-117.862419), 45.72, 0.0, 0.0,
            1.0, (0, 4, 1), (2, 2, 1)),
}


def site_frame(lat_deg, lon_deg, h):
    """(Earth-fixed position, ECEF-to-ENU matrix, prime vertical radius, meridian radius) of a place on PASS's ellipsoid, h m up."""
    e2 = 1.0 - (EARTH_B / EARTH_A) ** 2
    lat, lon = math.radians(lat_deg), math.radians(lon_deg)
    sl, cl, so, co = math.sin(lat), math.cos(lat), math.sin(lon), math.cos(lon)
    Nr = EARTH_A / math.sqrt(1.0 - e2 * sl * sl)
    Mr = EARTH_A * (1.0 - e2) / (1.0 - e2 * sl * sl) ** 1.5
    ef = np.array([(Nr + h) * cl * co, (Nr + h) * cl * so, (Nr * (1.0 - e2) + h) * sl])
    return ef, np.array([[-so, co, 0.0], [-sl * co, -sl * so, cl], [cl * co, cl * so, sl]]), Nr, Mr


def pavement_enu(pv, ef0, ef_to_enu, h):
    """uRwyA, uRwyB of a PAVEMENT entry in the frame of a site at ef0: centre and direction, and the half sizes."""
    e2 = 1.0 - (EARTH_B / EARTH_A) ** 2
    def enu_of(la, lo):
        s_, c_, so_, co_ = math.sin(la), math.cos(la), math.sin(lo), math.cos(lo)
        N_ = EARTH_A / math.sqrt(1.0 - e2 * s_ * s_)
        return ef_to_enu @ (np.array([(N_ + h) * c_ * co_, (N_ + h) * c_ * so_, (N_ * (1.0 - e2) + h) * s_]) - ef0)
    a, b = enu_of(pv[0], pv[1]), enu_of(pv[2], pv[3])
    d = (b - a)[:2]
    L = float(np.hypot(*d))
    u = d / L
    c = 0.5 * (a + b)
    out = np.zeros((4, 4))
    out[0] = [c[0], c[1], u[0], u[1]]
    out[1] = [0.5 * L + pv[6], pv[4], pv[5], 0.5 * L]
    if len(pv) > 7:
        out[2] = [pv[7], *pv[8]]
        out[3] = [*pv[9], 0.0]
    return out


# The TAL sites as BareSite draws them when their imagery is not installed (portview-optional.7z has it): name, the centre and
# height ring.json gives them (deg, deg, ft above the ellipsoid).
BARE_SITES = {
    'ben': ("Ben Guerir AB (TAL)", 32.12455, -7.87795, 1471.5),
    'mrn': ("Moron AB (TAL)", 37.17485, -5.616, 333.5),
    'zza': ("Zaragoza AB (TAL, prime)", 41.6718, -1.06305, 913.0),
}


class BareSite(object):
    """A landing site with no imagery installed: the ground there is the flat plane at the runway's height, Blue Marble's colour,
    with the runway drawn on it (runwaySurface), so a landing is not made onto featureless ground.  The same attributes as a Site
    that the drawing reads; nothing to upload."""
    bare = True

    def __init__(self, code):
        self.code = code
        self.name, lat, lon, alt_ft = BARE_SITES[code]
        self.path = None
        self.height = alt_ft * 0.3048
        self.sea = 0.0
        self.ef, self.ef_to_enu, Nr, Mr = site_frame(lat, lon, self.height)
        self.near, self.far = np.zeros((2, 4)), np.zeros((2, 4))
        self.patches = np.zeros((0, 4))
        self.inv_r = (0.5 / (Nr + self.height), 0.5 / (Mr + self.height))
        self.rwy = pavement_enu(PAVEMENT[code], self.ef, self.ef_to_enu, self.height)
        self.reach = 1.0e5                  # m: the runway matters only near it
        self.near_reach = self.reach
        self._ring_files, self._patch_files = [], []
        self.images = self.patch_images = self.heights = None
        self.patch_heights = []


class Site(object):
    """A landing site's ring imagery (portview/fetch_assets.py) and its place:
    the centre on PASS's ellipsoid at the runway's height, the east-north-up
    frame there, and the rings' mappings.  Site(path, eager=False) reads only
    the place and the mappings (cheap); the images and heights then come from
    load_images / load_heights, which SiteStream calls on a thread."""

    bare = False

    def __init__(self, path, eager=True):
        import json
        self.path = path
        with open(os.path.join(path, "ring.json")) as f:
            meta = json.load(f)
        if len(meta['rings']) != 4:
            raise ValueError("expected four rings in %s" % path)
        self.name = meta['name']
        self.code = meta.get('site')
        self.height = meta['alt_ft'] * 0.3048
        # PASS's sea level above (or below) its ellipsoid at this site (delh_ft in fetch_assets): the heights are drawn from it, so the sea
        # and the sphere under the terrain must be too.  At Gabreski it is -206 ft with the runway at -148: a sphere left at the ellipsoid's
        # 0 was a shell 148 ft above the runway while the Orbiter was higher than 0 ft (owner, 2026-12-19: ground "very close" and then gone in a frame).
        self.sea = meta.get('delh_ft', 0.0) * 0.3048
        lat, lon = math.radians(meta['lat']), math.radians(meta['lon'])
        e2 = 1.0 - (EARTH_B / EARTH_A) ** 2
        sl, cl, so, co = math.sin(lat), math.cos(lat), math.sin(lon), math.cos(lon)
        Nr = EARTH_A / math.sqrt(1.0 - e2 * sl * sl)          # prime vertical radius
        Mr = EARTH_A * (1.0 - e2) / (1.0 - e2 * sl * sl) ** 1.5   # meridian radius
        h = self.height
        self.ef = np.array([(Nr + h) * cl * co, (Nr + h) * cl * so, (Nr * (1.0 - e2) + h) * sl])
        self.ef_to_enu = np.array([[-so, co, 0.0], [-sl * co, -sl * so, cl], [cl * co, cl * so, sl]])
        def near_map(bounds):           # u, v at the site; du/dEast, dv/dNorth
            lon0, lat0, lon1, lat1 = (math.radians(v) for v in bounds)
            return [(lon - lon0) / (lon1 - lon0), (lat1 - lat) / (lat1 - lat0),
                    1.0 / ((Nr + h) * cl * (lon1 - lon0)), 1.0 / ((Mr + h) * (lat1 - lat0))]
        near, far = [], []
        for k, r in enumerate(meta['rings']):
            if k < 2:
                near.append(near_map(r['bounds']))
            else:
                far.append([math.radians(v) for v in r['bounds']])
        self.near, self.far = np.array(near), np.array(far)
        # Fine patches: the runway's (ringF), then any others (the launch
        # pads); at most three.
        patches = ([meta['fine']] if meta.get('fine') else []) + list(meta.get('patches', {}).values())
        patches = patches[:3]
        self.patches = np.array([near_map(p['bounds']) for p in patches]).reshape(-1, 4)
        self.inv_r = (0.5 / (Nr + h), 0.5 / (Mr + h))
        # the pavement, if this site has no photograph of its own: ENU of PASS's thresholds
        pv = PAVEMENT.get(meta.get('site'))
        self.rwy = pavement_enu(pv, self.ef, self.ef_to_enu, h) if pv is not None and (not meta.get('fine') or len(pv) > 7) else np.zeros((4, 4))
        # How far from the site its imagery matters: the outer ring's half extent on the ground, and a margin.
        # Beyond it the ground is Blue Marble anyway, so another site's imagery may take the GPU's memory.
        lon0, lat0, lon1, lat1 = meta['rings'][3]['bounds']
        half = max(abs(lon1 - lon0) / 2.0 * math.cos(lat), abs(lat1 - lat0) / 2.0)
        self.reach = 1.15 * math.radians(half) * EARTH_A
        # and the extent of its detailed imagery: the third ring (400 km half extent), which is where it beats another site's coarse outer ring
        lon0, lat0, lon1, lat1 = meta['rings'][2]['bounds']
        half = max(abs(lon1 - lon0) / 2.0 * math.cos(lat), abs(lat1 - lat0) / 2.0)
        self.near_reach = 1.15 * math.radians(half) * EARTH_A
        self._meta, self._h = meta, h
        self._ring_files = [r['file'] for r in meta['rings']]
        self._patch_files = [p['file'] for p in patches]
        self._patch_hfiles = [p.get('height') for p in patches]
        self.images = self.patch_images = self.heights = self.patch_heights = None
        if eager:
            self.images = list(self.load_images(rings=True))
            self.patch_images = list(self.load_images(rings=False))
            self.load_heights()

    def load_images(self, rings):
        """The ring images (rings=True) or the fine patches', one at a time."""
        for f in (self._ring_files if rings else self._patch_files):
            yield load_rgb(os.path.join(self.path, f))

    def load_heights(self):
        # The ground's heights (3DEP, sea level) under rings 0-2 and some
        # patches, as metres from the site's height; None without them.
        meta, h, path = self._meta, self._h, self.path
        self.heights = None
        if meta.get('heights') and TERRAIN['on']:
            self.heights = np.stack([np.load(os.path.join(path, f)) for f in meta['heights']]) - h
        self.patch_heights = [np.load(os.path.join(path, f)) - h if TERRAIN['on'] and f else None
                              for f in self._patch_hfiles]


# --------------------------------------------------------------------------
# Several sites in one run (--site ksc,zza).  One site's rings and patches take about a gigabyte of the GPU's
# memory, so two do not fit on a 2 GB card; and one gigabyte uploaded in a single call stops the window for seconds,
# which a recording shows as a frozen frame.  So the sites are taken in turn, as the eye moves between them: once it
# is beyond the outer ring of the site it has, that site's textures are deleted (the ground there is Blue Marble
# anyway) and the next site's are uploaded a band of rows at a time, a few milliseconds of each frame, while the eye
# is still too far from it to see any of its imagery.  The images are decoded, and their mip levels made, on a
# thread.  The mip levels are made here and uploaded like the rest because glGenerateMipmap of an 8192 x 8192 level
# is one call that stalls the frame.

SITE_BAND_PX = 200000                   # pixels one upload call carries (about 5 ms on a 2 GB NVIDIA card)
SITE_BUDGET_S = 0.004                   # the most the streaming takes of a frame, after its first call
SITE_LOAD_MARGIN = 2.0e6                # m: stream a site in once the eye is this near the edge of its outer ring
SITE_WAIT = object()                    # what the upload generator yields while it waits for the decoding thread


def _srgb_tables():
    i = np.arange(256, dtype=np.float64) / 255.0
    lin = np.where(i <= 0.04045, i / 12.92, ((i + 0.055) / 1.055) ** 2.4).astype(np.float32)
    x = np.arange(4096, dtype=np.float64) / 4095.0
    enc = np.where(x <= 0.0031308, x * 12.92, 1.055 * x ** (1.0 / 2.4) - 0.055)
    return lin, np.clip(np.round(enc * 255.0), 0, 255).astype(np.uint8)


_SRGB = {}


def mip_down(a):
    """The next mip level of an 8-bit sRGB image: 2 x 2 boxes averaged in linear light, as the driver's
    glGenerateMipmap does for an sRGB texture; in strips, so that the float copy stays small."""
    if not _SRGB:
        _SRGB['lin'], _SRGB['enc'] = _srgb_tables()
    lin, enc = _SRGB['lin'], _SRGB['enc']
    h, w, c = a.shape
    nh, nw = max(1, h // 2), max(1, w // 2)
    sh, sw = (2 if h > 1 else 1), (2 if w > 1 else 1)
    out = np.empty((nh, nw, c), np.uint8)
    for y in range(0, nh, 128):
        y1 = min(nh, y + 128)
        blk = lin[a[y * sh:y1 * sh, :nw * sw]].reshape(y1 - y, sh, nw, sw, c).mean(axis=(1, 3))
        out[y:y1] = enc[np.minimum((blk * 4095.0 + 0.5).astype(np.int32), 4095)]
    return out


def mip_chain(a):
    """a and all its smaller levels down to 1 x 1."""
    levels = [a]
    while max(a.shape[:2]) > 1:
        a = mip_down(a)
        levels.append(a)
    return levels


class SiteStream(object):
    """One site's textures on their way to the GPU.  A thread decodes the images and makes their mip levels;
    step() in the GL thread allocates each texture and fills it a band at a time.  Done when `done` is True; the
    textures are then ring_tex, patch_tex, hgt_tex, hgt_ptex (0 for none), hgt_max and patch_hgt_layer."""

    def __init__(self, site):
        import threading
        self.site = site
        self.chains = []                         # (kind, index, mip levels), as the thread finishes them
        self.error = None
        self.finished_decoding = False
        self.slots = threading.Semaphore(2)      # the thread stays two textures ahead, not a whole site
        self.thread = threading.Thread(target=self._decode, daemon=True, name="site-%s" % site.name)
        self.thread.start()
        self.gen = None
        self.done = False
        self.ring_tex, self.patch_tex = [], []
        self.hgt_tex = self.hgt_ptex = 0
        self.cur_tid = 0                         # the texture being filled
        self.hgt_max = 0.0
        self.patch_hgt_layer = [-1, -1, -1]
        self.t_start = time.monotonic()
        self.worst = 0.0                         # the longest a step took, s: the frame it cost

    def _decode(self):
        try:
            s = self.site
            for rings in (True, False):
                for k, img in enumerate(s.load_images(rings)):
                    self.slots.acquire()
                    self.chains.append(('ring' if rings else 'patch', k, mip_chain(img)))
            s.load_heights()
        except Exception as e:                   # reported by step(), in the GL thread
            self.error = e
        self.finished_decoding = True

    def _texture(self, chain, compress):
        """An empty mipmapped sRGB texture of the chain's sizes: the same parameters as make_ring_texture."""
        tid = GL.glGenTextures(1)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, tid)
        compress = (compress or TEXTURES['mode'] == 'reduced') and not TEXTURES.get('nocompress')
        ifmt = 0x8C4C if compress else GL.GL_SRGB8
        for lv, a in enumerate(chain):
            GL.glTexImage2D(GL.GL_TEXTURE_2D, lv, ifmt, a.shape[1], a.shape[0], 0, GL.GL_RGB,
                            GL.GL_UNSIGNED_BYTE, None)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_BASE_LEVEL, 0)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAX_LEVEL, len(chain) - 1)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR_MIPMAP_LINEAR)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
        for wrap in (GL.GL_TEXTURE_WRAP_S, GL.GL_TEXTURE_WRAP_T):
            GL.glTexParameteri(GL.GL_TEXTURE_2D, wrap, GL.GL_CLAMP_TO_EDGE)
        try:
            GL.glTexParameterf(GL.GL_TEXTURE_2D, 0x84FE, min(8.0, GL.glGetFloatv(0x84FF)))
        except GL.GLError:
            pass
        return tid

    def _check(self, what):
        errs = gl_errors()
        if errs:
            raise RuntimeError("%s: %s" % (what, ", ".join(errs)))

    def _fill(self, kind, k, chain, tid):
        """Upload the chain into the texture, a band of rows a step, finest level first.  The views draw between
        the steps and bind their own textures, so each band binds this one again."""
        for lv in range(len(chain)):
            a = chain[lv]
            h, w = a.shape[:2]
            rows = max(4, SITE_BAND_PX // w // 4 * 4)       # a multiple of 4: a compressed block's height
            for y in range(0, h, rows):
                y1 = min(h, y + rows)
                GL.glActiveTexture(GL.GL_TEXTURE0)
                GL.glBindTexture(GL.GL_TEXTURE_2D, tid)
                GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
                GL.glTexSubImage2D(GL.GL_TEXTURE_2D, lv, 0, y, w, y1 - y, GL.GL_RGB, GL.GL_UNSIGNED_BYTE,
                                   np.ascontiguousarray(a[y:y1]))
                GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 4)
                self._check("%s %d level %d rows %d-%d" % (kind, k, lv, y, y1))
                if h > rows:
                    yield
            chain[lv] = None                                # the CPU's copy is no longer needed

    def _upload(self):
        s = self.site
        want = len(s._ring_files) + len(s._patch_files)
        for _ in range(want):
            while not self.chains:
                if self.error is not None:
                    raise self.error
                yield SITE_WAIT                             # waiting for the thread
            kind, k, chain = self.chains.pop(0)
            self.slots.release()
            lim = max_texture_size()                        # levels the GPU cannot take: start at one it can
            drop = 0
            while lim and len(chain) - drop > 1 and max(chain[drop].shape[:2]) > lim:
                drop += 1
            if drop:
                print("portview: site %s %s %d %dx%d is larger than this GPU's largest texture (%d px): "
                      "uploading it at 1/%d size" % (s.name, kind, k, chain[0].shape[1], chain[0].shape[0],
                                                     lim, 1 << drop), file=sys.stderr, flush=True)
                chain = chain[drop:]
            tid = self.cur_tid = self._texture(chain, compress=(kind == 'ring' and k > 0))
            yield from self._fill(kind, k, chain, tid)
            (self.ring_tex if kind == 'ring' else self.patch_tex).append(tid)
            self.cur_tid = 0
        while not self.finished_decoding:
            yield SITE_WAIT
        if self.error is not None:
            raise self.error
        if s.heights is not None:
            self.hgt_max = float(s.heights.max()) + 1.0
            tid_box = []
            for _ in self._height_array_steps(s.heights, tid_box):
                yield
            self.hgt_tex = tid_box[0]
        ph = []
        for i, a in enumerate(s.patch_heights):
            if a is not None:
                self.patch_hgt_layer[i] = len(ph)
                self.hgt_max = max(self.hgt_max, float(a.max()) + 1.0)
                ph.append(a)
        if ph:
            tid_box = []
            for _ in self._height_array_steps(np.stack(ph), tid_box):
                yield
            self.hgt_ptex = tid_box[0]
        s.heights = s.patch_heights = None
        GL.glFlush()                                        # visible to the other views' contexts

    def _height_array_steps(self, layers, box):
        n, h, w = layers.shape
        tid = GL.glGenTextures(1)
        box.append(tid)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D_ARRAY, tid)
        GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 4)
        GL.glTexImage3D(GL.GL_TEXTURE_2D_ARRAY, 0, GL.GL_R32F, w, h, n, 0, GL.GL_RED, GL.GL_FLOAT, None)
        for p, v in ((GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR), (GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR),
                     (GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE), (GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)):
            GL.glTexParameteri(GL.GL_TEXTURE_2D_ARRAY, p, v)
        for i in range(n):
            GL.glActiveTexture(GL.GL_TEXTURE0)
            GL.glBindTexture(GL.GL_TEXTURE_2D_ARRAY, tid)
            GL.glTexSubImage3D(GL.GL_TEXTURE_2D_ARRAY, 0, 0, 0, i, w, h, 1, GL.GL_RED, GL.GL_FLOAT,
                               np.ascontiguousarray(layers[i], dtype=np.float32))
            self._check("heights layer %d" % i)
            yield

    def step(self, budget_s):
        """Run upload calls until the budget is spent (always at least one).  True when everything is on the GPU."""
        if self.done:
            return True
        if self.gen is None:
            self.gen = self._upload()
        gl_errors()                                         # not ours: clear them
        t0 = time.monotonic()
        while True:
            t1 = time.monotonic()
            try:
                r = next(self.gen)
            except StopIteration:
                self.done = True
                break
            now = time.monotonic()
            self.worst = max(self.worst, now - t1)
            if r is SITE_WAIT or now - t0 >= budget_s:
                break
        return self.done

    def delete(self):
        """Give back whatever was allocated (an abandoned or failed stream)."""
        ids = self.ring_tex + self.patch_tex + ([self.cur_tid] if self.cur_tid else [])
        if ids:
            GL.glDeleteTextures(ids)
        arr = [t for t in (self.hgt_tex, self.hgt_ptex) if t]
        if arr:
            GL.glDeleteTextures(arr)
        self.ring_tex, self.patch_tex, self.hgt_tex, self.hgt_ptex = [], [], 0, 0


class EarthLayer(object):
    target = 'earth'                    # draws into the view's Earth buffers
    SUN_E = 2.0 * math.pi               # sunlight: a sunlit albedo-0.3 ground shows ~0.6
    NIGHT_GAIN = 0.3                    # city lights, display-referred
    # Full-moonlit ground against the city lights, as in VIIRS night images:
    # albedo-0.3 ground under a full Moon overhead shows ~0.04, a town ~0.1.
    MOON_GAIN = 1.4
    # The terrain's night glow with no Moon (starlight, airglow), as a fraction of an overhead full Moon's
    # (0 = flat black).  NSTS_NIGHT_TERRAIN in the environment, or --night-terrain.
    NIGHT_AMB = float(os.environ.get("NSTS_NIGHT_TERRAIN", "0.1"))

    def draw(self, res, view, fs):
        m = fs.m50_to_ef
        if m is None and fs.unix is not None:
            m = gmst_matrix(fs.unix)
        f32 = np.float32
        if m is None or fs.sky is None:
            # No orientation: the Earth's place is known (it is the origin),
            # but not its face or the Sun.  M50 axes stand in for Earth-fixed.
            prog, U = res.earthPlainProg, res.earthPlainU
            GL.glUseProgram(prog)
            GL.glUniformMatrix3fv(U["uCamToEF"], 1, GL.GL_TRUE, (fs.C @ view.basis).astype(f32))
            GL.glUniform3fv(U["uOrigin"], 1, view_eye(view, fs).astype(f32))
            GL.glUniform2f(U["uTan"], view.tanX, view.tanY)
            GL.glDrawArrays(GL.GL_TRIANGLES, 0, 3)
            return
        res.set_month(fs.unix)
        U = res.earthU
        GL.glUseProgram(res.earthProg)
        GL.glUniformMatrix3fv(U["uCamToEF"], 1, GL.GL_TRUE, (m @ fs.C @ view.basis).astype(f32))
        eye = view_eye(view, fs)                     # M50, the crew's eye
        GL.glUniform3fv(U["uOrigin"], 1, (m @ eye).astype(f32))
        sun = unit(m @ J2000_TO_M50 @ fs.sky.pos['sun'])
        GL.glUniform3fv(U["uSun"], 1, sun.astype(f32))
        GL.glUniform3fv(U["uMoonEF"], 1, (m @ J2000_TO_M50 @ fs.sky.pos['moon']).astype(f32))
        # In double precision here, so the shader never subtracts big numbers.
        o_ef = m @ eye
        o_s = o_ef * np.array([1.0, 1.0, EARTH_A / EARTH_B])
        res.site_tick(o_ef, fs)
        res.sync_lights()
        res.fine.tick(o_ef, res.earthMonth)
        res.nfine.tick(o_ef, 0)
        site = res.site
        # The ground's heights near the site, while the eye is within ~60 km
        # of the ground there (from higher, the relief is a few pixels).
        terrain = (site is not None and res.hgtMax != 0.0
                   and np.linalg.norm(site.ef_to_enu @ (m @ eye - site.ef)) < 6.5e5
                   and (site.ef_to_enu @ (m @ eye - site.ef))[2] < 6.0e4)
        ground_r = EARTH_A + ((site.sea if terrain else site.height) if site is not None else 0.0)
        GL.glUniform1f(U["uCTop"], float(o_s @ o_s - (EARTH_A + ATMOS_TOP) ** 2))
        GL.glUniform1f(U["uCGround"], float(o_s @ o_s - ground_r ** 2))
        bare = site is not None and site.bare
        GL.glUniform1i(U["uSiteOn"], 0 if site is None else 2 if bare else 1)
        if site is not None:
            GL.glUniform3fv(U["uCamEnu"], 1, (site.ef_to_enu @ (o_ef - site.ef)).astype(f32))
            GL.glUniformMatrix3fv(U["uEfToEnu"], 1, GL.GL_TRUE, site.ef_to_enu.astype(f32))
            GL.glUniform4fv(U["uRingNear"], 2, site.near.astype(f32))
            GL.glUniform4fv(U["uRingFar"], 2, site.far.astype(f32))
            GL.glUniform1i(U["uHgtOn"], 1 if terrain else 0)
            GL.glUniform3fv(U["uSiteEF"], 1, site.ef.astype(f32))
            GL.glUniform1f(U["uSiteH"], site.height)
            GL.glUniform1f(U["uSeaH"], site.sea)
            GL.glUniform4f(U["uRwyA"], *[float(v) for v in site.rwy[0]])
            GL.glUniform4f(U["uRwyB"], *[float(v) for v in site.rwy[1]])
            GL.glUniform4f(U["uRwyC"], *[float(v) for v in site.rwy[2]])
            GL.glUniform4f(U["uRwyD"], *[float(v) for v in site.rwy[3]])
            GL.glUniform2f(U["uInvR"], *site.inv_r)
            GL.glUniform1f(U["uHgtMax"], res.hgtMax)
            GL.glUniform1iv(U["uPatchHgt"], 3, np.array(res.patchHgtLayer, np.int32))
            for k in range(4):
                if bare:                       # no rings: the sampler names an unused unit, as with no site
                    GL.glUniform1i(U["uRing%d" % k], 3)
                    continue
                GL.glActiveTexture(GL.GL_TEXTURE4 + k)
                GL.glBindTexture(GL.GL_TEXTURE_2D, res.ringTex[k])
                GL.glUniform1i(U["uRing%d" % k], 4 + k)
            n = len(site.patches)
            GL.glUniform1i(U["uPatchCount"], n)
            if n:
                GL.glUniform4fv(U["uPatch"], n, site.patches.astype(f32))
            for k in range(3):
                if k < n:
                    GL.glActiveTexture(GL.GL_TEXTURE8 + k)
                    GL.glBindTexture(GL.GL_TEXTURE_2D, res.patchTex[k])
                    GL.glUniform1i(U["uPatch%d" % k], 8 + k)
                else:
                    GL.glUniform1i(U["uPatch%d" % k], 3)
        else:
            for k in range(4):                 # samplers must name a unit even if unused
                GL.glUniform1i(U["uRing%d" % k], 3)
            for k in range(3):
                GL.glUniform1i(U["uPatch%d" % k], 3)
            GL.glUniform1i(U["uPatchCount"], 0)
        if site is None:
            GL.glUniform4f(U["uRwyB"], 0.0, 0.0, 0.0, 0.0)
            GL.glUniform1i(U["uHgtOn"], 0)
        GL.glActiveTexture(GL.GL_TEXTURE11)
        GL.glBindTexture(GL.GL_TEXTURE_2D_ARRAY, res.hgtTex)
        GL.glUniform1i(U["uHgt"], 11)
        GL.glActiveTexture(GL.GL_TEXTURE12)
        GL.glBindTexture(GL.GL_TEXTURE_2D_ARRAY, res.hgtPTex)
        GL.glUniform1i(U["uHgtP"], 12)
        GL.glUniform2f(U["uTan"], view.tanX, view.tanY)
        GL.glUniform1f(U["uSunE"], self.SUN_E * adapt_gain(res,
            float(np.dot(o_ef / np.linalg.norm(o_ef), sun)), float(np.linalg.norm(o_s)) - EARTH_A))
        GL.glUniform1f(U["uNightGain"], self.NIGHT_GAIN)
        GL.glUniform1f(U["uMoonGain"], self.MOON_GAIN)
        # the terrain's night glow: NIGHT_AMB near the ground (the landing site), NIGHT_AMB_HIGH from orbit, between
        # them by height (smoothly, NIGHT_ALT_LO_KM to NIGHT_ALT_HI_KM above the ellipsoid)
        t = min(max((float(np.linalg.norm(o_s)) - EARTH_A) / 1000.0 - NIGHT_ALT_LO_KM, 0.0)
                / max(NIGHT_ALT_HI_KM - NIGHT_ALT_LO_KM, 1e-3), 1.0)
        GL.glUniform1f(U["uNightAmb"], self.NIGHT_AMB + (NIGHT_AMB_HIGH - self.NIGHT_AMB) * t * t * (3.0 - 2.0 * t))
        GL.glUniform1f(U["uLit"], 1.0)
        slf = slf_lights(res.site) if res.site is not None and runway_lights_live() else None
        GL.glUniform1i(U["uFloodOn"], 1 if slf is not None else 0)
        if slf is not None:
            GL.glUniform3fv(U["uFloodPos"], 8, slf.flood_pos.astype(f32))
            GL.glUniform3fv(U["uFloodAim"], 8, slf.flood_aim.astype(f32))
            GL.glUniform1f(U["uFloodCd"], FLOOD_CD)
            GL.glUniform1f(U["uFloodExp"], FLOOD_EXP)
            GL.glUniform1f(U["uFloodGain"], FLOOD_GAIN)
        pl = pad_lights_site(res.site) if res.site is not None else None
        GL.glUniform1f(U["uPadOn"], 1.0 if pl is not None else 0.0)
        if pl is not None:
            GL.glUniform3fv(U["uPadPos"], 8, pl[0].astype(f32))
            GL.glUniform3fv(U["uPadAim"], 8, pl[1].astype(f32))
            GL.glUniform1fv(U["uPadCdv"], 8, (pl[2] * PAD_GROUND_GAIN).astype(f32))
            GL.glUniform1f(U["uPadExp"], PAD_LAMP_EXP)
        res.fine.bind(U)
        res.nfine.bind(U)
        GL.glActiveTexture(GL.GL_TEXTURE0 + 18)
        GL.glBindTexture(GL.GL_TEXTURE_2D_ARRAY, res.osmTex if res.osmTex else res.osmDummy)
        GL.glUniform1i(U["uOsm"], 18)
        GL.glUniform4f(U["uOsmBox"], *res.osmBox)
        GL.glUniform4f(U["uOsmBoxFar"], *res.osmBoxFar)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        for unit_, name, tex in ((0, "uDay", res.earthDayTex), (1, "uNight", res.earthNightTex),
                                 (2, "uTrans", res.transTex), (3, "uWater", res.waterTex)):
            GL.glActiveTexture(GL.GL_TEXTURE0 + unit_)
            GL.glBindTexture(GL.GL_TEXTURE_2D, tex)
            GL.glUniform1i(U[name], unit_)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, 3)


# --------------------------------------------------------------------------
# The Shuttle Landing Facility's lights, for a night landing.  Lamps are points of candela (a direction and a
# beam), drawn through the star program as magnitudes -- the eye's illuminance I / d^2 in lux, mag 0 being
# 2.54e-6 lux -- into the Earth's buffer; the xenon floodlights light the ground instead (EARTH_FS, uFlood*),
# since they point down the runway, away from a pilot on final.  The geometry is from the runway's two threshold
# I-loads (PASS's navaids) and the FAA's runway lighting standards (ARP quick reference, HIRL runway: edge lamps
# 0.6-3 m outside the pavement, at most 200 ft apart; eight threshold/end lamps in two groups of four, 3 m
# apart, green to the approach and red to the runway's far end).  What the photographs of STS-134's landing
# show, and no document gives, is a judgement here: the HIRL spacing (about the Orbiter's length), the amber
# approach rows (3 or 5 rows, pairs of lamps across the runway), the lamps' candela.

SLF_THRESHOLDS = {'15': (0.49973583221435547, -1.4085865020751953, 2.6178817749023438),     # lat, lon (rad), landing azimuth
                  '33': (0.49911224842071533, -1.4081783294677734, 5.7594738006591797)}
RUNWAY_LIGHTS = {'on': True, 'runway': '15'}
# THE TAL SITES' NIGHT LIGHTING (NASA Facts "Space Shuttle Transoceanic Abort Landing Sites" 2006, p. 4-5 and its figure "Generic Runway Landing
# Aids"; GAO/NSIAD-89-22 App. II, fig. II.7): the runway side lights (the SLF's, as the owner asked), threshold and end lamps, three xenon floods on
# a truck each side at 1,300 ft before the threshold and 230 ft off the centreline (1 billion candela each, shining down the runway), portable
# approach lights (Istres and Zaragoza: no installed approach lighting) in a pattern on the underrun and along a 3,000-ft extension of the centreline,
# a dual PAPI at 6,500 and 7,500 ft with night strobes at the ends of the 7,500-ft bar, and the ball light (1,700 ft) and bar light (2,200 ft) on
# the commander's side.  The documents give no spacings, candelas or heights: those are judgements here, like the SLF's.
TAL_LIT = ('zza', 'mrn', 'ben')
FT = 0.3048
TAL_XENON_BACK_M, TAL_XENON_LAT_M = 1300.0 * FT, 70.0
TAL_XENON_HEIGHT_M = 8.0                            # "raised platform trucks": no height is given
TAL_PAPI_BACK_M = (6500.0 * FT, 7500.0 * FT)        # high wind, nominal
TAL_PAPI_SPACING_M, TAL_PAPI_CD = 12.0, 20000.0
TAL_PAPI_GLIDE_DEG = (16.7, 17.2, 17.5, 17.8)       # the angle each of the four lights turns from red to white: 3 red 1 white on the 17-degree slope
TAL_PAPI_ELEV_DEG, TAL_PAPI_N = 17.0, 40.0
TAL_STROBE_CD, TAL_STROBE_PERIOD_S, TAL_STROBE_ON_S = 80000.0, 1.0, 0.2
TAL_FLASH_CD = 1500.0
TAL_BALL_BAR_LAT_M = 43.0                           # beyond the left edge lamps
TAL_BALL_BAR_CD = 2000.0
TAL_TOUCHDOWN_FT, TAL_BALL_FT, TAL_BAR_FT = 2500.0, 1700.0, 2200.0


def is_tal(site):
    return getattr(site, 'code', None) in TAL_LIT


def lit_table(site):
    """The lit runway's two ends at SITE: name -> (lat, lon (rad), landing azimuth (rad)).  The SLF's two, or a TAL site's two thresholds (PASS's,
    PAVEMENT's first four numbers), named '1' (landing toward the second) and '2'."""
    if not is_tal(site):
        return SLF_THRESHOLDS
    la, lo, lb, ob = PAVEMENT[site.code][:4]
    def bearing(a, o, b, p):
        d = p - o
        return math.atan2(math.sin(d) * math.cos(b), math.cos(a) * math.sin(b) - math.sin(a) * math.cos(b) * math.cos(d)) % (2.0 * math.pi)
    return {'1': (la, lo, bearing(la, lo, lb, ob)), '2': (lb, ob, bearing(lb, ob, la, lo))}


def lit_name(site):
    """The runway of SITE now lit (a TAL site's is kept by site code)."""
    return RUNWAY_LIGHTS.setdefault('tal', {}).get(site.code, '1') if is_tal(site) else RUNWAY_LIGHTS['runway']
# REDUCED NIGHT LIGHTING, for a GPU that a night launch or landing holds flat out (a Raspberry Pi 5: the pad
# structure's lamps tripled the cost of a frame on the pad, owner 2026-12-08).  Two choices, set in the Controls
# window while the views run (and remembered, see CONTROLS_FILE), or by --pad-lighting / --runway-lighting:
#   pad reduced:    the searchlights stay; the structure's warm lamps and white floods (and their glow) are off.
#   runway reduced: the SLF is dark until the vehicle first descends (it is lit during a launch, but nobody on the
#                   pad looks at it), and the runway has every other edge lamp.
LIGHTING = {'pad_reduced': False, 'runway_reduced': False, 'descended': False}


def runway_lights_live():
    """The SLF's lights are drawn: on, and with the runway reduced only once the vehicle has descended."""
    return RUNWAY_LIGHTS['on'] and (not LIGHTING['runway_reduced'] or LIGHTING['descended'])
RUNWAY_WIDTH_M = 91.44                                              # 300 ft
HIRL_SPACING_M = float(os.environ.get("NSTS_HIRL_SPACING", "30"))
CENTERLINE_SPACING_M = 60.96                                        # 200 ft
APPROACH_ROWS = int(os.environ.get("NSTS_APPROACH_ROWS", "5"))      # 3 or 5, by the photographs of the era
APPROACH_ROW_SPACING_M = 15.0
APPROACH_LAMP_SPACING_M = 30.5
APPROACH_LENGTH_M = 915.0
LAMP_GAIN = float(os.environ.get("NSTS_LAMP_GAIN", "0.01"))      # a lamp at its real candela is a star of magnitude -4 at 10 km: far past what the display can show
FLOOD_CD = 1.0e9                                                    # each of the 8 xenon lamps, peak candela
FLOOD_EXP = float(os.environ.get("NSTS_FLOOD_EXP", "10"))           # beam: cos^10 (about 23 deg to half power)
FLOOD_AIM_M = 1000.0                                                # each lamp toed in to the centreline this far down the runway
FLOOD_LAT_M = 55.0                                                  # the two clusters, this far either side of the centreline
FLOOD_HEIGHT_M = 3.0
FLOOD_BACK_M = 20.0                                                 # and this far before the threshold
FLOOD_SPILL = 1.0e-3                                                # the light a lamp sends every way, as a fraction of its peak (seen from behind)
FLOOD_VISIBLE = 1                                                   # the lamps drawn as points (0: only their light on the ground)
# How each kind of lamp is aimed (the owner's reading of the photographs: the edge lamps shine across the runway, the
# centreline and approach lamps mostly upward, none with much light to be seen from miles off): the elevation of the beam
# axis above the horizontal, the beam (cos^N of the angle off the axis) and the fraction sent every way.
EDGE_ELEV_DEG, EDGE_N, EDGE_SPILL = 10.0, 3.0, 0.02                 # axis: across the runway, inward
CENTER_ELEV_DEG, CENTER_N, CENTER_SPILL = 75.0, 6.0, 0.01           # axis: up, tilted toward the approach
APPROACH_ELEV_DEG, APPROACH_N, APPROACH_SPILL = 25.0, 20.0, 0.01    # axis: up and toward the approach
FLOOD_TILT_DEG = 0.3                                                # and aimed this far below the horizontal there
FLOOD_GAIN = float(os.environ.get("NSTS_FLOOD_GAIN", "0.003"))       # display per lux of a unit albedo / pi (the Moon's is 1.68: the camera's exposure, not the eye's)
LUX_MAG0 = 2.54e-6


POSE_LOG_S = float(os.environ.get("PORTVIEW_POSE_EVERY", "10"))    # vehicle seconds between pose lines in the log; 0 = none


def pose_line(fs):
    """One log line of the Orbiter's truth: GMT, geodetic position (PASS's ellipsoid), Earth-relative speed, and the attitude of
    the body axes in the local north-east-down frame (heading of the nose, pitch up, roll right-wing-down), so that a picture
    can be checked afterwards against the sky (which star, where the horizon should have been).  Body axes: Xo nose, Yo right
    wing, Zo down."""
    m = fs.m50_to_ef
    r = m @ fs.r
    lon = math.atan2(r[1], r[0])
    p = math.hypot(r[0], r[1])
    e2 = 1.0 - (EARTH_B / EARTH_A) ** 2
    lat = math.atan2(r[2], p * (1.0 - e2))
    for _ in range(5):
        n = EARTH_A / math.sqrt(1.0 - e2 * math.sin(lat) ** 2)
        h = p / math.cos(lat) - n
        lat = math.atan2(r[2], p * (1.0 - e2 * n / (n + h)))
    n = EARTH_A / math.sqrt(1.0 - e2 * math.sin(lat) ** 2)
    h = p / math.cos(lat) - n
    east = np.array([-math.sin(lon), math.cos(lon), 0.0])
    north = np.array([-math.sin(lat) * math.cos(lon), -math.sin(lat) * math.sin(lon), math.cos(lat)])
    up = np.array([math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)])
    B = m @ fs.C                                                  # body -> Earth-fixed
    nose, right, down = B[:, 0], B[:, 1], B[:, 2]
    hdg = math.degrees(math.atan2(float(nose @ east), float(nose @ north))) % 360.0
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, float(nose @ up)))))
    roll = math.degrees(math.atan2(float(right @ -up), float(down @ -up)))
    vef = m @ fs.v - np.cross([0.0, 0.0, OMEGA_EARTH], r)
    g = fs.gmt
    return ("portview pose: GMT %03d/%02d:%02d:%06.3f lat %.5f lon %.5f alt %.1f ft  speed %.1f ft/s  nose hdg %.2f pitch %.2f roll %.2f"
            % (int(g // 86400) % 1000, int(g // 3600) % 24, int(g // 60) % 60, g % 60, math.degrees(lat), math.degrees(lon),
               h / 0.3048, float(np.linalg.norm(vef)) / 0.3048, hdg, pitch, roll))


def geodetic_ef(lat, lon, h):
    e2 = 1.0 - (EARTH_B / EARTH_A) ** 2
    n = EARTH_A / math.sqrt(1.0 - e2 * math.sin(lat) ** 2)
    return np.array([(n + h) * math.cos(lat) * math.cos(lon), (n + h) * math.cos(lat) * math.sin(lon),
                     (n * (1.0 - e2) + h) * math.sin(lat)])


# THE EYE'S ADAPTATION TO THE LIGHT.  A monitor cannot show a sunlit surface's real luminance, so what the display calls white has to be
# chosen, and a fixed choice (the noon Sun) makes a low-Sun scene dim, which the eye does not see: it adapts, and a surface in light a tenth of
# noon's looks a third as bright (perceived brightness goes as luminance to the 0.35-0.5, Stevens/Hunt), not a tenth.  So the daylight scene's
# exposure follows the Sun's elevation at the eye: the ground's irradiance falls as about sin(elevation)^1.1 (our own model: 0.104 of noon's at the
# 7.3 deg of the STS-117 launch), the gain is (that of 60 deg / that at the eye)^ADAPT_EXP, 1 from 60 deg up, capped at ADAPT_MAX; it fades out
# as the Sun goes below the horizon (the night terms have their own scale) and with height, from 150 to 400 km, where the Earth is a bright
# disc against black whatever the Sun's angle at the nadir.  Automatic (owner, 2026-12-18); NSTS_PORTVIEW_ADAPT=0 turns it off.
# NSTS_PORTVIEW_ADAPT: "sun" (or 1, the default) = the gain from the Sun's elevation and the eye's height, as above; "lum" = from the light the
# views actually show (EyeAdapt below: the mean luminance of the middle of each view, measured every few frames, drives one shared gain);
# 0 = none.  The measured one follows the whole scene -- the ground's reflectance, cloud, the sky's glow, the plume -- but costs each view a
# small blit and read-back every 6th frame.
ADAPT_MODE = {"": "off", "0": "off", "1": "sun", "sun": "sun", "lum": "lum"}.get(os.environ.get("NSTS_PORTVIEW_ADAPT", "1"), "sun")
ADAPT_ON = ADAPT_MODE == "sun"
ADAPT_TARGET = float(os.environ.get("NSTS_PORTVIEW_ADAPT_TARGET", "0.28"))     # the mean display luminance the measured adaptation works toward (a noon scene at KSC reads 0.285 at gain 1)
ADAPT_TAU_UP = float(os.environ.get("NSTS_PORTVIEW_ADAPT_TAU_UP", "5.0"))     # s: dark adaptation (the gain rising) is the slow one
ADAPT_TAU_DOWN = float(os.environ.get("NSTS_PORTVIEW_ADAPT_TAU_DOWN", "1.5"))  # s: light adaptation (the gain falling)
ADAPT_LOG = bool(os.environ.get("NSTS_PORTVIEW_ADAPT_LOG"))
ADAPT_EXP = float(os.environ.get("NSTS_PORTVIEW_ADAPT_EXP", "0.6"))
ADAPT_MAX = float(os.environ.get("NSTS_PORTVIEW_ADAPT_MAX", "4.0"))


class EyeAdapt(object):
    """THE MEASURED ADAPTATION: every view reports the mean luminance of its middle (ViewWidget._eye_measure); the gain is one number for all of
    them, eased (in the log, asymmetrically: up slowly, down quickly) toward the one that would bring the geometric mean of the views' readings
    to ADAPT_TARGET, between 1 and ADAPT_MAX.  A closed loop, so what the display shows is what is measured."""
    def __init__(self):
        self.logg, self.reads, self.t, self.logged = 0.0, {}, None, 0.0

    @property
    def gain(self):
        return math.exp(self.logg)

    def report(self, key, m):
        now = time.monotonic()
        self.reads[key] = (now, m)
        if self.t is not None and now - self.t < 0.1:
            return
        fresh = [r[1] for r in self.reads.values() if now - r[0] < 1.0]
        if not fresh:
            return
        mm = math.exp(sum(math.log(max(x, 1e-4)) for x in fresh) / len(fresh))
        want = min(max(self.logg + math.log(ADAPT_TARGET / mm), 0.0), math.log(ADAPT_MAX))
        dt = 0.1 if self.t is None else min(now - self.t, 1.0)
        tau = ADAPT_TAU_UP if want > self.logg else ADAPT_TAU_DOWN
        self.logg += (want - self.logg) * (1.0 - math.exp(-dt / tau))
        self.t = now
        if ADAPT_LOG and now - self.logged > 1.0:
            self.logged = now
            print("portview: eye adaptation: mean %.4f (%d views) -> gain %.2f (want %.2f)" % (mm, len(fresh), self.gain, math.exp(want)), flush=True)


def adapt_gain(res, sin_el, alt_m):
    """The exposure factor for the daylight scene, by ADAPT_MODE."""
    if ADAPT_MODE == "lum":
        if getattr(res, "eye", None) is None:
            res.eye = EyeAdapt()
        return res.eye.gain
    return eye_adaptation_gain(sin_el, alt_m)


def eye_adaptation_gain(sin_el, alt_m):
    """The exposure factor for a daylight scene seen with the Sun at sin_el (the sine of its elevation at the eye's nadir), the eye alt_m above
    the ground."""
    if not ADAPT_ON:
        return 1.0
    ref = math.sin(math.radians(60.0)) ** 1.1
    r = max(sin_el, 0.0) ** 1.1
    g = ADAPT_MAX if r < 1e-6 else min((ref / r) ** ADAPT_EXP, ADAPT_MAX)
    g = max(g, 1.0)
    if sin_el < 0.0:                                    # below the horizon: faded out over the 6 deg of civil twilight
        el = math.degrees(math.asin(max(sin_el, -1.0)))
        g = 1.0 + (g - 1.0) * min(max((el + 6.0) / 6.0, 0.0), 1.0)
    w = min(max(1.0 - (alt_m - 150e3) / 250e3, 0.0), 1.0)
    return 1.0 + (g - 1.0) * w


def pick_lit_runway(o_ef, height, current, table=None):
    """The runway being landed on, for --lit-runway auto.  Choosing the threshold nearer the eye flipped the choice at the
    middle of the rollout (2026-12-18, an RTLS to runway 15: the eye passed the midpoint, 33 was taken, and the floodlights
    at the head of the lit runway jumped to the far end, the one the Orbiter was rolling toward).  Instead: keep the current
    runway while the eye is on it or its approach (from 30 km before the threshold to 3 km past the far end); otherwise take
    the nearer threshold of the runways the eye is on the approach side of (not yet past their threshold, 0.5 km of slack),
    and failing that the nearer threshold."""
    table = table or SLF_THRESHOLDS
    ef = {r: geodetic_ef(table[r][0], table[r][1], height) for r in table}
    along, dist = {}, {}
    for r in table:
        other = next(k for k in table if k != r)
        u = ef[other] - ef[r]
        length = float(np.linalg.norm(u))
        along[r] = (float(np.dot(o_ef - ef[r], u / length)), length)         # metres past the threshold, runway length
        dist[r] = float(np.linalg.norm(o_ef - ef[r]))
    if current in along:
        sc, lc = along[current]
        if -30e3 < sc < lc + 3e3:
            return current
    ahead = [r for r in along if along[r][0] < 500.0]
    return min(ahead or list(dist), key=lambda r: dist[r])


class SlfLights(object):
    """The lit runway's lamps in the site's east-north-up frame (m) and in Earth-fixed: position, colour, peak
    candela, aim and beam exponent (negative: both ways along the aim, as a runway edge lamp)."""

    def __init__(self, site, runway):
        table = lit_table(site)
        tal = is_tal(site)
        lat, lon, hdg = table[runway]
        other = table[next(k for k in table if k != runway)]
        to_enu = lambda la, lo: site.ef_to_enu @ (geodetic_ef(la, lo, site.height) - site.ef)
        t = to_enu(lat, lon)
        length = float(np.linalg.norm(to_enu(other[0], other[1]) - t))
        t[2] = 0.0
        u = np.array([math.sin(hdg), math.cos(hdg), 0.0])               # down the runway
        v = np.array([math.cos(hdg), -math.sin(hdg), 0.0])              # to the pilot's right
        up = np.array([0.0, 0.0, 1.0])
        half = PAVEMENT[site.code][4] if tal else RUNWAY_WIDTH_M / 2.0
        L = []                                                           # (pos, colour, candela, aim, n)
        X = []                                                           # the same, then (PAPI turn angle or nan, strobe): the lamps that change with the eye or the clock
        white, warm, green, red, amber = ((1.0, 0.95, 0.85), (1.0, 0.85, 0.6), (0.15, 1.0, 0.3), (1.0, 0.1, 0.05),
                                           (1.0, 0.6, 0.18))
        def lamp(pos, col, cd, aim, n, spill):                           # a beam, and what leaks every way
            L.append((pos, col, cd, aim, n))
            if spill > 0.0:
                L.append((pos, col, cd * spill, aim, 0.0))
        el = lambda deg: (math.cos(math.radians(deg)), math.sin(math.radians(deg)))
        ce, se = el(EDGE_ELEV_DEG)
        s = 0.0
        while s <= length + 1e-6:                                       # edge lamps, across the runway
            for side in (-1.0, 1.0):
                lamp(t + s * u + side * (half + 1.5) * v + 0.4 * up, white, 8000.0, -side * v * ce + up * se, EDGE_N, EDGE_SPILL)
            s += HIRL_SPACING_M * (2.0 if LIGHTING['runway_reduced'] else 1.0)
        cc, sc = el(CENTER_ELEV_DEG)
        s = CENTERLINE_SPACING_M / 2.0
        while s < length:                                                # centreline, in the pavement (the TAL runways too, owner 2026-12-26: NASA Facts and the Flight Maps are silent, a 12,000-ft military runway has them)
            lamp(t + s * u + 0.05 * up, warm, 400.0, -u * cc + up * sc, CENTER_N, CENTER_SPILL)
            s += CENTERLINE_SPACING_M
        for k in range(4):                                               # threshold (green) and runway end (red)
            for side in (-1.0, 1.0):
                lat_off = side * (half - 0.6 - 3.0 * k)
                L.append((t - 0.6 * u + lat_off * v + 0.3 * up, green, 1500.0, -u, 6.0))
                L.append((t + (length + 0.6) * u + lat_off * v + 0.3 * up, red, 800.0, -u, 6.0))
        rows = [(i - (APPROACH_ROWS - 1) / 2.0) * APPROACH_ROW_SPACING_M for i in range(APPROACH_ROWS)]
        ca, sa = el(APPROACH_ELEV_DEG)
        aim = -u * ca + up * sa
        s = 30.5
        while s <= APPROACH_LENGTH_M and not tal:                        # the approach rows, lamp pairs
            for r in rows:
                for pair in (-0.6, 0.6):
                    lamp(t - s * u + (r + pair) * v + 0.4 * up, amber, 3000.0, aim, APPROACH_N, APPROACH_SPILL)
            s += APPROACH_LAMP_SPACING_M
        # eight xenon lamps at the head, two clusters of four 3 m apart, each aimed at the centreline FLOOD_AIM_M
        # down the runway (so the near ground is out of the beam, and the touchdown zone is in it)
        fl, aims = [], []
        back, lat_c, n_per = (TAL_XENON_BACK_M, TAL_XENON_LAT_M, 3) if tal else (FLOOD_BACK_M, FLOOD_LAT_M, 4)
        for side in (-1.0, 1.0):
            for k in range(n_per):
                lat_off = side * lat_c + 3.0 * (k - (n_per - 1) / 2.0)
                fl.append(t - back * u + lat_off * v + (TAL_XENON_HEIGHT_M if tal else FLOOD_HEIGHT_M) * up)
                a = (FLOOD_AIM_M + back) * u - lat_off * v - (FLOOD_AIM_M + back) * math.tan(math.radians(FLOOD_TILT_DEG)) * up
                aims.append(a / np.linalg.norm(a))
        n_real = len(fl)
        while len(fl) < 8:                               # the shader's eight: spares far overhead, pointing away, light nothing
            fl.append(t + 1.0e6 * up)
            aims.append(up.copy())
        self.flood_pos = np.array(fl)
        self.flood_aim = np.array(aims)
        if tal:
            self._tal_extras(L, X, t, u, v, up, half, length)
        if FLOOD_VISIBLE:                                # the lamps themselves, seen in the beam and, faintly, from any side
            for p_, a_ in zip(self.flood_pos[:n_real], self.flood_aim[:n_real]):
                L.append((p_, (0.9, 0.95, 1.0), FLOOD_CD, a_, FLOOD_EXP))
                L.append((p_, (0.9, 0.95, 1.0), FLOOD_CD * FLOOD_SPILL, a_, 0.0))
        self.papi = np.full(len(L), np.nan)
        self.strobe = np.zeros(len(L), bool)
        for x in X:
            L.append(x[:5])
            self.papi = np.append(self.papi, x[5])
            self.strobe = np.append(self.strobe, x[6])
        self.pos = np.array([l[0] for l in L])
        self.col = np.array([l[1] for l in L], float)
        self.cd = np.array([l[2] for l in L], float)
        self.aim = np.array([l[3] for l in L])
        self.n = np.array([l[4] for l in L], float)
        self.pos_ef = site.ef + self.pos @ site.ef_to_enu
        self.aim_ef = self.aim @ site.ef_to_enu

    def _tal_extras(self, L, X, t, u, v, up, half, length):
        """The TAL runway's own lamps beyond the SLF's kinds: portable approach lights, the dual PAPI and its strobes, the ball and bar lights.
        X gets (pos, colour, candela, aim, n, PAPI turn angle (nan: none), strobe)."""
        white, red = (1.0, 0.95, 0.85), (1.0, 0.1, 0.05)
        el = lambda deg: (math.cos(math.radians(deg)), math.sin(math.radians(deg)))
        ca, sa = el(APPROACH_ELEV_DEG)
        up_aim = -u * ca + up * sa
        # portable approach lights: a centreline row every 100 ft from the threshold out 3,000 ft (the underrun and its extension), and a bar of five
        # across it every 500 ft from 1,500 ft (the figure's crossbars)
        s = 30.5
        while s <= 3000.0 * FT + 1e-6:
            X.append((t - s * u + 0.3 * up, white, TAL_FLASH_CD, up_aim, APPROACH_N, np.nan, False))
            s += 100.0 * FT
        for k in range(1500, 3001, 500):
            for j in range(-2, 3):
                if j:
                    X.append((t - k * FT * u + j * 7.5 * v + 0.3 * up, white, TAL_FLASH_CD, up_aim, APPROACH_N, np.nan, False))
        # the dual PAPI: four lights across the extended centreline at each of the two distances, facing the approach, 17 degrees up
        pe, pse = el(TAL_PAPI_ELEV_DEG)
        papi_aim = -u * pe + up * pse
        for back in TAL_PAPI_BACK_M:
            for i, ang in enumerate(TAL_PAPI_GLIDE_DEG):
                X.append((t - back * u + (i - 1.5) * TAL_PAPI_SPACING_M * v + 0.8 * up, white, TAL_PAPI_CD, papi_aim, TAL_PAPI_N, ang, False))
        se, sse = el(5.0)
        for side in (-1.0, 1.0):                                         # the nominal bar's night strobes, a little beyond its ends
            X.append((t - TAL_PAPI_BACK_M[1] * u + side * (2.0 * TAL_PAPI_SPACING_M + 6.0) * v + 0.8 * up, white, TAL_STROBE_CD,
                      -u * se + up * sse, 8.0, np.nan, True))
        # ball (red, a row of three level with the ground) at 1,700 ft and bar (white, a stack) at 2,200 ft, on the left, set at the heights of the
        # 1.5-degree path that touches down at 2,500 ft: a pilot on it sees the ball superimposed on the bar lamp for 1.5 degrees
        left = -v * (half + TAL_BALL_BAR_LAT_M)
        ba, bsa = el(3.0)
        aim = -u * ba + up * bsa
        h_ball = (TAL_TOUCHDOWN_FT - TAL_BALL_FT) * FT * math.tan(math.radians(1.5))
        for j in (-1.0, 0.0, 1.0):
            X.append((t + TAL_BALL_FT * FT * u + left + j * 1.0 * u + h_ball * up, red, TAL_BALL_BAR_CD, aim, 12.0, np.nan, False))
        for glide in (1.0, 1.25, 1.5, 1.75, 2.0):
            h_bar = (TAL_TOUCHDOWN_FT - TAL_BAR_FT) * FT * math.tan(math.radians(glide))
            X.append((t + TAL_BAR_FT * FT * u + left + h_bar * up, white, TAL_BALL_BAR_CD, aim, 12.0, np.nan, False))


LIGHTS_FILE = os.environ.get("NSTS_LIGHTS_FILE")
_lights_seen = [0.0, 0.0]                                           # (mtime, last check)
LIGHT_KNOBS = {'flood_gain': 'FLOOD_GAIN', 'flood_exp': 'FLOOD_EXP', 'flood_aim_m': 'FLOOD_AIM_M',
               'flood_tilt_deg': 'FLOOD_TILT_DEG', 'flood_lat_m': 'FLOOD_LAT_M', 'flood_height_m': 'FLOOD_HEIGHT_M',
               'flood_back_m': 'FLOOD_BACK_M', 'flood_spill': 'FLOOD_SPILL', 'flood_visible': 'FLOOD_VISIBLE',
               'flood_cd': 'FLOOD_CD', 'lamp_gain': 'LAMP_GAIN', 'hirl_spacing_m': 'HIRL_SPACING_M',
               'approach_rows': 'APPROACH_ROWS', 'night_terrain': 'NIGHT_AMB', 'night_terrain_high': 'NIGHT_AMB_HIGH',
               'night_alt_lo_km': 'NIGHT_ALT_LO_KM', 'night_alt_hi_km': 'NIGHT_ALT_HI_KM',
               'edge_elev_deg': 'EDGE_ELEV_DEG', 'edge_n': 'EDGE_N', 'edge_spill': 'EDGE_SPILL',
               'center_elev_deg': 'CENTER_ELEV_DEG', 'center_n': 'CENTER_N', 'center_spill': 'CENTER_SPILL',
               'approach_elev_deg': 'APPROACH_ELEV_DEG', 'approach_n': 'APPROACH_N', 'approach_spill': 'APPROACH_SPILL',
               'tal_xenon_height_m': 'TAL_XENON_HEIGHT_M', 'tal_xenon_back_m': 'TAL_XENON_BACK_M', 'tal_xenon_lat_m': 'TAL_XENON_LAT_M',
               'tal_papi_cd': 'TAL_PAPI_CD', 'tal_strobe_cd': 'TAL_STROBE_CD', 'tal_flash_cd': 'TAL_FLASH_CD',
               'tal_ball_bar_cd': 'TAL_BALL_BAR_CD', 'tal_papi_spacing_m': 'TAL_PAPI_SPACING_M'}


def light_tweaks(site):
    """NSTS_LIGHTS_FILE: a JSON object of the knobs above (night_preview.py writes it as you type), re-read when it
    changes, so the lights can be tuned while the picture moves."""
    if not LIGHTS_FILE:
        return
    now = time.monotonic()
    if now - _lights_seen[1] < 0.3:
        return
    _lights_seen[1] = now
    try:
        mt = os.stat(LIGHTS_FILE).st_mtime
        if mt == _lights_seen[0]:
            return
        import json
        with open(LIGHTS_FILE) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return
    _lights_seen[0] = mt
    g = globals()
    for k, v in d.items():
        name = LIGHT_KNOBS.get(k)
        if name == 'NIGHT_AMB':
            EarthLayer.NIGHT_AMB = float(v)
        elif name:
            g[name] = type(g[name])(v)
    site._slf = None


def slf_lights(site):
    light_tweaks(site)
    lights = getattr(site, '_slf', None)
    key = (lit_name(site), LIGHTING['runway_reduced'])               # the lamps are rebuilt when either changes
    if lights is None or lights[0] != key:
        lights = site._slf = (key, SlfLights(site, key[0]))
    return lights[1]


class LampLayer(PointLayer):
    """The lit runway's lamps as points in the Earth's buffer (colour 0 only: the transparency target is
    left as the ground wrote it)."""
    target = 'earth'
    MAX_GLARE_DEG = 0.25                # a lamp's glare, in angle: bigger as it nears
    GROW_EXP, GROW_MAX = 0.3, 8.0

    def __init__(self, exposure):
        super().__init__(exposure, 'lamps')

    def draw(self, res, view, fs):
        site = res.site
        if not runway_lights_live() or site is None:
            return
        m = fs.m50_to_ef
        if m is None and fs.unix is not None:
            m = gmst_matrix(fs.unix)
        if m is None:
            return
        o_ef = m @ view_eye(view, fs)
        if np.linalg.norm(o_ef - site.ef) > 80e3:
            return
        if is_tal(site):                                     # a TAL site's runway being landed on (always: there is no --lit-runway for them)
            RUNWAY_LIGHTS['tal'][site.code] = pick_lit_runway(o_ef, site.height, lit_name(site), lit_table(site))
        elif RUNWAY_LIGHTS.get('auto'):                      # the runway being landed on
            RUNWAY_LIGHTS['runway'] = pick_lit_runway(o_ef, site.height, RUNWAY_LIGHTS['runway'])
        lamps = slf_lights(site)
        rel = lamps.pos_ef - o_ef
        d = np.linalg.norm(rel, axis=1)
        w = rel / d[:, None]
        cosang = -np.sum(w * lamps.aim_ef, axis=1)
        factor = np.where(lamps.n < 0.0, np.abs(cosang) ** np.abs(lamps.n), np.clip(cosang, 0.0, 1.0) ** np.maximum(lamps.n, 0.0))
        fade = 0.0                                          # no Sun known (no date): no way to say it is night, so unlit
        if fs.sky is not None:
            sun = unit(m @ J2000_TO_M50 @ fs.sky.pos['sun'])
            mus = float(np.dot(site.ef / np.linalg.norm(site.ef), sun))
            t = min(max((mus + 0.1) / 0.15, 0.0), 1.0)
            fade = 1.0 - t * t * (3.0 - 2.0 * t)                        # lamps in daylight: off (they are lit for night landings only)
        col = lamps.col
        cd = lamps.cd
        if np.any(np.isfinite(lamps.papi)) or np.any(lamps.strobe):
            col = col.copy()
            enu = site.ef_to_enu @ (o_ef - site.ef)                    # the eye in the site's frame, to see each PAPI light from the angle it turns at
            rel_e = lamps.pos - enu
            ang = np.degrees(np.arctan2(-rel_e[:, 2], np.hypot(rel_e[:, 0], rel_e[:, 1])))
            isp = np.isfinite(lamps.papi)
            white = np.clip((ang - lamps.papi) / 0.1 + 0.5, 0.0, 1.0)  # over a tenth of a degree
            col[isp] = (white[isp, None] * np.array([1.0, 0.95, 0.85]) + (1.0 - white[isp, None]) * np.array([1.0, 0.1, 0.05]))
            if np.any(lamps.strobe) and (time.monotonic() % TAL_STROBE_PERIOD_S) >= TAL_STROBE_ON_S:
                cd = np.where(lamps.strobe, 0.0, cd)
        lux = cd * factor * LAMP_GAIN * fade / (d * d)
        keep = lux > 1e-12
        if not np.any(keep):
            return
        data = np.empty((int(np.count_nonzero(keep)), 7), np.float32)
        data[:, 0:3] = (w[keep] @ m) @ J2000_TO_M50                    # J2000, as the star program wants
        data[:, 3] = -2.5 * np.log10(lux[keep] / LUX_MAG0)
        data[:, 4:7] = col[keep]
        if getattr(res, 'lampVbo', None) is None:
            res.lampVbo = GL.glGenBuffers(1)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, res.lampVbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, data.nbytes, data, GL.GL_DYNAMIC_DRAW)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, 0)
        GL.glDrawBuffers(1, [GL.GL_COLOR_ATTACHMENT0])
        self.draw_points(res, view, fs, res.lampVbo, data.shape[0])
        GL.glDrawBuffers(2, [GL.GL_COLOR_ATTACHMENT0, GL.GL_COLOR_ATTACHMENT1])


# --------------------------------------------------------------------------
# Other vehicles (the ISS): real 3-D models, in front of the Earth (drawn into
# the Earth's buffers, opaque), lit by the Sun -- less the part of its disk the
# Earth hides, so they go dark in the Earth's shadow -- with a little
# earthshine.  A vehicle beyond the Earth's limb (the Earth between) isn't
# drawn; at such ranges it would be well under a pixel anyway.

MODEL_VS = """
#version 410 core
in vec3 aPos;
in vec3 aNrm;
in vec2 aUv;
uniform mat3 uRot;              // vehicle body -> camera
uniform vec3 uTrans;            // the vehicle's origin in the camera frame, m
uniform vec2 uTan;
uniform float uNear, uFar;
// CENTROID: multisampled, an edge pixel's colour is computed once for its
// covered samples -- by default at the pixel's centre, which may lie off the
// triangle, where the texture coordinates and normal are extrapolated past
// its edge: a line of wrong, often bright, pixels crawling along every
// outline against black space.  At the covered samples' centroid instead.
out vec3 wNrm;                  // body frame (the geometry shader's, which forwards
out vec3 wPos;                  // them, as centroid, to the fragment stage)
out vec2 wUv;
out float wDist;                // the camera-frame depth, for the fragment's own
void main() {
    vec3 c = uRot * aPos + uTrans;
    // Depth linear in distance over just this vehicle's span: exact to well
    // under a millimetre in 24 bits.  (Clipping only: the depth tested is the
    // fragment's own, below.)
    float z = ((c.z - uNear) / (uFar - uNear)) * 2.0 - 1.0;
    gl_Position = vec4(c.x / uTan.x, c.y / uTan.y, z * c.z, c.z);
    wDist = c.z;
    wNrm = aNrm;
    wPos = aPos;
    wUv = aUv;
}
"""

# THIN FEATURES.  A strut under a pixel across, lit by the Sun against black
# space, is hit by one sample and missed by the next as the station moves: a
# bright dot crawling along the line -- "crawling ants", and the eye is made
# for it.  Multisampling averages it, in steps of a quarter of a pixel; what
# is left is the contrast.  So each triangle's smallest width on the screen,
# its altitude over its longest edge in pixels, scales its brightness:
# a full pixel or more as it is, a sliver at uThinGain of it (--thin-gain).
MODEL_GS = """
#version 410 core
layout(triangles) in;
layout(triangle_strip, max_vertices = 3) out;
in vec3 wNrm[];
in vec3 wPos[];
in vec2 wUv[];
in float wDist[];
centroid out vec3 vNrm;
centroid out vec3 vPos;
centroid out vec2 vUv;
centroid out float vDist;
flat out float vThin;           // 1: a pixel or more across; 0: a hair
uniform vec2 uViewPx;           // the target's size, pixels
const float WIDE_PX = 1.25;     // wide enough to need no help
void main() {
    float thin = 1.0;
    vec4 a = gl_in[0].gl_Position, b = gl_in[1].gl_Position, c = gl_in[2].gl_Position;
    if (a.w > 0.0 && b.w > 0.0 && c.w > 0.0) {
        vec2 pa = a.xy / a.w * 0.5 * uViewPx, pb = b.xy / b.w * 0.5 * uViewPx,
             pc = c.xy / c.w * 0.5 * uViewPx;
        float twice = abs((pb.x - pa.x) * (pc.y - pa.y) - (pc.x - pa.x) * (pb.y - pa.y));
        float longest = max(length(pb - pa), max(length(pc - pb), length(pa - pc)));
        thin = clamp(twice / max(longest, 1e-6) / WIDE_PX, 0.0, 1.0);
    }
    for (int i = 0; i < 3; i++) {
        gl_Position = gl_in[i].gl_Position;
        vNrm = wNrm[i];
        vPos = wPos[i];
        vUv = wUv[i];
        vDist = wDist[i];
        vThin = thin;
        EmitVertex();
    }
    EndPrimitive();
}
"""

MODEL_FS = """
#version 410 core
centroid in vec3 vNrm;
centroid in vec3 vPos;
centroid in vec2 vUv;
centroid in float vDist;
flat in float vThin;
uniform float uThinGain;
uniform float uNear, uFar;
layout(location = 0) out vec4 fragColor;
layout(location = 1) out vec4 fragTrans;
uniform sampler2D uTex;
uniform int uHasTex;
uniform vec4 uColor;
uniform vec3 uSunB;             // the Sun's direction, body frame
uniform vec3 uEyeB;             // the eye, body frame, m
uniform vec3 uEarthB;           // the Earth's direction (nadir), body frame
uniform float uSunE, uSunVis, uEarthLit;
uniform vec3 uLampPos[8];       // the pad's searchlights, this model's frame (m)
uniform vec3 uLampAim[8];
uniform float uLampCdv[8];
uniform float uLampExp, uLampOn, uLampGain;
uniform sampler2D uSLampTex;   // the structure\'s own warm lamps (sodium / incandescent), this model\'s frame: xyz per texel, 1024 a row
uniform int uSLampN;
uniform float uSLampCd, uSLampReach;
uniform vec3 uSLampCol, uWash;
uniform vec3 uFlPos[8];         // its white floodlights
uniform vec3 uFlAim[8];
uniform float uFlCd, uFlExp;
uniform int uShN;               // the Orbiter's own shadow: its convex solids, 8 planes (n.xyz, d: inside n.p <= d) each, in ITS body frame (m)
uniform vec4 uShPl[64];
uniform vec3 uShO, uShCg;       // p_orbiter = transpose(uShR) * (p_target - uShO) + uShCg
uniform mat3 uShR;
uniform int uOdsN;              // the Orbiter's docking lights, in this model's frame: position, aim, peak candela, cosine exponent
uniform vec3 uOdsPos[8];
uniform vec3 uOdsAim[8];
uniform float uOdsI[8], uOdsExp[8];
uniform float uOdsGain;         // lux -> this shader's irradiance units (the Sun's is uSunE)
const float PI = 3.14159265358979;
// Whether the Orbiter's solids hide the Sun from this point: a ray toward the Sun against each convex solid (slabs).
float orbiterLit(vec3 pt) {
    if (uShN == 0) return 1.0;
    vec3 o = transpose(uShR) * (pt - uShO) + uShCg;
    vec3 s = transpose(uShR) * uSunB;
    for (int k = 0; k < uShN; k++) {
        float t0 = -1.0e9, t1 = 1.0e9;
        bool miss = false;
        for (int j = 0; j < 8; j++) {
            vec4 pl = uShPl[k * 8 + j];
            if (pl.x == 0.0 && pl.y == 0.0 && pl.z == 0.0) continue;
            float den = dot(pl.xyz, s), num = pl.w - dot(pl.xyz, o);
            if (abs(den) < 1.0e-7) { if (num < 0.0) { miss = true; break; } }
            else if (den > 0.0) t1 = min(t1, num / den);
            else t0 = max(t0, num / den);
        }
        if (!miss && t0 < t1 && t1 > 0.02) return 0.0;
    }
    return 1.0;
}
void main() {
    vec3 alb = uColor.rgb;
    if (uHasTex != 0) alb *= texture(uTex, vUv).rgb;
    vec3 n = normalize(vNrm);
    vec3 toEye = normalize(uEyeB - vPos);
    if (dot(n, toEye) < 0.0) n = -n;                 // two-sided
    float lit = orbiterLit(vPos);
    float sun = max(dot(n, uSunB), 0.0) * uSunVis * lit;
    // Earthshine: the sunlit Earth below, broad (the Earth fills ~140 deg).
    float earth = 0.3 * uEarthLit * (0.5 + 0.5 * dot(n, uEarthB));
    vec3 h = normalize(uSunB + toEye);
    float spec = 0.04 * pow(max(dot(n, h), 0.0), 40.0) * uSunVis * lit * step(0.0, dot(n, uSunB));
    vec3 c = (alb / PI * (sun + earth + 0.01) + spec) * uSunE;
    if (uLampOn > 0.0) {                             // a night launch: the xenon searchlights on the structure
        float fe = 0.0;
        for (int i = 0; i < 8; i++) {
            vec3 tl = uLampPos[i] - vPos;
            float d = max(length(tl), 1.0);
            vec3 w = tl / d;
            fe += uLampCdv[i] * pow(max(dot(-w, uLampAim[i]), 0.0), uLampExp) * max(dot(n, w), 0.0) / (d * d);
        }
        c += alb / PI * fe * uLampGain * uLampOn * uWash;
        float fl = 0.0;
        for (int i = 0; i < 8; i++) {                // the white floods: beams, like the searchlights
            vec3 tl = uFlPos[i] - vPos;
            float d = max(length(tl), 1.0);
            vec3 w = tl / d;
            fl += uFlCd * pow(max(dot(-w, uFlAim[i]), 0.0), uFlExp) * max(dot(n, w), 0.0) / (d * d);
        }
        c += alb / PI * fl * uLampGain * uLampOn * uWash;
        float lo = 0.0;                              // the warm lamps: points shining down and out, uSLampReach m reach
        float reach2 = uSLampReach * uSLampReach;
        for (int i = 0; i < uSLampN; i++) {
            vec3 tl = texelFetch(uSLampTex, ivec2(i & 1023, i >> 10), 0).xyz - vPos;
            float d2 = dot(tl, tl);
            if (d2 > reach2) continue;
            float d = sqrt(d2) + 0.01;
            vec3 w = tl / d;
            lo += max(dot(n, w), 0.0) * (0.5 - 0.5 * w.z) / (d2 + 1.0);   // below the lamp: full; level: half; above: none
        }
        c += alb / PI * lo * uSLampCd * uSLampCol * uLampGain * uLampOn;
    }
    if (uOdsN > 0) {                                 // the Orbiter's docking lights on the target
        float lux = 0.0;
        for (int i = 0; i < uOdsN; i++) {
            vec3 tl = uOdsPos[i] - vPos;
            float d = max(length(tl), 0.3);
            vec3 w = tl / d;
            lux += uOdsI[i] * pow(max(dot(-w, uOdsAim[i]), 0.0), uOdsExp[i]) * max(dot(n, w), 0.0) / (d * d);
        }
        c += alb / PI * lux * uOdsGain;
    }
    c *= mix(uThinGain, 1.0, vThin);                 // slivers' brightness capped
    fragColor = vec4(c, 0.0);       // alpha 0: a vehicle here (no dither; see PRESENT_FS)
    fragTrans = vec4(0.0);
    // ITS OWN DEPTH, from its interpolated distance.  The depth the vertex
    // stage gives is linear in distance at the corners, but the rasterizer
    // interpolates it linearly across the screen, which is right only for
    // 1/z: along a long triangle seen obliquely it was off by ~L*L/(8d)
    // (14 cm on a 4.3 m drum at 17 m), and a lining 5 cm behind a surface
    // showed through it.  vDist is interpolated perspective-correctly.
    gl_FragDepth = clamp((vDist - uNear) / (uFar - uNear), 0.0, 1.0);
}
"""


class Model(object):
    """A prepared model (portview/fetch_assets.py): per material, vertices in
    the vehicle's body frame (m), triangles, colour and texture."""

    def __init__(self, path, point=True, shift=None):
        import json
        with open(os.path.join(path, "model.json")) as f:
            self.meta = json.load(f)
        z = np.load(os.path.join(path, "model.npz"))
        if shift is not None:           # a historical station's mesh is about its CG; the sim places the ISS by its structural origin
            z = {k: (v + np.asarray(shift, v.dtype) if k.startswith('pos') else v) for k, v in z.items()}
        self.point = point              # far away, a point by magnitude (vehicles only)
        self.parts = []
        for k, m in enumerate(self.meta['materials']):
            data = np.hstack([z['pos%d' % k], z['nrm%d' % k], z['uv%d' % k]]).astype(np.float32)
            img = load_rgb(os.path.join(path, m['texture'])) if m['texture'] else None
            self.parts.append(dict(data=data, idx=np.ascontiguousarray(z['idx%d' % k], np.uint32),
                                   color=m['color'], img=img))
        pos = np.vstack([z['pos%d' % k] for k in range(len(self.meta['materials']))])
        self.radius = float(np.max(np.linalg.norm(pos, axis=1)))
        self.allpos = pos[::max(1, len(pos) // 40000)].astype(np.float32)       # a sample of the vertices, for the running lights' places
        self.matpos = {m.get('name', ''): z['pos%d' % k] for k, m in enumerate(self.meta['materials'])
                       if m.get('name', '') in ('cells', 'cells aged', 'cells blue', 'cells kvant1', 'cells us', 'hull white', 'dm skin', 'blanket', 'blanket flat', 'metal', 'dark')}
        self.ready = False

    def build(self):
        """Buffers and textures, in the first view's (shared) context."""
        for p in self.parts:
            p['vbo'] = GL.glGenBuffers(1)
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, p['vbo'])
            GL.glBufferData(GL.GL_ARRAY_BUFFER, p['data'].nbytes, p['data'], GL.GL_STATIC_DRAW)
            p['ebo'] = GL.glGenBuffers(1)
            GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, p['ebo'])
            GL.glBufferData(GL.GL_ELEMENT_ARRAY_BUFFER, p['idx'].nbytes, p['idx'], GL.GL_STATIC_DRAW)
            p['count'] = len(p['idx'])
            p['tex'] = make_srgb_texture(p['img']) if p['img'] is not None else None
            for wrap in (GL.GL_TEXTURE_WRAP_S, GL.GL_TEXTURE_WRAP_T):
                if p['tex'] is not None:
                    GL.glTexParameteri(GL.GL_TEXTURE_2D, wrap, GL.GL_REPEAT)
            p['data'] = p['idx'] = p['img'] = None
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, 0)
        self.ready = True


# The launch pad's night lighting.  A night launch (STS-81, 04:27 EST) is lit by the pad's xenon searchlights: FORTY per
# pad, in FIVE clusters of eight round the pad's perimeter, 20 kW lamps of 6,000 K, giving 200 foot-candles (2,153 lux) on
# the stack before ignition and ~1,000 fc (10,764 lux) for the 5-6 s after SRB ignition (KSC release 76-97, 13 May 1997,
# "Photographic Exposure Guidelines for Night Space Shuttle Launches", via the owner's ChatGPT note -- not yet read in the
# original).  Photographs (STS-81-39B's long exposure; STS-133-39A, the lamp housings) show them on the ground or on short
# stands, tens to a few hundred metres out, beams passing the stack and on into the sky.  What NO document the project has
# gives is where the clusters stand, so the layout is a JUDGEMENT: five clusters (each drawn as one lamp of eight lamps'
# candela) one in each of five of the eight sectors of the pad's roughly octagonal perimeter (radius ~3,000 ft; the owner:
# WHICH five sectors and how far out are unknown), 500 m out by default, 4 m up, each aimed at the Orbiter 40 m above the
# pad, and the candela set so that together they give PAD_ILLUM_LUX on the stack at the aim point.  NSTS_PAD_LUX,
# NSTS_PAD_EXP (beam, cosine power) and NSTS_PAD_GAIN (exposure of the structure against the ground, 1) tune them.  The
# structures' own warm lamps and the exhaust's light are not modelled.
PAD_ILLUM_LUX = float(os.environ.get("NSTS_PAD_LUX", "2153"))
PAD_LAMP_EXP = float(os.environ.get("NSTS_PAD_EXP", "20"))
PAD_GAIN = float(os.environ.get("NSTS_PAD_GAIN", "1.0"))
PAD_GROUND_GAIN = float(os.environ.get("NSTS_PAD_GROUND_GAIN", "4.0"))   # the ground's exposure against the structure's: the lamps are aimed at the stack, so the ground gets their spill, and a photograph's exposure is set by the lit structure (a JUDGEMENT; see STS-81-39B)
PAD_SECTORS = [int(x) for x in os.environ.get("NSTS_PAD_SECTORS", "0,1,3,5,6").split(",")]   # which 5 of the 8 octagon sectors (centre azimuth 45 k deg E of N): UNKNOWN, a guess
PAD_CLUSTER_M = float(os.environ.get("NSTS_PAD_CLUSTER_M", "500"))   # the clusters' distance: UNKNOWN, inside the ~3,000 ft (914 m) octagon
PAD_CLUSTERS = tuple((45.0 * k, PAD_CLUSTER_M) for k in PAD_SECTORS)   # azimuth deg (E of N), m
PAD_LAMP_HEIGHT_M = 4.0
PAD_AIM_HEIGHT_M = 40.0
PAD_LIGHTS = {'obj': None, 'on': True}


def pad_lamp_defs():
    """(east, north, up) of each of the 8 slots, the unit aim (zero: no cluster there) and the peak candela."""
    out = []
    aimpt = np.array([0.0, 0.0, PAD_AIM_HEIGHT_M])
    for k in range(8):
        if k >= len(PAD_CLUSTERS):
            out.append((np.array([0.0, 0.0, 1.0e6]), np.zeros(3), 0.0))
            continue
        az, rad = PAD_CLUSTERS[k]
        a = math.radians(az)
        pos = np.array([rad * math.sin(a), rad * math.cos(a), PAD_LAMP_HEIGHT_M])
        d = aimpt - pos
        dist = float(np.linalg.norm(d))
        out.append((pos, d / dist, PAD_ILLUM_LUX * dist * dist / len(PAD_CLUSTERS)))
    return out


def pad_lamps_body(key):
    """The pad's lamps in the model's own frame, for the pad object named key (or None)."""
    g = PAD_LIGHTS['obj']
    if g is None or g.key != key or not PAD_LIGHTS['on']:
        return None
    return g.lamps_body


def pad_lights_site(site):
    """The pad's lamps and aims in a landing site's east-north-up frame (None without a pad)."""
    g = PAD_LIGHTS['obj']
    if g is None or not PAD_LIGHTS['on']:
        return None
    c = getattr(site, '_pad', None)
    if c is None or c[0] is not g:
        pos = (g.lamps_ef - site.ef) @ site.ef_to_enu.T
        aim = g.aims_ef @ site.ef_to_enu.T
        c = site._pad = (g, pos, aim)
    return c[1], c[2], g.cd


GLOW_VS = """
#version 410 core
in vec3 aPos;
uniform mat3 uRot;
uniform vec3 uTrans;
uniform vec2 uTan;
uniform float uNear, uFar, uPxPerM, uSizeM, uMinPx;
out float vDist;
void main() {
    vec3 c = uRot * aPos + uTrans;
    float z = ((c.z - uNear) / (uFar - uNear)) * 2.0 - 1.0;
    gl_Position = vec4(c.x / uTan.x, c.y / uTan.y, z * c.z, c.z);
    vDist = c.z;
    gl_PointSize = clamp(uPxPerM * uSizeM * 2.0 / max(c.z, 0.5), uMinPx, 48.0);
}
"""
GLOW_FS = """
#version 410 core
in float vDist;
uniform float uNear, uFar, uGlow, uSharp;
uniform vec3 uCol;
layout(location = 0) out vec4 fragColor;
layout(location = 1) out vec4 fragTrans;
void main() {
    float d = length(gl_PointCoord - vec2(0.5)) * 2.0;
    if (d > 1.0) discard;
    float f = exp(-14.0 * d * d) + 0.35 * exp(-3.0 * d * d);       // a hot core in a wide soft halo, like a bright lamp's bloom
    if (uSharp > 1.5) f = (1.0 - smoothstep(0.55, 1.0, d)) + 0.25 * exp(-4.0 * d * d);     // a small lit disc (a lamp seen at hundreds of feet is a few pixels across, and the owner's night render showed point cores as dim as stars)
    else if (uSharp > 0.5) f = exp(-9.0 * d * d);                         // a point source (nothing to scatter it): the core alone
    fragColor = vec4(uCol * uGlow * f, 0.0);
    fragTrans = vec4(0.0);
    gl_FragDepth = clamp((vDist - uNear) / (uFar - uNear), 0.0, 1.0);
}
"""
STRUCT_LAMP_CD = float(os.environ.get("NSTS_STRUCT_LAMP_CD", "6000"))     # a 150 W high-pressure sodium lamp: ~15,000 lm, ~1,200 cd
STRUCT_LAMP_CELL_M = float(os.environ.get("NSTS_STRUCT_LAMP_CELL_M", "3"))     # the photographs (STS-114/121/122/28): ~3 m apart along a layer (owner, from the people in them)
STRUCT_LAMP_MAX = int(os.environ.get("NSTS_STRUCT_LAMP_MAX", "4096"))
STRUCT_LAMP_CULL_M = float(os.environ.get("NSTS_STRUCT_LAMP_CULL_M", "90"))      # lamps farther than this from the eye are not lit-from (reach + the distance the eye sees lit surfaces at)
STRUCT_LAMP_RGB = tuple(float(x) for x in os.environ.get("NSTS_STRUCT_LAMP_RGB", "1.0,0.55,0.22").split(","))   # the warm lamps' colour, linear
# The structure's overall colour under the pad lights.  In STS-114-39B the vehicle is neutral (Orbiter #99989B) and the
# fixed service structure's lattice is orange-brown (#7E5C45; means of the non-black pixels).  IN LINEAR LIGHT (the
# photograph's values are sRGB: ^2.2) that is R:G:B = 1 : 0.50 : 0.27; the steel's own albedo is 1 : 0.96 : 0.90, so the
# light on it is ~1 : 0.52 : 0.30.  That is ~25% white (the xenon's spill) and ~75% a high-pressure sodium lamp's light
# (linear ~1 : 0.37 : 0.05; the owner's ChatGPT: 400-1,000 W HPS floods on the FSS, RSS and MLP, no layout known).  The
# xenon and flood terms on the structure are multiplied by this; the vehicle is another shader and stays white.  (The first
# value, 1 : 0.73 : 0.55, matched the photograph's SRGB ratio as though it were linear: too pale.)
PAD_WASH_RGB = tuple(float(x) for x in os.environ.get("NSTS_PAD_WASH_RGB", "1.0,0.52,0.30").split(","))
STRUCT_GLOW_RGB = tuple(float(x) for x in os.environ.get("NSTS_STRUCT_GLOW_RGB", "0.94,1.0,0.965").split(","))   # the fixtures as drawn: the owner measures the lamps in the photographs at #F8FFFB (linear 0.94,1.0,0.965), near white
STRUCT_LAMP_REACH_M = float(os.environ.get("NSTS_STRUCT_LAMP_REACH_M", "40"))
STRUCT_GLOW = float(os.environ.get("NSTS_STRUCT_GLOW", "4.0"))
STRUCT_GLOW_SIZE_M = float(os.environ.get("NSTS_STRUCT_GLOW_SIZE_M", "0.9"))     # the bloom's diameter on a lamp (the lamp itself is ~0.3 m)
FLOOD_STRUCT_CD = float(os.environ.get("NSTS_STRUCT_FLOOD_CD", "6.0e5"))
FLOOD_STRUCT_EXP = 6.0


def structure_lamps(model, cell=None, maxn=None):
    """The pad structure's own warm lamps, PLACED BY RULE from the model (it has none): one under each overhang, below a
    downward-facing surface (platform undersides, the access arm's belly, the MLP's deck) -- the photographs
    (STS-114/121/122/28 at 39A/39B) show rows of them along exactly those, a few metres apart.  The largest down-facing
    triangle in each cell-metre cell above 2.5 m gets one, 0.4 m below it; at most maxn, the biggest areas first.  A
    JUDGEMENT of where and how many; the lamp type is the photographs' warm colour, not a documented fixture."""
    cell = cell or STRUCT_LAMP_CELL_M
    maxn = maxn or STRUCT_LAMP_MAX
    best = {}
    for p in model.parts:
        if p.get('data') is None:
            continue
        P = p['data'][:, :3].astype(np.float64)
        I = p['idx'].reshape(-1, 3)
        a, b, c = P[I[:, 0]], P[I[:, 1]], P[I[:, 2]]
        nv = np.cross(b - a, c - a)
        A = np.linalg.norm(nv, axis=1) / 2.0
        nz = nv[:, 2] / np.maximum(2.0 * A, 1e-12)
        sel = (nz < -0.8) & (A > 0.5)
        cen = ((a + b + c) / 3.0)[sel]
        for q, ar in zip(cen, A[sel]):
            if q[2] < 2.5:
                continue
            k = tuple(np.floor(q / cell).astype(int))
            if k not in best or ar > best[k][0]:
                best[k] = (ar, q)
    items = sorted(best.values(), key=lambda t: -t[0])[:maxn]
    lamps = np.array([q - np.array([0.0, 0.0, 0.4]) for _, q in items], np.float32).reshape(-1, 3)
    if STRUCT_LAMP_OCCLUDE and len(lamps):
        lamps = lamps[lamps_seen_from_stack(model, lamps)]
    return lamps


STRUCT_LAMP_OCCLUDE = os.environ.get("NSTS_STRUCT_LAMP_OCCLUDE", "1") != "0"
STACK_EYE_Z_M = (30.0, 36.0, 45.0, 60.0, 90.0, 150.0, 300.0, 600.0)     # heights of the Orbiter's windows up the pad, then the climb (model frame, m)
STACK_EYE_RING_M = 5.0


def lamps_seen_from_stack(model, lamps, vox=1.0, step=0.5):
    """Which lamps can be seen from SOME window position of the Orbiter on the pad and on its climb: a ray from an eye
    on the stack axis (a ring of five points round it, at each of STACK_EYE_Z_M) to the lamp, marched through a 1 m
    voxel model of the structure's surfaces, must not enter a solid voxel before the last 1.5 m.  A lamp under a deck
    the windows can never see past (the lower levels, the MLP's trench) lights nothing the crew can see, so it is not
    simulated.  The structure's surfaces are sampled every 0.5 m (a thin plate still closes its voxels)."""
    pts = []
    for p in model.parts:
        if p.get('data') is None:
            continue
        P = p['data'][:, :3].astype(np.float64)
        I = p['idx'].reshape(-1, 3)
        a, b, c = P[I[:, 0]], P[I[:, 1]], P[I[:, 2]]
        area = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2.0
        n = np.minimum(np.ceil(area / (step * step)).astype(int) + 1, 400)
        k = np.repeat(np.arange(len(a)), n)
        u, v = np.random.default_rng(1).random((2, len(k)))
        f = u + v > 1.0
        u[f], v[f] = 1.0 - u[f], 1.0 - v[f]
        pts.append(a[k] + (b[k] - a[k]) * u[:, None] + (c[k] - a[k]) * v[:, None])
    P = np.vstack(pts)
    lo = np.minimum(P.min(axis=0), lamps.min(axis=0)) - 2.0
    hi = np.maximum(P.max(axis=0), lamps.max(axis=0)) + 2.0
    hi[2] = max(hi[2], max(STACK_EYE_Z_M) + 2.0)
    dim = np.ceil((hi - lo) / vox).astype(int) + 1
    occ = np.zeros(dim, bool)
    ij = np.floor((P - lo) / vox).astype(int)
    occ[ij[:, 0], ij[:, 1], ij[:, 2]] = True
    sx, sy = GANTRY_STACK
    eyes = []
    for z in STACK_EYE_Z_M:
        eyes.append((sx, sy, z))
        for k in range(4):
            a = math.pi / 2.0 * k
            eyes.append((sx + STACK_EYE_RING_M * math.cos(a), sy + STACK_EYE_RING_M * math.sin(a), z))
    seen = np.zeros(len(lamps), bool)
    L = lamps.astype(np.float64)
    for e in eyes:
        e = np.array(e)
        d = L - e
        dist = np.linalg.norm(d, axis=1)
        for i in np.nonzero(~seen)[0]:
            t = np.arange(0.0, max(dist[i] - 1.5, 0.0), step)
            q = e + d[i] / dist[i] * t[:, None]
            g = np.floor((q - lo) / vox).astype(int)
            g = np.clip(g, 0, dim - 1)
            ok = not occ[g[:, 0], g[:, 1], g[:, 2]].any()
            seen[i] = ok
    return seen


def structure_floods(model):
    """White floodlights on the pad structure, in the model's frame, placed from the MLP's own vertices: four at the
    deck's corners, 3 m up and 1.5 m in, aimed at the stack (STS-114-39B, STS-121-39B: bright white fixtures at the deck
    rail) and four under the deck, 0.5 m below its underside and 4 m in from its corners, lighting the crawler and the
    trench.  Positions and strengths are JUDGEMENTS from the photographs' look."""
    sx, sy = GANTRY_STACK
    names = [m['name'] for m in model.meta['materials']]

    def verts(kind):
        v = [pt['data'][:, :3] for pt, n in zip(model.parts, names) if kind in n and pt.get('data') is not None]
        return np.vstack(v).astype(np.float64) if v else np.zeros((0, 3))
    pos, aim = [], []
    for kind, dz, inset, tgt_z in (('mlp_top', 3.0, 1.5, 45.0), ('mlp_under', -0.5, 4.0, 0.0)):
        V = verts(kind)
        c = V.mean(axis=0) if len(V) else np.array([0.0, 0.0, 10.0])
        for sxn, syn in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            if len(V):
                q = V[np.argmax(sxn * (V[:, 0] - c[0]) + syn * (V[:, 1] - c[1]))].copy()
            else:
                q = np.array([c[0] + 24.0 * sxn, c[1] + 24.0 * syn, c[2]])
            d = np.array([c[0] - q[0], c[1] - q[1], 0.0])
            q = q + inset * d / max(np.linalg.norm(d), 1e-9)
            q[2] = (V[:, 2].max() if kind == 'mlp_top' and len(V) else V[:, 2].min() if len(V) else q[2]) + dz
            a_ = np.array([sx, sy, tgt_z]) - q
            pos.append(q); aim.append(a_ / np.linalg.norm(a_))
    return np.array(pos, np.float32), np.array(aim, np.float32)


class GroundObject(object):
    """A model fixed to the ground (the launch pad's structures): its frame
    east-north-up at a geodetic point on PASS's ellipsoid, turned by heading
    (deg, clockwise from north) -- placed each frame through the Earth's
    orientation, so it turns with the Earth like everything on the ground."""

    def __init__(self, key, lat, lon, height, heading=0.0, offset=(0.0, 0.0)):
        self.key = key
        self.offset = offset            # the model point (east, north, m) placed at lat, lon
        e2 = 1.0 - (EARTH_B / EARTH_A) ** 2
        la, lo = math.radians(lat), math.radians(lon)
        Nr = EARTH_A / math.sqrt(1.0 - e2 * math.sin(la) ** 2)
        self.ef = np.array([(Nr + height) * math.cos(la) * math.cos(lo),
                            (Nr + height) * math.cos(la) * math.sin(lo),
                            (Nr * (1.0 - e2) + height) * math.sin(la)])
        east = np.array([-math.sin(lo), math.cos(lo), 0.0])
        north = np.array([-math.sin(la) * math.cos(lo), -math.sin(la) * math.sin(lo), math.cos(la)])
        up = np.cross(east, north)
        h = math.radians(heading)
        e2_, n2_ = math.cos(h) * east - math.sin(h) * north, math.sin(h) * east + math.cos(h) * north
        self.axes = np.column_stack([e2_, n2_, up])          # model -> Earth-fixed
        self.ef = self.ef - self.axes @ np.array([offset[0], offset[1], 0.0])
        # the stack's axis on the ground, and the lamps round it (pad_lamp_defs), in Earth-fixed and model frames
        axis_ef = self.ef + self.axes @ np.array([offset[0], offset[1], 0.0])
        enu = np.column_stack([east, north, up])
        defs = pad_lamp_defs()
        self.lamps_ef = np.array([axis_ef + enu @ d[0] for d in defs])
        self.aims_ef = np.array([enu @ d[1] for d in defs])
        self.cd = np.array([d[2] for d in defs])
        self.lamps_body = (np.array([self.axes.T @ (p - self.ef) for p in self.lamps_ef]),
                           np.array([self.axes.T @ a for a in self.aims_ef]), self.cd)

    def state(self, fs):
        m = fs.m50_to_ef if fs.m50_to_ef is not None else gmst_matrix(fs.unix)
        return m.T @ self.ef, m.T @ self.axes


class VehicleLayer(object):
    """The vehicles in TGT1 (by NORAD id), each with its model.  Far away
    its parts are thinner than a pixel and vanish, so a point like a star, by
    its magnitude when sunlit (the ISS: about -1.8 at 1000 km, full phase),
    fades in as it shrinks below FADE_PX pixels in radius; under MODEL_PX
    the model isn't drawn at all."""
    target = 'earth'
    SUN_E = 2.0 * math.pi               # as the Earth's ground
    MODEL_PX = 1.5
    FADE_PX = 3.0      # was 10: from 1.5 px the model is drawn, so a point as well would double the vehicle -- a lit
                       # ISS at 5 km is magnitude -13, which saturated to a white disk behind its own model
    MAG_1000KM = -1.8

    def __init__(self, models, exposure):
        self.models = models            # NORAD id -> Model
        self.points = PointLayer(exposure, 'vehicles')

    def draw(self, res, view, fs):
        if not fs.targets or fs.sky is None:
            return
        cam = fs.C @ view.basis                                  # camera -> M50
        eye = view_eye(view, fs)                                 # M50
        sun_m50 = J2000_TO_M50 @ fs.sky.pos['sun']
        for vid, (r, Cv) in fs.targets.items():
            model = self.models.get(vid)
            if model is None:
                continue
            d = r - eye
            dist = float(np.linalg.norm(d))
            if dist < 1e-3 or behind_earth(eye, r):
                continue
            rel = cam.T @ d                                      # camera frame, double
            if rel[2] < -model.radius:
                continue
            to_sun = sun_m50 - r
            dsun = float(np.linalg.norm(to_sun))
            sep = math.acos(max(-1.0, min(1.0, float(np.dot(to_sun / dsun, -r / np.linalg.norm(r))))))
            # ANGULAR RADII, not radius over distance: from a low orbit the Earth
            # subtends 71.6 degrees (asin(R/r)), not the 54.4 degrees R/r
            # gives, which brought the ISS out of the Earth's shadow some five
            # minutes early (owner, 2026-10-13: lit at 138/08:43:26; the orbit's
            # real shadow exit is 08:48:55).
            vis = uncovered_disk(math.asin(min(1.0, R_SUN / dsun)),
                                 math.asin(min(1.0, EARTH_A / float(np.linalg.norm(r)))), sep)
            px = model.radius / dist * (view.view_size()[0] / 2.0) / view.tanX
            if model.point and px < self.FADE_PX and vis > 0.01 and rel[2] > 0:
                # Phase: lit fraction seen from the eye, as a Lambert sphere.
                phase = 0.5 * (1.0 + float(np.dot(to_sun / dsun, -d / dist)))
                fade = min(1.0, (self.FADE_PX - px) / (self.FADE_PX - self.MODEL_PX))
                mag = (model.meta.get('mag_1000km', self.MAG_1000KM) + 5.0 * math.log10(dist / 1.0e6)
                       - 2.5 * math.log10(max(vis * phase * fade, 1e-6)))
                self._point(res, view, fs, J2000_TO_M50.T @ (d / dist), mag)
            if px < self.MODEL_PX:
                continue
            if not model.ready:
                model.build()
            sun_b = Cv.T @ (to_sun / dsun)
            dbg = os.environ.get("NSTS_PORTVIEW_DEBUG_SUN")      # a test: the Sun's direction in the ORBITER's body axes "x,y,z" (z is toward the belly), whatever it is
            if dbg and dbg != "night" and dist < 600.0:
                u_ = np.array([float(q) for q in dbg.split(",")])
                sun_b = Cv.T @ (fs.C @ (u_ / np.linalg.norm(u_)))
            earth_b = Cv.T @ (-r / np.linalg.norm(r))
            # The Earth below lit: the Sun's height over the sub-vehicle point.
            earth_lit = max(0.0, float(np.dot(r / np.linalg.norm(r), to_sun / dsun)))
            if dbg == "night" and dist < 600.0:
                vis = 0.0                                          # a test: orbital night, no sun and no earthshine
                earth_lit = 0.0
            U = res.modelU
            f32 = np.float32
            GL.glUseProgram(res.modelProg)
            GL.glUniformMatrix3fv(U["uRot"], 1, GL.GL_TRUE, (cam.T @ Cv).astype(f32))
            GL.glUniform3fv(U["uTrans"], 1, rel.astype(f32))
            GL.glUniform2f(U["uTan"], view.tanX, view.tanY)
            GL.glUniform1f(U["uNear"], max(0.05, dist - model.radius))
            GL.glUniform1f(U["uFar"], dist + model.radius)
            GL.glUniform3fv(U["uSunB"], 1, sun_b.astype(f32))
            GL.glUniform3fv(U["uEyeB"], 1, (Cv.T @ (-d)).astype(f32))
            GL.glUniform3fv(U["uEarthB"], 1, earth_b.astype(f32))
            GL.glUniform1f(U["uSunE"], self.SUN_E * adapt_gain(res,
                float(np.dot(eye / np.linalg.norm(eye), unit(sun_m50))), float(np.linalg.norm(eye)) - EARTH_A))
            GL.glUniform1f(U["uSunVis"], vis)
            GL.glUniform1f(U["uEarthLit"], earth_lit)
            near = dist < 600.0 and pad_lamps_body(vid) is None         # a rendezvous target close to the Orbiter, not a pad
            if near and os.environ.get("NSTS_PORTVIEW_SHADOW", "0") == "1":
                if not hasattr(res, "shadowPlanes"):
                    res.shadowPlanes = _orbiter_shadow_planes()
                nsol, planes = res.shadowPlanes
                O = Cv.T @ (fs.r - r)                      # the Orbiter's CG in the target's body frame
                R = Cv.T @ fs.C                            # Orbiter body -> target body
                GL.glUniform1i(U["uShN"], nsol)
                GL.glUniform4fv(U["uShPl"], 64, planes)
                GL.glUniform3fv(U["uShO"], 1, O.astype(f32))
                GL.glUniformMatrix3fv(U["uShR"], 1, GL.GL_TRUE, R.astype(f32))
                GL.glUniform3fv(U["uShCg"], 1, np.asarray(fs.cg, f32))
            else:
                GL.glUniform1i(U["uShN"], 0)
            lit_q = [q for q in range(5) if (EXT_LIGHTS['ods'] if q < 4 else EXT_LIGHTS['overhead'])] if near else []
            if near and (lit_q or EXT_LIGHTS['stream']):
                if not hasattr(res, "odsLights"):
                    res.odsLights = _ods_lights()
                pos_b, aim_b, cd_, ex_ = res.odsLights
                O = Cv.T @ (fs.r - r)
                R = Cv.T @ fs.C
                pp = np.zeros((8, 3), f32)
                aa = np.zeros((8, 3), f32)
                ii = np.zeros(8, f32)
                ee = np.ones(8, f32)
                nl = 0
                for q in lit_q:
                    pp[nl] = O + R @ (pos_b[q] - np.asarray(fs.cg, float))
                    aa[nl] = R @ aim_b[q]
                    ii[nl], ee[nl] = cd_[q], ex_[q]
                    nl += 1
                if EXT_LIGHTS['stream']:
                    sp = O + R @ (np.array(_structural(*STREAM_POS_IN)) - np.asarray(fs.cg, float))
                    pp[nl] = sp
                    aa[nl] = -sp / max(float(np.linalg.norm(sp)), 1e-6)         # held on the target
                    ee[nl] = math.log(0.1) / math.log(math.cos(math.radians(STREAM_BEAM / 2.0)))
                    ii[nl] = STREAM_CD * STREAM_T
                    if EXT_LIGHTS['stream_const']:           # the owner's display aid: the same illuminance on the target at every range (the astronauts could not see Mir's detail by the real lamp's 1 Mcd at 500 ft)
                        ii[nl] = STREAM_REF_CD * STREAM_T * (max(float(np.linalg.norm(sp)), 1.0) / STREAM_REF_M) ** 2
                    nl += 1
                if os.environ.get("NSTS_PORTVIEW_LIGHT_DEBUG") and time.time() - getattr(self, "_ldbgT", 0.0) > 3.0:
                    self._ldbgT = time.time()
                    print("portview: lamps nl=%d pos0=%s aim0=%s cd0=%.0f exp0=%.1f target-frame orbiter O=%s |O|=%.1f" % (nl, np.round(pp[0], 2), np.round(aa[0], 2), ii[0], ee[0], np.round(O, 1), float(np.linalg.norm(O))), flush=True)
                GL.glUniform1i(U["uOdsN"], nl)
                GL.glUniform3fv(U["uOdsPos"], 8, pp)
                GL.glUniform3fv(U["uOdsAim"], 8, aa)
                GL.glUniform1fv(U["uOdsI"], 8, ii)
                GL.glUniform1fv(U["uOdsExp"], 8, ee)
                GL.glUniform1f(U["uOdsGain"], self.SUN_E / SUN_LUX)
            else:
                GL.glUniform1i(U["uOdsN"], 0)
            lamps = pad_lamps_body(vid)
            if lamps is not None:
                mus = float(np.dot(to_sun / dsun, r / np.linalg.norm(r)))     # the Sun's height over the pad
                GL.glUniform3fv(U["uLampPos"], 8, lamps[0].astype(f32))
                GL.glUniform3fv(U["uLampAim"], 8, lamps[1].astype(f32))
                GL.glUniform1fv(U["uLampCdv"], 8, lamps[2].astype(f32))
                GL.glUniform1f(U["uLampExp"], PAD_LAMP_EXP)
                GL.glUniform1f(U["uLampGain"], FLOOD_GAIN * PAD_GAIN)
                GL.glUniform1f(U["uLampOn"], 1.0 - min(max((mus + 0.1) / 0.12, 0.0), 1.0))
                sl = getattr(model, 'slamps', None)
                n_ = 0
                if sl is not None and len(sl) and not LIGHTING['pad_reduced']:
                    # Only the lamps that can light what the eye sees are lit: those within the lamp's reach plus the
                    # visible distance (STRUCT_LAMP_CULL_M) of the eye, reselected when the eye has moved 10 m.
                    eye = (Cv.T @ (-d)).astype(np.float64)
                    last = getattr(model, 'slampEye', None)
                    if last is None or np.linalg.norm(eye - last) > 10.0:
                        model.slampEye = eye
                        sel = sl[np.linalg.norm(sl - eye, axis=1) < STRUCT_LAMP_CULL_M]
                        model.slampN = len(sel)
                        rows = max(1, (model.slampN + 1023) // 1024)
                        buf = np.zeros((rows * 1024, 3), f32)
                        buf[:model.slampN] = sel
                        if not hasattr(model, 'slampTex'):
                            model.slampTex = GL.glGenTextures(1)
                        GL.glActiveTexture(GL.GL_TEXTURE1)
                        GL.glBindTexture(GL.GL_TEXTURE_2D, model.slampTex)
                        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGB32F, 1024, rows, 0, GL.GL_RGB, GL.GL_FLOAT, buf)
                        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
                        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)
                        GL.glActiveTexture(GL.GL_TEXTURE0)
                    n_ = model.slampN
                    GL.glActiveTexture(GL.GL_TEXTURE1)
                    GL.glBindTexture(GL.GL_TEXTURE_2D, model.slampTex)
                    GL.glActiveTexture(GL.GL_TEXTURE0)
                    GL.glUniform1i(U["uSLampTex"], 1)
                GL.glUniform1i(U["uSLampN"], n_)
                GL.glUniform1f(U["uSLampCd"], STRUCT_LAMP_CD)
                GL.glUniform1f(U["uSLampReach"], STRUCT_LAMP_REACH_M)
                GL.glUniform3f(U["uSLampCol"], *STRUCT_LAMP_RGB)
                GL.glUniform3f(U["uWash"], *PAD_WASH_RGB)
                fp, fa = model.floods
                GL.glUniform3fv(U["uFlPos"], 8, fp)
                GL.glUniform3fv(U["uFlAim"], 8, fa)
                GL.glUniform1f(U["uFlCd"], 0.0 if LIGHTING['pad_reduced'] else FLOOD_STRUCT_CD)
                GL.glUniform1f(U["uFlExp"], FLOOD_STRUCT_EXP)
            else:
                GL.glUniform1f(U["uLampOn"], 0.0)
                GL.glUniform1i(U["uSLampN"], 0)
            GL.glUniform2f(U["uViewPx"], float(view.hdrSize[0]), float(view.hdrSize[1]))
            GL.glUniform1f(U["uThinGain"], THIN['gain'])
            GL.glUniform1i(U["uTex"], 0)
            GL.glEnable(GL.GL_DEPTH_TEST)
            GL.glClear(GL.GL_DEPTH_BUFFER_BIT)
            for p in model.parts:
                vao = view.modelVaos.get((vid, id(p)))
                if vao is None:
                    vao = view.modelVaos[(vid, id(p))] = GL.glGenVertexArrays(1)
                    GL.glBindVertexArray(vao)
                    GL.glBindBuffer(GL.GL_ARRAY_BUFFER, p['vbo'])
                    GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, p['ebo'])
                    for name, size, off in (("aPos", 3, 0), ("aNrm", 3, 3), ("aUv", 2, 6)):
                        loc = GL.glGetAttribLocation(res.modelProg, name)
                        GL.glEnableVertexAttribArray(loc)
                        GL.glVertexAttribPointer(loc, size, GL.GL_FLOAT, GL.GL_FALSE, 32,
                                                 GL.ctypes.c_void_p(4 * off))
                GL.glBindVertexArray(vao)
                GL.glUniform4fv(U["uColor"], 1, np.asarray(p['color'], f32))
                GL.glUniform1i(U["uHasTex"], 1 if p['tex'] is not None else 0)
                if p['tex'] is not None:
                    GL.glActiveTexture(GL.GL_TEXTURE0)
                    GL.glBindTexture(GL.GL_TEXTURE_2D, p['tex'])
                GL.glDrawElements(GL.GL_TRIANGLES, p['count'], GL.GL_UNSIGNED_INT, None)
            if lamps is not None and getattr(model, 'slamps', None) is not None and len(model.slamps) and not LIGHTING['pad_reduced']:
                lon = 1.0 - min(max((mus + 0.1) / 0.12, 0.0), 1.0)
                if lon > 0.0:
                    self._glow(res, view, model, vid, cam.T @ Cv, rel, dist, lon)
            if EXT_LIGHTS['mir'] and str(model.meta.get('name', '')).startswith('Mir'):      # at any range the model is drawn (the owner's approach first sees Mir at 2,500 ft, beyond the 600 m 'near')
                self._nav_lights(res, view, model, vid, cam.T @ Cv, rel, dist, fs)
            GL.glBindVertexArray(view.vao)
            GL.glDisable(GL.GL_DEPTH_TEST)

    def _nav_lights(self, res, view, model, vid, rot, rel, dist, fs):
        """The target's running lights (see EXT_LIGHTS): sharp points, each directional (seen from the side it faces), depth-tested against the model."""
        f32 = np.float32
        pts, nrm, fl, per, duty = nav_lights_def(model)
        if not len(pts):
            return
        t = fs.unix if fs.unix is not None else time.time()
        on = nav_lights_on(t, fl, per, duty)
        eye = -(rot.T @ rel)                                    # the eye in the model's frame
        to_eye = eye[None, :] - pts
        to_eye_raw = to_eye.copy()
        to_eye /= np.maximum(np.linalg.norm(to_eye, axis=1, keepdims=True), 1e-6)
        face = np.clip((np.sum(nrm * to_eye, axis=1) + 0.25) * 1.6, 0.0, 1.0)   # a wide lobe about the outward direction (full within 70 deg, to 99 deg: the owner saw them vanish from a narrower one); none from behind
        if not hasattr(model, 'navVbo'):
            model.navVbo = GL.glGenBuffers(1)
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, model.navVbo)
            GL.glBufferData(GL.GL_ARRAY_BUFFER, pts.nbytes, np.ascontiguousarray(pts, f32), GL.GL_STATIC_DRAW)
        vao = view.modelVaos.get((vid, 'nav'))
        if vao is None:
            vao = view.modelVaos[(vid, 'nav')] = GL.glGenVertexArrays(1)
            GL.glBindVertexArray(vao)
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, model.navVbo)
            loc = GL.glGetAttribLocation(res.glowProg, "aPos")
            GL.glEnableVertexAttribArray(loc)
            GL.glVertexAttribPointer(loc, 3, GL.GL_FLOAT, GL.GL_FALSE, 12, None)
        U = res.glowU
        GL.glUseProgram(res.glowProg)
        GL.glUniformMatrix3fv(U["uRot"], 1, GL.GL_TRUE, rot.astype(f32))
        GL.glUniform3fv(U["uTrans"], 1, rel.astype(f32))
        GL.glUniform2f(U["uTan"], view.tanX, view.tanY)
        GL.glUniform1f(U["uNear"], max(0.05, dist - model.radius))
        GL.glUniform1f(U["uFar"], dist + model.radius)
        GL.glUniform1f(U["uPxPerM"], (view.hdrSize[0] / 2.0) / view.tanX)
        GL.glBindVertexArray(vao)
        GL.glEnable(GL.GL_PROGRAM_POINT_SIZE)
        GL.glDepthMask(GL.GL_FALSE)
        GL.glDepthFunc(GL.GL_LEQUAL)
        GL.glEnablei(GL.GL_BLEND, 0)
        GL.glBlendFunci(0, GL.GL_ONE, GL.GL_ONE)
        GL.glUniform1f(U["uSharp"], 2.0)                         # a small lit disc, a few pixels wide whatever the distance
        GL.glUniform1f(U["uSizeM"], 0.05)
        GL.glUniform3f(U["uCol"], 1.0, 1.0, 1.0)
        # A DISPLAY AID: each lamp is a lit disc of a PHYSICAL size on Mir (EXT_LIGHTS['mir_d'] m across, x1.8 for the flashers), so it shrinks with Mir's own
        # angular size; its surface brightness is that of the 164 m (537 ft) look the owner approved, at any range.  Below NAV_PX_MIN px it stays that wide
        # and dims by the area it has lost (a point source's flux is conserved).
        pxm = (view.hdrSize[0] / 2.0) / view.tanX
        base = NAV_GLOW * (EXT_LIGHTS['mir_cd'] / 100.0) * (150.0 / 164.0) ** 2
        for i in range(len(pts)):
            if on[i] and face[i] > 0.02:
                dli = max(float(np.linalg.norm(to_eye_raw[i])), 0.5)          # this lamp's own range (Mir's lamps are up to ~20 m from its centre, so the centre's range is no guide when the Orbiter is close)
                dm = EXT_LIGHTS['mir_d'] * (NAV_PX_FLASH / NAV_PX_STEADY if fl[i] else 1.0) * min(1.0, dli / NAV_D_FULL_M)   # inside 500 ft the disc shrinks with the range, i.e. keeps one angular size (the owner's finding: slider ~ R / 667 ft)
                phys = pxm * dm / dli
                px = max(phys, NAV_PX_MIN)
                b_ = base * (NAV_GLOW_FLASH / NAV_GLOW if fl[i] else 1.0) * float(face[i]) * (phys / px) ** 2
                GL.glUniform1f(U["uSizeM"], dm / 2.0)
                GL.glUniform1f(U["uMinPx"], NAV_PX_MIN)
                GL.glUniform1f(U["uGlow"], min(80.0, b_))
                GL.glDrawArrays(GL.GL_POINTS, i, 1)
        GL.glUniform1f(U["uSharp"], 0.0)
        GL.glUniform1f(U["uMinPx"], 3.0)
        GL.glDisablei(GL.GL_BLEND, 0)
        GL.glDepthMask(GL.GL_TRUE)
        GL.glDepthFunc(GL.GL_LESS)
        GL.glDisable(GL.GL_PROGRAM_POINT_SIZE)

    def _glow(self, res, view, model, vid, rot, rel, dist, lon):
        """The structure's lamps as glowing points, depth-tested against the model just drawn: the warm ones, then the
        floods' white glare."""
        f32 = np.float32
        if not hasattr(model, 'glowVbo'):
            pts = np.vstack([model.slamps, model.floods[0]]).astype(f32)
            model.glowVbo = GL.glGenBuffers(1)
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, model.glowVbo)
            GL.glBufferData(GL.GL_ARRAY_BUFFER, pts.nbytes, pts, GL.GL_STATIC_DRAW)
        vao = view.modelVaos.get((vid, 'glow'))
        if vao is None:
            vao = view.modelVaos[(vid, 'glow')] = GL.glGenVertexArrays(1)
            GL.glBindVertexArray(vao)
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, model.glowVbo)
            loc = GL.glGetAttribLocation(res.glowProg, "aPos")
            GL.glEnableVertexAttribArray(loc)
            GL.glVertexAttribPointer(loc, 3, GL.GL_FLOAT, GL.GL_FALSE, 12, None)
        U = res.glowU
        GL.glUseProgram(res.glowProg)
        GL.glUniform1f(res.glowU["uMinPx"], 3.0)
        GL.glUniformMatrix3fv(U["uRot"], 1, GL.GL_TRUE, rot.astype(f32))
        GL.glUniform3fv(U["uTrans"], 1, rel.astype(f32))
        GL.glUniform2f(U["uTan"], view.tanX, view.tanY)
        GL.glUniform1f(U["uNear"], max(0.05, dist - model.radius))
        GL.glUniform1f(U["uFar"], dist + model.radius)
        GL.glUniform1f(U["uPxPerM"], (view.hdrSize[0] / 2.0) / view.tanX)
        GL.glBindVertexArray(vao)
        GL.glEnable(GL.GL_PROGRAM_POINT_SIZE)
        GL.glDepthMask(GL.GL_FALSE)
        GL.glDepthFunc(GL.GL_LEQUAL)
        GL.glEnablei(GL.GL_BLEND, 0)
        GL.glBlendFunci(0, GL.GL_ONE, GL.GL_ONE)
        near = min(1.0, (150.0 / max(dist, 1.0)) ** 1.5)
        n_ = len(model.slamps)
        GL.glUniform1f(U["uSizeM"], STRUCT_GLOW_SIZE_M)
        GL.glUniform3f(U["uCol"], *STRUCT_GLOW_RGB)
        GL.glUniform1f(U["uGlow"], STRUCT_GLOW * near * lon)
        GL.glDrawArrays(GL.GL_POINTS, 0, n_)
        GL.glUniform1f(U["uSizeM"], 0.8)
        GL.glUniform3f(U["uCol"], 0.9, 0.95, 1.0)
        GL.glUniform1f(U["uGlow"], 2.5 * near * lon)
        GL.glDrawArrays(GL.GL_POINTS, n_, 8)
        GL.glDisablei(GL.GL_BLEND, 0)
        GL.glDepthMask(GL.GL_TRUE)
        GL.glDepthFunc(GL.GL_LESS)
        GL.glDisable(GL.GL_PROGRAM_POINT_SIZE)

    def _point(self, res, view, fs, dir_j2k, mag):
        """A vehicle as a point (the eye's offset from TRU1's point is
        negligible at such ranges; the star program uses the latter)."""
        if not hasattr(res, 'vehicleVbo'):
            res.vehicleVbo = GL.glGenBuffers(1)
        data = np.array([[*dir_j2k, mag, 1.0, 1.0, 1.0]], np.float32)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, res.vehicleVbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, data.nbytes, data, GL.GL_DYNAMIC_DRAW)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, 0)
        self.points.draw_points(res, view, fs, res.vehicleVbo, 1)


def view_eye(view, fs):
    """The crew's eye for a view, M50 (m): TRU1's centre of mass, plus the eye's
    offset from the dry CG, less the centre of mass's (TRU1 [27-29])."""
    return fs.r + fs.C @ (np.asarray(view.spec['eye'], float) - fs.cg)


def behind_earth(eye, r):
    """Whether the Earth (PASS's ellipsoid) is between eye and r (M50, its polar axis on z).  The ellipsoid itself: scaled by a/b in z it is
    a sphere of radius a.  (It was a sphere of the POLAR radius, 14 km smaller than the Earth's at Edwards' latitude: from 16 km up the
    horizon it found stood 1.5 degrees below the true one, and a distant vehicle -- the ISS -- showed through the ground that far down.)"""
    k = EARTH_A / EARTH_B
    e = np.array([eye[0], eye[1], eye[2] * k])
    d = np.array([r[0] - eye[0], r[1] - eye[1], (r[2] - eye[2]) * k])
    L = float(np.linalg.norm(d))
    u = d / L
    b = float(np.dot(e, u))
    c = float(np.dot(e, e)) - EARTH_A ** 2
    disc = b * b - c
    if disc < 0:
        return False
    t = -b - math.sqrt(disc)
    return 0 < t < L


def uncovered_disk(a, b, sep):
    """The fraction of a disk of angular radius a uncovered by one of radius b,
    their centres sep apart (as the shaders' uncovered())."""
    if sep >= a + b:
        return 1.0
    if sep <= b - a:
        return 0.0
    if sep <= a - b:
        return 1.0 - (b * b) / (a * a)
    x = (sep * sep + a * a - b * b) / (2 * sep)
    y = sep - x
    area = (a * a * math.acos(max(-1.0, min(1.0, x / a))) - x * math.sqrt(max(a * a - x * x, 0.0))
            + b * b * math.acos(max(-1.0, min(1.0, y / b))) - y * math.sqrt(max(b * b - y * y, 0.0)))
    return 1.0 - area / (math.pi * a * a)


# --------------------------------------------------------------------------
# The windows.

def confirm_quit(parent):
    """Quit every view, once asked: a slip of the fingers shouldn't end a
    flight's views (closing one window still closes just that view)."""
    ans = QtWidgets.QMessageBox.question(
        parent, "Quit portview", "Close all of portview's views?",
        QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
        QtWidgets.QMessageBox.StandardButton.No)
    if ans == QtWidgets.QMessageBox.StandardButton.Yes:
        QtWidgets.QApplication.quit()


# THE CONTROLS WINDOW REMEMBERS the frame rate and the two lighting choices from one run to the next, on this
# machine (a slow GPU wants them every time); a command-line switch or its environment variable wins for that run.
CONTROLS_FILE = os.path.join(HERE, "local", "portview-controls.json")


def controls_load():
    try:
        import json
        with open(CONTROLS_FILE) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def controls_save(**kw):
    d = controls_load()
    d.update(kw)
    try:
        import json
        os.makedirs(os.path.dirname(CONTROLS_FILE), exist_ok=True)
        with open(CONTROLS_FILE, "w") as f:
            json.dump(d, f, indent=1)
    except OSError as e:
        print("portview: controls not remembered: %s" % e, file=sys.stderr, flush=True)


class ControlWindow(QtWidgets.QWidget):
    """PORTVIEW'S CONTROLS: a window of its own, outside the crew views (which show only what the Orbiter's windows and monitors showed; a key pressed in
    one would be an unexplained change in a recording).  Put it anywhere not recorded.  Exterior lights (see EXT_LIGHTS) and the aft monitor's camera
    (zoom, the reticle, the data line, automatic light compensation).  Closing it only minimizes it."""
    LROWS = (('overhead', "Overhead docking light",
              "Forward payload-bay bulkhead, along -Z (JSC-10589 3.3.8; TM-104783). Panel A1."),
             ('ods', "ODS centerline and truss docking lights",
              "TM-104783 (STS-71 configuration); positions read off a sketch, approximate."),
             ('stream', "Streamlight (portable xenon, 1,000,000 cd)",
              "At an overhead window, held on the target. Carried on STS-76; NOT established for STS-81. Beam and window loss assumed."),
             ('stream_const', "   Streamlight at constant brightness on the target",
              "DISPLAY AID, not the real lamp: lights the target as 100,000,000 cd would at 500 ft, at any range, so Mir's detail can be inspected."),
             ('mir', "Target running lights (18)",
              "Mir: 18 lights, flashing and steady (NASA History of Space Shuttle Rendezvous). Places, colour, flash and intensity are a display aid."))

    def __init__(self, app, has_cctv):
        super().__init__()
        self.app = app
        self.setWindowTitle("Portview Controls")
        lay = QtWidgets.QVBoxLayout(self)
        box = QtWidgets.QGroupBox("Exterior lights")
        bl = QtWidgets.QVBoxLayout(box)
        for key, text, tip in self.LROWS:
            cb = QtWidgets.QCheckBox(text)
            cb.setToolTip(tip)
            cb.setChecked(bool(EXT_LIGHTS[key]))
            cb.toggled.connect(lambda on, k=key: self._light(k, on))
            bl.addWidget(cb)
            note = QtWidgets.QLabel("   " + tip)
            note.setWordWrap(True)
            f = note.font()
            f.setPointSizeF(max(7.0, f.pointSizeF() * 0.8))
            note.setFont(f)
            note.setMinimumHeight(2 * note.fontMetrics().height() + 6)          # two lines: a wrapped label is otherwise clipped
            bl.addWidget(note)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Running lights, candela:"))
        self.slider = QtWidgets.QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 200)                        # 10 to 1,000 cd, logarithmic
        self.slider.setValue(int(round(100.0 * math.log10(EXT_LIGHTS['mir_cd'] / 10.0))))
        self.value = QtWidgets.QLabel("%d" % EXT_LIGHTS['mir_cd'])
        self.slider.valueChanged.connect(self._cd)
        row.addWidget(self.slider)
        row.addWidget(self.value)
        bl.addLayout(row)
        row2 = QtWidgets.QHBoxLayout()
        row2.addWidget(QtWidgets.QLabel("Running lights, disc size on Mir (m):"))
        self.dslider = QtWidgets.QSlider(Qt.Orientation.Horizontal)
        self.dslider.setRange(0, 200)                       # 0.1 to 10 m, logarithmic
        self.dslider.setValue(int(round(100.0 * math.log10(EXT_LIGHTS['mir_d'] / 0.1))))
        self.dvalue = QtWidgets.QLabel("%.2f" % EXT_LIGHTS['mir_d'])
        self.dslider.valueChanged.connect(self._dm)
        row2.addWidget(self.dslider)
        row2.addWidget(self.dvalue)
        bl.addLayout(row2)
        lay.addWidget(box)
        pbox = QtWidgets.QGroupBox("Persistent GPU Performance Settings")
        pl = QtWidgets.QVBoxLayout(pbox)
        fr = QtWidgets.QHBoxLayout()
        fr.addWidget(QtWidgets.QLabel("Frames a second, each view:"))
        self.fps = QtWidgets.QSpinBox()
        self.fps.setRange(1, 60)
        self.fps.setValue(int(round(app.FRAME_HZ)))
        self.fps.setToolTip("60 for a fast graphics card.  One that cannot keep up works flat out at any higher "
                            "setting: a Raspberry Pi 5 draws four views at 5 or fewer.")
        self.fps.valueChanged.connect(self._fps)
        fr.addWidget(self.fps)
        fr.addStretch(1)
        pl.addLayout(fr)
        self.padRed = QtWidgets.QCheckBox("Reduced pad lighting (searchlights only)")
        self.padRed.setToolTip("Night launch: the structure's warm lamps and white floods are not drawn.")
        self.padRed.setChecked(LIGHTING['pad_reduced'])
        self.padRed.toggled.connect(lambda on: self._lighting('pad', on))
        self.rwyRed = QtWidgets.QCheckBox("Reduced runway lighting (dark until descent, half the edge lamps)")
        self.rwyRed.setToolTip("The SLF stays dark until the vehicle first descends, and the runway has every "
                               "other edge lamp.")
        self.rwyRed.setChecked(LIGHTING['runway_reduced'])
        self.rwyRed.toggled.connect(lambda on: self._lighting('runway', on))
        pl.addWidget(self.padRed)
        pl.addWidget(self.rwyRed)
        lay.addWidget(pbox)
        cbox = QtWidgets.QGroupBox("CCTV (the aft monitor, MON 1)")
        cl = QtWidgets.QVBoxLayout(cbox)
        zr = QtWidgets.QHBoxLayout()
        zr.addWidget(QtWidgets.QLabel("Zoom:"))
        self.zoomBtns = {}
        grp = QtWidgets.QButtonGroup(self)
        for z, text in ((74.4, "74.4  (no zoom)"), (40.0, "40.0  (corridor)"), (10.1, "10.1  (full zoom)")):
            rb = QtWidgets.QRadioButton(text)
            rb.setChecked(abs(CCTV['zoom'] - z) < 0.05)
            rb.toggled.connect(lambda on, zz=z: on and self.app.set_cctv_zoom(zz))
            grp.addButton(rb)
            zr.addWidget(rb)
            self.zoomBtns[z] = rb
        cl.addLayout(zr)
        self.reticle = QtWidgets.QCheckBox("Reticle (crosshair and the taped-on transparency)")
        self.reticle.setChecked(bool(CCTV['reticle']))
        self.reticle.toggled.connect(lambda on: self._cctv('reticle', on))
        self.data = QtWidgets.QCheckBox("Camera data line (zoom, focus, iris, pan/tilt, temperature)")
        self.data.setChecked(bool(CCTV['data']))
        self.data.toggled.connect(lambda on: self._cctv('data', on))
        self.alc = QtWidgets.QCheckBox("Automatic light compensation (iris AUTO / MAN)")
        self.alc.setChecked(bool(CCTV_ALC if CCTV['alc'] is None else CCTV['alc']))
        self.alc.toggled.connect(lambda on: self._cctv('alc', on))
        for w in (self.reticle, self.data, self.alc):
            cl.addWidget(w)
        cbox.setEnabled(bool(has_cctv))
        lay.addWidget(cbox)
        foot = QtWidgets.QLabel("Not a crew view: keep this window out of the recording.")
        f = foot.font()
        f.setItalic(True)
        foot.setFont(f)
        lay.addWidget(foot)
        self.setFixedWidth(470)

    def _light(self, key, on):
        EXT_LIGHTS[key] = bool(on)
        print("portview: exterior light %s %s" % (key, "on" if on else "off"), flush=True)

    def _fps(self, v):
        self.app.FRAME_HZ = float(v)
        controls_save(fps=int(v))
        print("portview: %d frames a second" % v, flush=True)

    def _lighting(self, which, on):
        LIGHTING[which + '_reduced'] = bool(on)
        controls_save(**{which + '_lighting': 'reduced' if on else 'full'})
        print("portview: %s lighting %s" % (which, "reduced" if on else "full"), flush=True)

    def _cd(self, v):
        EXT_LIGHTS['mir_cd'] = 10.0 * 10.0 ** (v / 100.0)
        self.value.setText("%d" % round(EXT_LIGHTS['mir_cd']))

    def _dm(self, v):
        EXT_LIGHTS['mir_d'] = 0.1 * 10.0 ** (v / 100.0)
        self.dvalue.setText("%.2f" % EXT_LIGHTS['mir_d'])
        print("portview: running-light disc %.2f m" % EXT_LIGHTS['mir_d'], flush=True)

    def _cctv(self, key, on):
        CCTV[key] = bool(on)
        print("portview: CCTV %s %s" % (key, "on" if on else "off"), flush=True)

    def closeEvent(self, ev):
        ev.ignore()
        self.showMinimized()


class ViewWidget(QOpenGLWidget):
    def __init__(self, app, name, spec, scale, crop, layers):
        super().__init__()
        self.app = app
        self.name = name
        self.spec = spec
        self.basis = view_basis(spec)
        self.layers = layers
        self.crop = crop
        # Focal length, logical pixels, at --size 768: --crop keeps it.
        self.focal768 = (spec['w'] / 2.0) / math.tan(spec['hfov'] * D2R / 2.0)
        self.tanX = self.tanY = 1.0
        self.vao = None
        self.pointVaos = {}
        self.modelVaos = {}
        self.frames = 0
        self.hdrFbo = self.hdrTex = None
        self.earthFbo = self.earthTex = self.earthTransTex = None
        self.depthRb = None
        self.earthMs = None                 # (fbo, [renderbuffers]) when multisampled
        self.hdrSize = None
        self.setWindowTitle(spec['title'])
        self.resize(max(64, round(spec['w'] * scale)) + 2 * FRAME_PX,
                    max(36, round(spec['h'] * scale)) + 2 * FRAME_PX)

    def initializeGL(self):
        Resources.get().build()
        self.vao = GL.glGenVertexArrays(1)

    def view_size(self):
        """The viewing area, logical px: the window less its frame."""
        return (max(1, self.width() - 2 * FRAME_PX), max(1, self.height() - 2 * FRAME_PX))

    def _probe_stars(self, res, w, h):
        """PORTVIEW_PROBE=1: once a second, the brightest point of light in this view (a star, planet, ...) and what the Earth pass says is
        in front of it: the transmittance there (0 = ground), the Earth's own light, and how far, in rows, the column's first ground
        pixel is above (+) or below (-) the point.  A point with a transmittance of 0 cannot show; one inside the ground with a
        non-zero one is the defect.  The site and its height are the ground sphere's."""
        now = time.time()
        if now - getattr(self, "_probeAt", 0.0) < 1.0:
            return
        self._probeAt = now
        def grab(tex):
            GL.glBindTexture(GL.GL_TEXTURE_2D, tex)
            a = GL.glGetTexImage(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA, GL.GL_FLOAT)
            GL.glBindTexture(GL.GL_TEXTURE_2D, 0)
            return np.asarray(a, dtype=np.float32).reshape(h, w, 4)
        hdr, earth, trans = grab(self.hdrTex), grab(self.earthTex), grab(self.earthTransTex)
        lum = hdr[:, :, :3].sum(axis=2)
        # a point of light: bright and far brighter than its neighbours' mean
        k = np.ones(5, np.float32) / 5.0
        ring = np.apply_along_axis(lambda c: np.convolve(c, k, 'same'), 0, lum)
        ring = np.apply_along_axis(lambda c: np.convolve(c, k, 'same'), 1, ring)
        score = lum - ring
        y, x = np.unravel_index(int(np.argmax(score)), score.shape)    # GL rows count up from the bottom
        col = trans[:, x, 0]
        ground = np.where(col <= 1e-6)[0]
        top = int(ground.max()) if len(ground) else -1                 # the topmost ground row of this column
        site = res.site
        print("portview probe %s: point at x=%d y=%d (rows up from the bottom of %dx%d): hdr %.3g, trans %.4f %.4f %.4f, earth light %.3g; "
              "this column's topmost ground row %d (point is %+d rows %s it); site %s height %.0f m" % (
                  self.spec.get("name", "view"), x, y, w, h, lum[y, x], trans[y, x, 0], trans[y, x, 1], trans[y, x, 2], earth[y, x, :3].sum(), top,
                  abs(y - top), "ABOVE" if y > top else "BELOW (inside the ground)", getattr(site, "name", getattr(site, "key", None)) if site else None,
                  site.height if site else 0.0), flush=True)

    def _fov(self):
        w, h = self.view_size()
        if self.crop:
            f = self.focal768
        else:
            f = (w / 2.0) / math.tan(self.spec['hfov'] * D2R / 2.0)
        self.tanX, self.tanY = (w / 2.0) / f, (h / 2.0) / f

    def _hdr_target(self, w, h):
        """The view's linear floating-point buffers, remade on a resize: the
        sky, and the Earth's colour and transmittance in front of it."""
        if self.hdrSize == (w, h):
            return
        if self.hdrFbo is not None:
            GL.glDeleteFramebuffers(2, [self.hdrFbo, self.earthFbo])
            GL.glDeleteTextures([self.hdrTex, self.earthTex, self.earthTransTex])
            GL.glDeleteRenderbuffers(1, [self.depthRb])
        if self.earthMs is not None:
            GL.glDeleteFramebuffers(1, [self.earthMs[0]])
            GL.glDeleteRenderbuffers(3, self.earthMs[1])
            self.earthMs = None

        def tex():
            t = GL.glGenTextures(1)
            GL.glBindTexture(GL.GL_TEXTURE_2D, t)
            GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA16F, w, h, 0,
                            GL.GL_RGBA, GL.GL_HALF_FLOAT, None)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)
            return t
        self.hdrTex, self.earthTex, self.earthTransTex = tex(), tex(), tex()
        self.hdrFbo, self.earthFbo = GL.glGenFramebuffers(2)
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self.hdrFbo)
        GL.glFramebufferTexture2D(GL.GL_FRAMEBUFFER, GL.GL_COLOR_ATTACHMENT0,
                                  GL.GL_TEXTURE_2D, self.hdrTex, 0)
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self.earthFbo)
        for i, t in enumerate((self.earthTex, self.earthTransTex)):
            GL.glFramebufferTexture2D(GL.GL_FRAMEBUFFER, GL.GL_COLOR_ATTACHMENT0 + i,
                                      GL.GL_TEXTURE_2D, t, 0)
        GL.glDrawBuffers(2, [GL.GL_COLOR_ATTACHMENT0, GL.GL_COLOR_ATTACHMENT1])
        self.depthRb = GL.glGenRenderbuffers(1)              # for vehicles' own surfaces
        GL.glBindRenderbuffer(GL.GL_RENDERBUFFER, self.depthRb)
        GL.glRenderbufferStorage(GL.GL_RENDERBUFFER, GL.GL_DEPTH_COMPONENT24, w, h)
        GL.glFramebufferRenderbuffer(GL.GL_FRAMEBUFFER, GL.GL_DEPTH_ATTACHMENT,
                                     GL.GL_RENDERBUFFER, self.depthRb)
        # ANTI-ALIASED VEHICLES.  The ISS's 1.9 million triangles are mostly
        # handrails and struts finer than a pixel: drawn once a pixel, each
        # pixel caught one or missed it, and as the station moved its detail
        # swarmed.  So the Earth-and-vehicles pass is multisampled and
        # averaged down into the textures above: an edge pixel is then the
        # vehicle by its coverage, over whatever is behind (the
        # transmittance averages too).  The Earth's ray-cast still runs once
        # a pixel.  Fewer samples if the driver can't; two in 'reduced'.
        # 'reduced' keeps two samples a pixel (about 80 MB for four 700-pixel
        # views): with none, the station's thin struts crawl as it moves --
        # and the fallback below drops to none where the card cannot.
        n = MSAA['samples'] if (TEXTURES['mode'] != 'reduced' or TEXTURES.get('fine')) else min(2, MSAA['samples'])   # the fine-terrain mode has the room: Mir's struts crawl at 2
        try:
            n = min(n, int(GL.glGetIntegerv(GL.GL_MAX_SAMPLES)))
        except (GL.GLError, TypeError, ValueError):
            pass
        while n > 1:
            fbo = GL.glGenFramebuffers(1)
            rbs = list(GL.glGenRenderbuffers(3))
            GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, fbo)
            try:
                for i, (rb, fmt) in enumerate(zip(rbs, (GL.GL_RGBA16F, GL.GL_RGBA16F,
                                                        GL.GL_DEPTH_COMPONENT24))):
                    GL.glBindRenderbuffer(GL.GL_RENDERBUFFER, rb)
                    GL.glRenderbufferStorageMultisample(GL.GL_RENDERBUFFER, n, fmt, w, h)
                    GL.glFramebufferRenderbuffer(GL.GL_FRAMEBUFFER, GL.GL_DEPTH_ATTACHMENT if i == 2
                                                 else GL.GL_COLOR_ATTACHMENT0 + i, GL.GL_RENDERBUFFER, rb)
                GL.glDrawBuffers(2, [GL.GL_COLOR_ATTACHMENT0, GL.GL_COLOR_ATTACHMENT1])
                ok = GL.glCheckFramebufferStatus(GL.GL_FRAMEBUFFER) == GL.GL_FRAMEBUFFER_COMPLETE
            except GL.GLError:              # more samples than this format allows
                ok = False
            if ok:
                self.earthMs = (fbo, rbs)
                if not MSAA.get('said'):
                    MSAA['said'] = True
                    print("portview: Earth and vehicles drawn at %d samples a pixel (textures %s)"
                          % (n, TEXTURES['mode']))
                break
            GL.glDeleteFramebuffers(1, [fbo])
            GL.glDeleteRenderbuffers(3, rbs)
            n //= 2
        if self.earthMs is None and not MSAA.get('said'):
            MSAA['said'] = True
            print("portview: Earth and vehicles drawn WITHOUT multisampling (textures %s): "
                  "thin structure will crawl" % TEXTURES['mode'], file=sys.stderr)
        self.hdrSize = (w, h)

    def paintGL(self):
        self.frames += 1
        if os.environ.get("NSTS_PORTVIEW_FPS"):            # frames a second of each view, every 5 s
            now = time.time()
            t0, n0 = getattr(self, "_fpsT", (now, self.frames))
            if now - t0 >= 5.0:
                print("portview: %s: %.1f frames/s" % (getattr(self, "name", "view"), (self.frames - n0) / (now - t0)))
                t0, n0 = now, self.frames
            self._fpsT = (t0, n0)
        dpr = self.devicePixelRatioF()
        vw, vh = self.view_size()
        w, h = round(vw * dpr), round(vh * dpr)
        frame = round(FRAME_PX * dpr)
        fs = self.app.frame
        res = Resources.get()
        self._hdr_target(w, h)
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self.hdrFbo)
        GL.glViewport(0, 0, w, h)
        GL.glClearColor(0.0, 0.0, 0.0, 1.0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        GL.glBindVertexArray(self.vao)
        sky = [l for l in self.layers if getattr(l, 'target', 'sky') == 'sky']
        earth = [l for l in self.layers if getattr(l, 'target', 'sky') == 'earth']
        if fs.ok:
            self._fov()
            for layer in sky:
                layer.draw(res, self, fs)
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self.earthMs[0] if self.earthMs else self.earthFbo)
        if self.earthMs:
            GL.glEnable(GL.GL_MULTISAMPLE)  # on by default, but Qt's context may not leave it so
        GL.glClearBufferfv(GL.GL_COLOR, 0, (0.0, 0.0, 0.0, 1.0))     # alpha 1: no vehicle
        GL.glClearBufferfv(GL.GL_COLOR, 1, (1.0, 1.0, 1.0, 1.0))
        GL.glClearBufferfv(GL.GL_DEPTH, 0, (1.0,))
        if fs.ok:
            for layer in earth:
                layer.draw(res, self, fs)
        if self.earthMs:                    # average the samples into the textures
            GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, self.earthMs[0])
            GL.glBindFramebuffer(GL.GL_DRAW_FRAMEBUFFER, self.earthFbo)
            for i in (0, 1):
                GL.glReadBuffer(GL.GL_COLOR_ATTACHMENT0 + i)
                GL.glDrawBuffers(1, [GL.GL_COLOR_ATTACHMENT0 + i])
                GL.glBlitFramebuffer(0, 0, w, h, 0, 0, w, h, GL.GL_COLOR_BUFFER_BIT, GL.GL_NEAREST)
            GL.glDrawBuffers(2, [GL.GL_COLOR_ATTACHMENT0, GL.GL_COLOR_ATTACHMENT1])
        if ADAPT_MODE == "lum":
            self._eye_measure(res, w, h)
        if self.spec.get('cctv'):
            self._cctv_alc(w, h)
        if PROBE_STARS:
            self._probe_stars(res, w, h)
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self.defaultFramebufferObject())
        GL.glViewport(0, 0, round(self.width() * dpr), round(self.height() * dpr))
        GL.glClearColor(*FRAME_SRGB, 1.0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        GL.glViewport(frame, frame, w, h)
        GL.glUseProgram(res.presentProg)
        GL.glUniform2i(res.presentU["uOffset"], frame, frame)
        GL.glUniform1i(res.presentU["uCctv"], 1 if self.spec.get('cctv') else 0)
        GL.glUniform1f(res.presentU["uCctvGain"], getattr(self, "cctvGain", 1.0) if self.spec.get('cctv') else 1.0)
        GL.glUniform2i(res.presentU["uSize"], w, h)
        for i, (name, t) in enumerate((("uHdr", self.hdrTex), ("uEarth", self.earthTex),
                                       ("uEarthTrans", self.earthTransTex))):
            GL.glActiveTexture(GL.GL_TEXTURE0 + i)
            GL.glBindTexture(GL.GL_TEXTURE_2D, t)
            GL.glUniform1i(res.presentU[name], i)
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, 3)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindVertexArray(0)
        GL.glUseProgram(0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, 0)       # leave Qt's painter a clean state
        if self.spec.get('cctv'):
            self._cctv_overlay()
        # The status line is the operator's, shown only when asked for (H):
        # nothing like it was ever on a window or a CCTV monitor, so a view
        # with no truth is simply dark (the CCTV keeps its monitor-generated
        # crosshair and data) and the state goes to stderr when it changes.
        line = self.app.status_line(fs)
        warn = not fs.ok or fs.stale or fs.unix is None
        if line and self.app.hud:
            p = QtGui.QPainter(self)
            p.setPen(QtGui.QColor(255, 80, 80) if warn else QtGui.QColor(200, 200, 200))
            # Fixed-width, so the digits changing every frame don't shift the line.
            f = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)
            f.setPointSizeF(max(9.0, self.height() / 60.0))
            p.setFont(f)
            p.drawText(QtCore.QRectF(FRAME_PX + 8, FRAME_PX + 4, self.width() - 2 * FRAME_PX - 16,
                                     self.height() / 10),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, line)
            p.end()

    def _eye_measure(self, res, w, h):
        """For EyeAdapt: every 6th frame, the middle half of the picture (the sky buffer and the Earth buffer, as the CCTV's light compensation
        reads them) is blitted down to 32 x 32 and read back, and its mean luminance reported."""
        if getattr(res, "eye", None) is None:
            res.eye = EyeAdapt()
        self._eyeN = getattr(self, "_eyeN", 0) + 1
        if self._eyeN % 6 != 3 or not self.app.frame.ok:
            return
        if getattr(self, "_eyeFbo", None) is None:
            t = GL.glGenTextures(1)
            GL.glBindTexture(GL.GL_TEXTURE_2D, t)
            GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA16F, 32, 32, 0, GL.GL_RGBA, GL.GL_HALF_FLOAT, None)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)
            self._eyeFbo = GL.glGenFramebuffers(1)
            GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self._eyeFbo)
            GL.glFramebufferTexture2D(GL.GL_FRAMEBUFFER, GL.GL_COLOR_ATTACHMENT0, GL.GL_TEXTURE_2D, t, 0)
            GL.glBindTexture(GL.GL_TEXTURE_2D, 0)
        x0, y0, ww, hh = w // 4, h // 4, w // 2, h // 2
        tot = None
        for src in (self.hdrFbo, self.earthFbo):
            GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, src)
            GL.glReadBuffer(GL.GL_COLOR_ATTACHMENT0)
            GL.glBindFramebuffer(GL.GL_DRAW_FRAMEBUFFER, self._eyeFbo)
            GL.glBlitFramebuffer(x0, y0, x0 + ww, y0 + hh, 0, 0, 32, 32, GL.GL_COLOR_BUFFER_BIT, GL.GL_LINEAR)
            GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, self._eyeFbo)
            GL.glReadBuffer(GL.GL_COLOR_ATTACHMENT0)
            a = np.asarray(GL.glReadPixels(0, 0, 32, 32, GL.GL_RGB, GL.GL_FLOAT), np.float32).reshape(-1, 3)
            l = a @ np.array([0.2126, 0.7152, 0.0722], np.float32)
            tot = l if tot is None else tot + l
        tot = np.nan_to_num(tot, nan=0.0, posinf=1.0, neginf=0.0)
        res.eye.report(id(self), float(np.mean(np.minimum(tot, 1.0))))

    def _cctv_alc(self, w, h):
        """THE CAMERA'S AUTOMATIC LIGHT COMPENSATION (ALC; the 1993 centerline-camera test, NASA TM-104783: "the camera compensated effectively for
        low illumination"): every few frames the picture's mean luminance over its middle is read back, and the gain that would bring it to
        CCTV_ALC_TARGET is eased toward (in log, so a quick change is not a pump), never below 1 (a bright scene is left as it was) and at most
        CCTV_ALC_MAX.  CCTV_ALC=0 turns it off."""
        if not (CCTV_ALC if CCTV['alc'] is None else CCTV['alc']):
            self.cctvGain = 1.0
            return
        self._alcN = getattr(self, "_alcN", 0) + 1
        if self._alcN % 6 != 1:
            return
        x0, y0, ww, hh = w // 4, h // 4, w // 2, h // 2
        lum = None
        for fbo in (self.hdrFbo, self.earthFbo):
            GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, fbo)
            GL.glReadBuffer(GL.GL_COLOR_ATTACHMENT0)
            a = np.asarray(GL.glReadPixels(x0, y0, ww, hh, GL.GL_RGB, GL.GL_FLOAT), np.float32).reshape(-1, 3)
            l = a @ np.array([0.2126, 0.7152, 0.0722], np.float32)
            if lum is None:
                l0 = l
            else:
                l1 = l
            lum = l if lum is None else lum + l
        if not np.all(np.isfinite(lum)):
            if not getattr(self, "_alcBad", False):
                self._alcBad = True
                print("portview: CCTV light compensation: non-finite pixels in the picture (ignored)", flush=True)
            lum = np.nan_to_num(lum, nan=0.0, posinf=1.0, neginf=0.0)     # one NaN pixel made the gain NaN for good: the picture went black (owner, 2026-11-28)
        m = float(np.mean(np.minimum(lum, 1.0)))             # a star or a glint is not the scene
        want = min(max(CCTV_ALC_TARGET / max(m, 1e-5), 1.0), CCTV_ALC_MAX)
        if os.environ.get("CCTV_ALC_LOG"):
            print("ALC: mean %.5f (hdr %.5f earth %.5f) want %.2f gain %.2f" % (m, float(np.mean(np.minimum(l0, 1.0))), float(np.mean(np.minimum(l1, 1.0))), want, getattr(self, "cctvGain", 1.0)))
        if not hasattr(self, "cctvGain") or not math.isfinite(self.cctvGain) or self.cctvGain <= 0.0:
            self.cctvGain = want                      # the first reading is taken whole, not eased up from 1 (or down from a startup surge)
        else:
            self.cctvGain = math.exp(math.log(self.cctvGain) + 0.3 * (math.log(want) - math.log(self.cctvGain)))

    def _cctv_overlay(self):
        """The monitor's green crosshair and data, and the CC 9-17
        transparency over them (see CCTV)."""
        vw, vh = self.view_size()
        x0, y0 = float(FRAME_PX), float(FRAME_PX)
        cx, cy = x0 + vw / 2.0, y0 + vh / 2.0
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.setClipRect(QtCore.QRectF(x0, y0, vw, vh))
        # The transparency first, the monitor's own graphics are on the
        # screen's face below it, but both show; the ink is black.
        if CCTV['reticle'] and CCTV['overlay'] != 'none':
            ux, uy = vw / 10.0, vh / 8.0
            ink = QtGui.QColor(0, 0, 0, 225)
            pen = QtGui.QPen(ink)
            pen.setWidthF(max(1.0, vw / 640.0))
            p.setPen(pen)
            for k in range(1, 10):
                p.drawLine(QtCore.QPointF(x0 + k * ux, y0), QtCore.QPointF(x0 + k * ux, y0 + vh))
            for k in range(1, 8):
                p.drawLine(QtCore.QPointF(x0, y0 + k * uy), QtCore.QPointF(x0 + vw, y0 + k * uy))
            pen.setWidthF(max(1.5, vw / 400.0))
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for r in (1.25, 2.0):               # the 5 and 8 deg corridors at 40 deg
                p.drawEllipse(QtCore.QPointF(cx, cy), r * ux, r * ux)
            q = 0.12 * ux                         # the centre square
            p.drawRect(QtCore.QRectF(cx - q, cy - q, 2 * q, 2 * q))
            f = QtGui.QFont("Helvetica")
            f.setPixelSize(max(8, round(vh / 30.0)))
            f.setBold(True)
            p.setFont(f)
            t = 0.12 * uy
            for k in range(1, 6):                 # axis ticks and their numbers
                for sx in (-1, 1):
                    x = cx + sx * k * ux
                    p.drawLine(QtCore.QPointF(x, cy - 2 * t), QtCore.QPointF(x, cy + 2 * t))
                    if k < 5:
                        p.drawText(QtCore.QPointF(x + 3, cy - 3 * t), str(k))
                    else:
                        p.drawText(QtCore.QPointF(x - f.pixelSize(), cy - 3 * t), str(k))
            for k in range(1, 4):
                for sy in (-1, 1):
                    y = cy + sy * k * uy
                    p.drawLine(QtCore.QPointF(cx - 2 * t, y), QtCore.QPointF(cx + 2 * t, y))
                    p.drawText(QtCore.QPointF(cx + 3 * t, y - 2), str(k))
        # The monitor's electronic crosshair, green, edge to edge, with ticks
        # at the edges; its data in green above and below.
        g = QtGui.QColor(60, 255, 90, 235)
        pen = QtGui.QPen(g)
        pen.setWidthF(max(1.0, vw / 500.0))
        p.setPen(pen)
        if CCTV['reticle']:
            p.drawLine(QtCore.QPointF(x0, cy), QtCore.QPointF(x0 + vw, cy))
            p.drawLine(QtCore.QPointF(cx, y0), QtCore.QPointF(cx, y0 + vh))
            e = vh / 40.0
            for a, b, c_, d in ((x0, cy - e, x0, cy + e), (x0 + vw - 1, cy - e, x0 + vw - 1, cy + e),
                                (cx - e, y0, cx + e, y0), (cx - e, y0 + vh - 1, cx + e, y0 + vh - 1)):
                p.drawLine(QtCore.QPointF(a, b), QtCore.QPointF(c_, d))
        if not CCTV['data']:
            p.end()
            return
        f = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)
        f.setPixelSize(max(8, round(vh / 28.0)))
        p.setFont(f)
        z = CCTV['zoom']
        p.drawText(QtCore.QRectF(x0 + 8, y0 + 4, vw - 16, vh / 12.0),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                   "Z %5.1f   F  INF   I %s" % (z, "AUTO" if (CCTV_ALC if CCTV['alc'] is None else CCTV['alc']) else "MAN"))
        p.drawText(QtCore.QRectF(x0 + 8, y0 + vh - vh / 12.0 - 4, vw - 16, vh / 12.0),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
                   "C/L   P +00  T +00   +22C")
        p.end()

    def keyPressEvent(self, ev):
        k = ev.key()
        x = self.app.exposure
        if k == Qt.Key.Key_Q and ev.modifiers() & Qt.KeyboardModifier.ControlModifier:
            confirm_quit(self)                # Ctrl+Q; Qt maps the Mac's Cmd to Control
        elif k == Qt.Key.Key_H and self.app.hud_key:
            # the operator's status line: off the keyboard unless portview was started with --hud-key, so a stray
            # 'h' in a crew view can never put simulator text (GMT, altitude, exposure) on it
            self.app.hud = not self.app.hud
        elif k in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            x.ev += 1.0 / 3.0
        elif k == Qt.Key.Key_Minus:
            x.ev -= 1.0 / 3.0
        elif k == Qt.Key.Key_BracketRight:
            x.milkyway *= 2.0 ** (1.0 / 3.0)
        elif k == Qt.Key.Key_BracketLeft:
            x.milkyway /= 2.0 ** (1.0 / 3.0)
        else:
            super().keyPressEvent(ev)


class Portview(object):
    def __init__(self, args, feed, views, exposure, ephemeris):
        self.args = args
        self.FRAME_HZ = min(60.0, max(1.0, float(getattr(args, "fps", 60.0) or 60.0)))
        self.feed = feed
        self.ephemeris = ephemeris
        self.views = views
        self.exposure = exposure
        self.frame = FrameState()
        self.hud = False
        self.hud_key = False             # set from --hud-key in main()
        self.ticks = 0
        self.ground = []
        # Frames at FRAME_HZ: a fine tick that draws whenever a frame is due,
        # not a 16 ms timer, which Windows' timer granularity held to ~55/s.
        self.frameDue = time.monotonic()
        self.timer = QtCore.QTimer()
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._maybe_tick)
        self.timer.start(4)
        # THE FLIGHT STATION: minimize the views it cannot see (and the
        # windows are not drawn while they are)
        self.station = os.environ.get("NSTS_STATION", "all")
        try:
            self._stationSock = mcast_socket(args.port_base + STATION_OFFSET)
            self._stationNotifier = QtCore.QSocketNotifier(
                self._stationSock.fileno(), QtCore.QSocketNotifier.Type.Read)
            self._stationNotifier.activated.connect(self._station_readable)
        except (OSError, AttributeError, TypeError) as e:
            print("portview: no station control (%s)" % e, file=sys.stderr, flush=True)

    def set_cctv_zoom(self, z):
        """The camera's zoom, one of the Handbook's three settings (GPO p114 Table 3.9-2): 74.4 (no zoom), 40.0 (the corridor), 10.1 (full).  The overlay
        follows (none / corridor / alignment) unless --cctv-overlay named one."""
        CCTV['zoom'] = z
        VIEWS['cctv']['hfov'] = z
        for v in self.views:
            if v.spec.get('cctv'):
                v.spec['hfov'] = z
                v.focal768 = (v.spec['w'] / 2.0) / math.tan(z * D2R / 2.0)
        if CCTV.get('overlay_auto', False):
            CCTV['overlay'] = 'none' if z > 70.0 else 'alignment' if z < 20.0 else 'corridor'
        print("portview: CCTV zoom %.1f" % z, flush=True)

    def _station_readable(self, *_):
        while True:
            try:
                d = self._stationSock.recv(4096)
            except (BlockingIOError, OSError):
                return
            w = d.decode("utf-8", "replace").split()
            if len(w) == 2 and w[0] == "station" and w[1] in STATION_SEES:
                self.set_station(w[1])

    def set_station(self, st):
        self.station = st
        see = STATION_SEES[st]
        shown, hid = [], []
        for v in self.views:
            want = see is None or v.name in see
            # unconditionally: Qt's isMinimized() is not the window manager's word
            # for it (a window minimized before a manager was up, or by hand)
            # WHERE IT WAS: the window manager may put a restored window
            # anywhere, and showNormal on a window already shown can move it,
            # so each view's position is kept when it is minimized (or, for one
            # still shown, taken now) and put back (the MEDS displays' way)
            if want:
                pos = getattr(v, "_stationPos", None)
                restored = pos is not None
                if pos is None and not v.isMinimized():
                    pos = v.pos()
                v._stationPos = None
                v.showNormal()
                if restored:
                    v.raise_()
                if pos is not None:
                    v.move(pos)
                    QtCore.QTimer.singleShot(150, lambda v=v, p=pos: v.move(p))
            else:
                if not v.isMinimized():
                    v._stationPos = v.pos()
                v.showMinimized()
            (shown if want else hid).append(v.name)
        print("portview: station %s: showing %s, minimized %s" % (
            st, ",".join(shown) or "none", ",".join(hid) or "none"), file=sys.stderr, flush=True)

    def status_line(self, fs):
        if not fs.ok:
            return "NO TRUTH DATA (yaGPC2 with YAGPC_VEHDYN=1, %s)" % self.feed.describe()
        g = fs.gmt
        s = "GMT %03d/%02d:%02d:%06.3f" % (int(g // 86400) % 1000, int(g // 3600) % 24,
                                           int(g // 60) % 60, g % 60)
        if fs.unix is not None:
            s += "  " + time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(fs.unix))
        else:
            s += "  NO DATE (Sun, Moon, planets hidden)"
        s += "  alt %7.1f km" % (height_above_ellipsoid(
            fs.r if fs.m50_to_ef is None else fs.m50_to_ef @ fs.r) / 1000.0)
        ranges = [float(np.linalg.norm(rt - fs.r)) for k, (rt, _) in fs.targets.items()
                  if isinstance(k, int)]       # vehicles by NORAD id; not the pad's structures
        if ranges:                          # the nearest other vehicle's
            d = min(ranges)
            s += ("  target %5.0f m" % d) if d < 1e5 else ("  target %5.0f km" % (d / 1000.0))
        s += "  EV %+.2f  Milky Way x%.2f" % (self.exposure.ev, self.exposure.milkyway)
        if fs.stale:
            s += "  STALE"
        return s

    FRAME_HZ = 60.0

    def _maybe_tick(self):
        now = time.monotonic()
        if now < self.frameDue:
            return
        # The next frame a period after this one was due, unless far behind.
        self.frameDue = max(self.frameDue + 1.0 / self.FRAME_HZ, now - 0.5 / self.FRAME_HZ)
        self.tick()

    def tick(self):
        fs = self.feed.state()
        if fs.ok and fs.unix is not None:
            fs.sky = self.ephemeris.at(fs.unix)
            for g in self.ground:
                fs.targets[g.key] = g.state(fs)
        self.frame = fs
        if POSE_LOG_S > 0 and fs.ok and fs.gmt is not None and fs.m50_to_ef is not None \
                and abs(fs.gmt - getattr(self, "_poseAt", -1e9)) >= POSE_LOG_S:
            self._poseAt = fs.gmt
            print(pose_line(fs), file=sys.stderr, flush=True)
        if LIGHTING['runway_reduced'] and not LIGHTING['descended'] and fs.ok and getattr(fs, 'r', None) is not None:
            rn = float(np.linalg.norm(fs.r))
            if rn > 0.0 and float(np.dot(fs.v, fs.r)) / rn < -10.0:      # sinking faster than 10 m/s: a landing to come
                LIGHTING['descended'] = True
        state = "no truth" if not fs.ok else "stale" if fs.stale else "no date" if fs.unix is None else "ok"
        if state != getattr(self, "_feedState", None):
            if state == "ok":
                if getattr(self, "_feedState", None) is not None:
                    print("portview: truth data back", file=sys.stderr, flush=True)
            elif state == "no truth":
                print("portview: NO TRUTH DATA (yaGPC2 with YAGPC_VEHDYN=1, %s); views dark"
                      % self.feed.describe(), file=sys.stderr, flush=True)
            elif state == "stale":
                print("portview: truth data STALE", file=sys.stderr, flush=True)
            else:
                print("portview: truth data has no date (Sun, Moon, planets hidden)",
                      file=sys.stderr, flush=True)
            self._feedState = state
        for v in self.views:
            if v.isVisible() and not v.isMinimized():       # a minimized window is not drawn
                v.update()
        self.ticks += 1
        if self.args.stats:
            now = time.monotonic()
            if not hasattr(self, 'statsAt'):
                self.statsAt, self.statsN = now, {v.name: v.frames for v in self.views}
            elif now - self.statsAt >= 5.0:
                dt = now - self.statsAt
                print("portview: frames/s " + "  ".join(
                    "%s %.1f" % (v.name, (v.frames - self.statsN[v.name]) / dt) for v in self.views),
                    flush=True)
                self.statsAt, self.statsN = now, {v.name: v.frames for v in self.views}
        if self.args.snapshot and self.ticks == 60:
            for v in self.views:
                path = "%s-%s.png" % (self.args.snapshot, v.name)
                v.grabFramebuffer().save(path)
                print("portview: saved", path)
            QtWidgets.QApplication.quit()


def parse_geometry(specs, names):
    """--geometry VIEW=WxH+X+Y (or a bare WxH+X+Y with a single view)."""
    out = {}
    for spec in specs or []:
        name, _, g = spec.rpartition('=')
        if not name:
            if len(names) != 1:
                sys.exit("portview: with several views, give --geometry VIEW=WxH+X+Y")
            name = names[0]
        if name not in names:
            sys.exit("portview: --geometry for a view not shown: %s" % name)
        import re
        m = re.fullmatch(r'(?:(\d+)x(\d+))?(?:([+-]\d+)([+-]\d+))?', g)
        if not m or not g:
            sys.exit("portview: bad geometry %r" % g)
        out[name] = tuple(None if x is None else int(x) for x in m.groups())
    return out


def preload_month(arg):
    """The Blue Marble month to load before any truth arrives: --month, else
    the flight's own (YAGPC_RNP = year,day-of-year, as fly_sts134 and
    simulatePASS give yaGPC2), else None."""
    if arg:
        return arg if 1 <= arg <= 12 else None
    try:
        year, day = (int(x) for x in os.environ.get("YAGPC_RNP", "").split(","))
        import datetime
        return (datetime.date(year, 1, 1) + datetime.timedelta(days=day - 1)).month
    except (ValueError, OverflowError):
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="The views out of the Orbiter's windows, from yaGPC2's truth state.")
    ap.add_argument("--views", default="front", metavar="LIST",
                    help="comma-separated, from %s (default front)" % ",".join(VIEWS))
    ap.add_argument("--cctv-zoom", type=float, default=40.0, choices=sorted(CCTV_ZOOMS),
                    help="the cctv view's camera field, deg across: 40.0 (the corridor, default), "
                         "10.1 (full zoom, alignment) or 74.4 (no zoom)")
    ap.add_argument("--cctv-overlay", choices=('auto', 'corridor', 'alignment', 'none'), default='auto',
                    help="the CC 9-17 transparency on the cctv view (auto: on at 40.0 and 10.1)")
    ap.add_argument("--test-sight", default='up', metavar="VIEW",
                    help="--test vbar/flyaround: the view whose sight line the target is put on "
                         "(default up; cctv or cl to line PMA-2 up on the centerline camera)")
    ap.add_argument("--test-offset", default="0,0", metavar="RIGHT,UP",
                    help="--test vbar: move the target off that sight line, m, in the view's "
                         "right and up (e.g. 0.3048,0 for a foot to the right)")
    ap.add_argument("--size", type=int, default=FULL_SIZE, metavar="N",
                    help="Scale: 768 is full size (default), 512 is 2/3, 384 is half, etc.")
    ap.add_argument("--crop", action="store_true",
                    help="resizing keeps the angle per pixel (shows more or less sky) "
                         "instead of the field of view")
    ap.add_argument("--geometry", action="append", metavar="VIEW=WxH+X+Y",
                    help="a view's window size and/or place, logical pixels "
                         "(overrides --size for that window); repeatable")
    ap.add_argument("--port-base", type=int,
                    default=int(os.environ.get("NSTS_BUS_PORT_BASE", "6900")))
    ap.add_argument("--pad", default=os.environ.get("NSTS_PAD", "lc39a"), choices=list(PADS) + ['none'],
                    help="the launch pad whose structures to draw (default lc39a, STS-134's; NSTS_PAD in the "
                         "environment sets the default, lc39b for STS-81)")
    ap.add_argument("--site", default="ksc", metavar="SITE",
                    help="the landing site whose close-up imagery to load (default ksc; "
                         "none for none).  A list, ksc,zza, loads the first now and each other one once the "
                         "eye has left the one before, uploaded over many frames")
    ap.add_argument("--star-core", type=float, default=float(os.environ.get("NSTS_STAR_CORE") or 1.0), metavar="F",
                    help="the faintest stars' core radius, in pixels (default 1.0, made for a 4K screen).  Smaller is "
                         "sharper, but too small shimmers as the view moves.  On a 1920x1080 screen try "
                         "--star-core 0.1 --star-gain 0.7.  A star's total light is kept as the core changes.  "
                         "Default: $NSTS_STAR_CORE if set")
    ap.add_argument("--star-gain", type=float, default=float(os.environ.get("NSTS_STAR_GAIN") or 1.0), metavar="G",
                    help="every star's brightness times G (default 1.0, made for a 4K screen).  A tight --star-core "
                         "puts a faint star's light on fewer pixels, so more of them show; on a 1920x1080 screen "
                         "--star-core 0.1 --star-gain 0.7 is a good setting (0.5 shows about as many stars as the "
                         "defaults do, but sharp)")
    ap.add_argument("--fps", type=float, default=float(os.environ.get("NSTS_PORTVIEW_HZ") or 0) or None, metavar="HZ",
                    help="frames a second each view is drawn at (default: the Controls window's last setting, else "
                         "60; NSTS_PORTVIEW_HZ).  A GPU that cannot keep up runs flat out at any setting above what "
                         "it manages: a Raspberry Pi 5 draws four views at 5 or fewer")
    ap.add_argument("--msaa", type=int, default=4, metavar="N",
                    help="samples a pixel for the vehicles' edges (default 4; 0 or 1 for none; "
                         "none with reduced textures)")
    ap.add_argument("--night-terrain", type=float, metavar="F", default=EarthLayer.NIGHT_AMB,
                    help="the terrain's glow on a moonless night, as a fraction of an overhead full Moon's "
                         "(default 0.1, or NSTS_NIGHT_TERRAIN; 0 is flat black)")
    ap.add_argument("--night-lights", choices=('on', 'off'), default=os.environ.get("NSTS_NIGHT_LIGHTS", "on"),
                    help="the default for --runway-lights and --pad-lights together (default on; NSTS_NIGHT_LIGHTS): "
                         "the SLF is lit for an RTLS or for the aircraft supporting a launch, and the pad may or may "
                         "not be lit for a night landing, so each can be set alone")
    ap.add_argument("--pad-lighting", choices=('full', 'reduced'), default=os.environ.get("NSTS_PAD_LIGHTING"),
                    help="the pad's night lights (default: the Controls window's last setting, else full; "
                         "NSTS_PAD_LIGHTING).  reduced, for a slow GPU: the searchlights without the structure's "
                         "lamps and floods")
    ap.add_argument("--runway-lighting", choices=('full', 'reduced'), default=os.environ.get("NSTS_RUNWAY_LIGHTING"),
                    help="the SLF's night lights (default: the Controls window's last setting, else full; "
                         "NSTS_RUNWAY_LIGHTING).  reduced, for a slow GPU: dark until the vehicle descends, and "
                         "every other edge lamp")
    ap.add_argument("--runway-lights", choices=('on', 'off'), default=None,
                    help="the Shuttle Landing Facility's lights and floodlights at night (default: --night-lights)")
    ap.add_argument("--pad-lights", choices=('on', 'off'), default=None,
                    help="the launch pad's searchlights, floodlights and structure lamps at night (default: "
                         "--night-lights)")
    ap.add_argument("--lit-runway", choices=('auto', '15', '33'), default='auto',
                    help="the runway whose lights and head-of-runway floodlights are on (default auto: the "
                         "runway whose threshold is nearer the eye)")
    ap.add_argument("--terrain", choices=('on', 'off'), default='on',
                    help="the ground's heights near the landing site and the pads (default on)")
    ap.add_argument("--thin-gain", type=float, metavar="G",
                    default=float(os.environ.get("NSTS_THIN_GAIN", "0.2")),
                    help="the brightness that triangles under a pixel across keep, 0 to 1 (default "
                         "0.2, or NSTS_THIN_GAIN in the environment, which is how a run started "
                         "by simulatePASS or the manager gets another; 1 for none): thin struts "
                         "lit against black space crawl as the station moves, and the eye is "
                         "made to see it")
    ap.add_argument("--textures", choices=('auto', 'full', 'reduced'), default='auto',
                    help="texture memory: full (~1.2 GB), reduced (~0.5 GB: half-size, "
                         "compressed), or auto: reduced on a GPU with under 3 GB of its own "
                         "(default)")
    ap.add_argument("--month", type=int, metavar="N",
                    help="the Blue Marble month to load at start-up, during a hold, so that "
                         "the first dated frame need not (default: the month of the flight "
                         "date in YAGPC_RNP, year,day, which fly_sts134 sets; none if neither; "
                         "any other month is still loaded when its date arrives)")
    ap.add_argument("--check", action="store_true",
                    help="only say whether portview can run here (modules, assets), and exit")
    ap.add_argument("--stats", action="store_true",
                    help="print each view's frames per second to stdout, every 5 s")
    ap.add_argument("--hud-key", action="store_true",
                    help="let the H key toggle the operator's status line (GMT, altitude, exposure) over the views; "
                         "without it H does nothing, and no simulator text is ever drawn on a crew view")
    ap.add_argument("--exposure", type=float, default=-1.0, metavar="EV",
                    help="exposure, stops above (+) or below (-) the design one "
                         "(default -1)")
    ap.add_argument("--milkyway", type=float, default=0.5, metavar="X",
                    help="the Milky Way's brightness relative to the stars "
                         "(default 0.5)")
    ap.add_argument("--test", nargs='?', const='lvlh',
                    metavar="lvlh|baydown|vbar|flyaround|hover|RA,DEC|BODY",
                    help="no yaGPC2: a synthetic orbit, holding LVLH (default), LVLH "
                         "with the payload bay to the Earth (baydown), or "
                         "inertial with the nose at J2000 RA,DEC (deg) or at a body "
                         "(sun, moon, venus, mars, jupiter, saturn)")
    ap.add_argument("--test-date", metavar="UTC",
                    help="with --test, the start, YYYY-MM-DD[THH:MM[:SS]] UTC (default now)")
    ap.add_argument("--test-alt", type=float, default=400.0, metavar="KM",
                    help="with --test, the orbit's altitude (default 400 km)")
    ap.add_argument("--test-at", metavar="LAT,LON,ALT_M,HDG,PITCH",
                    help="with --test hover: where, how high, heading and pitch (deg, m)")
    ap.add_argument("--vehicle", action="append", default=[], metavar="KEY",
                    help="draw this variant of a vehicle instead of its usual model (e.g. hst1990: "
                         "Hubble as deployed); repeatable")
    ap.add_argument("--history-model", action="append", default=[], metavar="KEY",
                    help="draw this historical station model (portview/history_models.py installs them: mir1997, iss2007a, iss134b ...) "
                         "in place of the usual Mir or ISS; repeatable; nothing is substituted when one is not installed")
    ap.add_argument("--test-target", default='iss', metavar="KEY",
                    help="with --test vbar or flyaround, the vehicle (default iss)")
    ap.add_argument("--test-range", type=float, default=100.0, metavar="M",
                    help="with --test vbar or flyaround, the vehicle's distance (default 100 m); with "
                         "--test-approach, where the approach stops and station-keeping begins")
    ap.add_argument("--test-phase", type=float, default=0.0, metavar="DEG",
                    help="with --test flyaround, where round the circle to start (deg; 0 ahead "
                         "on the +V-bar, 90 below)")
    ap.add_argument("--test-lap", type=float, default=5400.0, metavar="S",
                    help="with --test flyaround, the seconds a lap (default 5400)")
    ap.add_argument("--test-approach", type=float, metavar="M",
                    help="with --test vbar, start this far off and close at range/1000 per "
                         "second (the Shuttle's rule of thumb) to --test-range, then hold")
    ap.add_argument("--test-lon", type=float, metavar="DEG",
                    help="with --test, start over this longitude (east +) on the equator")
    ap.add_argument("--test-rate", type=float, default=1.0, metavar="X",
                    help="with --test, vehicle time per wall second")
    ap.add_argument("--snapshot", metavar="PREFIX",
                    help="save each view's first second as PREFIX-VIEW.png and exit")
    args = ap.parse_args(argv)
    STAMP['on'] = not args.check             # --check's one line is parsed, not read

    CCTV['zoom'] = args.cctv_zoom
    VIEWS['cctv']['hfov'] = args.cctv_zoom
    CCTV['overlay_auto'] = args.cctv_overlay == 'auto'
    CCTV['overlay'] = (('none' if args.cctv_zoom > 70.0 else
                        'alignment' if args.cctv_zoom < 20.0 else 'corridor')
                       if args.cctv_overlay == 'auto' else args.cctv_overlay)
    names = [n.strip() for n in args.views.split(',') if n.strip()]
    for n in names:
        if n not in VIEWS:
            sys.exit("portview: no view %r (views: %s)" % (n, ", ".join(VIEWS)))
    geoms = parse_geometry(args.geometry, names)
    test = None
    bodies = ['sun', 'moon'] + [n for n, _, _ in PLANETS]
    if args.test:
        if args.test in ('lvlh', 'baydown', 'vbar', 'flyaround') or args.test in bodies:
            test = args.test
        elif args.test == 'hover':
            try:
                test = ('hover',) + tuple(float(x) for x in args.test_at.split(','))
                assert len(test) == 6
            except (AttributeError, ValueError, AssertionError):
                sys.exit("portview: --test hover needs --test-at LAT,LON,ALT_M,HDG,PITCH")
        else:
            try:
                ra, dec = (float(x) for x in args.test.split(','))
            except ValueError:
                sys.exit("portview: --test lvlh|baydown, --test RA,DEC or --test %s"
                         % "|".join(bodies))
            test = (ra, dec)

    for path in (HIPPARCOS, DE440S, WATERMASK):
        if not os.path.exists(path):
            sys.exit("portview: missing %s\n  unpack portview-essential.7z in yaShuttle/discretePanel" % path)
    try:
        from PIL import Image
        ephemeris = Ephemeris(DE440S)
    except ImportError as e:
        sys.exit("portview: a module it needs is missing (%s).\n"
                 "  pip install skyfield Pillow" % e.name)
    if os.path.exists(MILKYWAY):
        milkyway = np.load(MILKYWAY)
    else:
        print("portview: no Milky Way (portview-optional.7z has it): the sky is the stars alone")
        milkyway = np.zeros((8, 16, 3), np.float16)
    stars = np.load(HIPPARCOS)
    # The Moon is a featureless dot at portview's resolution, so no picture of it is shipped: a plain
    # disk (the shader cuts the disk out) matching the old texture's mean brightness as rendered stands in.  A textures/moon.jpg,
    # if one is present, is still used.
    if os.path.isfile(MOON_IMAGE):
        moon = np.asarray(Image.open(MOON_IMAGE).convert('RGB'))
    else:
        moon = np.full((16, 16, 3), 137, np.uint8)
    site = None
    TERRAIN['on'] = args.terrain == 'on'
    EarthLayer.NIGHT_AMB = args.night_terrain
    PAD_LIGHTS['on'] = (args.pad_lights or args.night_lights) == 'on'
    saved = controls_load()
    LIGHTING['pad_reduced'] = (args.pad_lighting or saved.get('pad_lighting') or 'full') == 'reduced'
    LIGHTING['runway_reduced'] = (args.runway_lighting or saved.get('runway_lighting') or 'full') == 'reduced'
    if not args.fps:
        args.fps = float(saved.get('fps') or 60.0)
    print("portview: %g frames a second; pad lighting %s, runway lighting %s" % (
        min(60.0, max(1.0, args.fps)), "reduced" if LIGHTING['pad_reduced'] else "full",
        "reduced" if LIGHTING['runway_reduced'] else "full"), file=sys.stderr, flush=True)
    RUNWAY_LIGHTS.update(on=(args.runway_lights or args.night_lights) == 'on', runway='15' if args.lit_runway == 'auto' else args.lit_runway,
                         auto=args.lit_runway == 'auto')
    MSAA['samples'] = args.msaa
    STAR_CORE['f'] = min(2.0, max(0.1, args.star_core))
    STAR_CORE['gain'] = min(10.0, max(0.0, args.star_gain))
    THIN['gain'] = min(1.0, max(0.0, args.thin_gain))
    others = []
    if args.site != 'none':
        for name in args.site.split(','):       # ksc,zza: the first is on the GPU at the start, the others follow
            path = os.path.join(SITES_DIR, name)
            if os.path.exists(os.path.join(path, "ring.json")):
                if site is None:
                    site = Site(path)
                else:
                    others.append(Site(path, eager=False))
            elif name in BARE_SITES:
                print("portview: no imagery for site %r (portview-optional.7z has the sites'); its runway is drawn on plain "
                      "ground" % name)
                if site is None:
                    site = BareSite(name)
                else:
                    others.append(BareSite(name))
            else:
                print("portview: no imagery for site %r (portview-optional.7z has the sites'); "
                      "the Earth near it is not shown in detail" % name)

    QtCore.QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    fmt = QtGui.QSurfaceFormat()
    fmt.setVersion(4, 1)
    fmt.setProfile(QtGui.QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setSwapInterval(0)
    QtGui.QSurfaceFormat.setDefaultFormat(fmt)
    try:                                    # its name in the Dock, and no App Nap (macdock.py)
        import macdock
        macdock.set_app_name("portview")
    except Exception:
        pass
    qapp = QtWidgets.QApplication(sys.argv[:1])
    TEXTURES['mode'] = args.textures
    Resources._instance = Resources(milkyway, stars, moon, site, others)
    Resources._instance.preloadMonth = preload_month(args.month)

    unix0 = None
    if args.test_date:
        import datetime
        try:
            unix0 = datetime.datetime.fromisoformat(args.test_date).replace(
                tzinfo=datetime.timezone.utc).timestamp()
        except ValueError:
            sys.exit("portview: --test-date wants YYYY-MM-DD[THH:MM[:SS]] (UTC)")
    vehicles = vehicle_models(args.vehicle)
    if args.test_target != 'iss' and args.test_target not in vehicles:
        sys.exit("portview: no vehicle %r (prepared: iss, %s)" % (args.test_target, ", ".join(vehicles)))
    target_id = vehicles.get(args.test_target, ISS_NORAD)
    feed = (TestFeed(test, args.test_rate, unix0, ephemeris, args.test_alt, args.test_lon,
                     args.test_range, target_id, args.test_approach, args.test_lap,
                     args.test_phase) if test
            else TruthFeed(args.port_base))
    if test:
        if args.test_sight not in VIEWS:
            sys.exit("portview: --test-sight: no view %r" % args.test_sight)
        try:
            feed.offset = tuple(float(x) for x in args.test_offset.split(','))
            assert len(feed.offset) == 2
        except (ValueError, AssertionError):
            sys.exit("portview: --test-offset wants RIGHT,UP (m)")
        feed.sight = args.test_sight
    scale = args.size / float(FULL_SIZE)
    exposure = Exposure(args.exposure, args.milkyway)
    models = {}
    if os.path.exists(os.path.join(ISS_MODEL, "model.json")):
        models[ISS_NORAD] = Model(ISS_MODEL)
    for key, norad in vehicles.items():
        models[norad] = Model(os.path.join(CACHE, "models", key))
    for key in args.history_model:
        models.update(history_model(key))
    ground = []
    if os.path.exists(os.path.join(GANTRY_MODEL, "model.json")) and args.pad != 'none':
        lat, lon, heading = PADS[args.pad]
        models[args.pad] = Model(GANTRY_MODEL, point=False)
        models[args.pad].slamps = structure_lamps(models[args.pad])
        models[args.pad].floods = structure_floods(models[args.pad])
        print("portview: %d warm lamps and 8 floods on the pad structure" % len(models[args.pad].slamps), file=sys.stderr)
        ground.append(GroundObject(args.pad, lat, lon, PAD_SURFACE_FT.get(args.pad, 48.0) * 0.3048, heading, offset=GANTRY_STACK))
        PAD_LIGHTS['obj'] = ground[-1]
    layers = [MilkyWayLayer(exposure), StarLayer(exposure), PlanetLayer(exposure),
              SunLayer(), MoonLayer(), EarthLayer(), LampLayer(exposure), VehicleLayer(models, exposure)]
    views = []
    app = Portview(args, feed, views, exposure, ephemeris)
    app.hud_key = bool(getattr(args, 'hud_key', False))
    app.ground = ground
    for i, n in enumerate(names):
        v = ViewWidget(app, n, VIEWS[n], scale, args.crop, layers)
        w, h, x, y = geoms.get(n, (None,) * 4)
        if w is not None:
            v.resize(w, h)
        v.move(x if x is not None else 40 + 40 * i, y if y is not None else 40 + 40 * i)
        v.show()
        views.append(v)
    app.controls = ControlWindow(app, any(VIEWS[n].get('cctv') for n in names))
    cw, ch, cx, cy = geoms.get('controls', (None,) * 4)
    app.controls.move(cx if cx is not None else 40, cy if cy is not None else 40)
    app.controls.show()
    if app.station != "all":
        app.set_station(app.station)
    return qapp.exec()


if __name__ == "__main__":
    if "--gl-probe" in sys.argv[1:]:    # what portview.py --setup asks before fetching or converting the 500 m months
        sys.exit(gl_probe())
    sys.exit(main())
