#!/usr/bin/env python3
"""Convert NASA's 500 m Blue Marble pictures into the textures portview streams onto the graphics card.

    convert_bm500.py [--month N] [--tiles A1,B1,...] [--jobs N]
    convert_bm500.py --lights [--tiles A1,B1,...] [--jobs N]

The pictures are distributed as NASA publishes them, one archive per month (portview-bm500-MM.7z, about 360 MB): eight JPEGs of 21600 x 21600
pixels (A1 B1 C1 D1 across the northern hemisphere from 180 W, A2 B2 C2 D2 across the southern) in cache/bm500/raw/.  Each becomes four
quarters of 10800 x 10800 with their mipmaps, compressed to BC1 (S3TC, which every desktop graphics card takes; quarters because many take no
texture wider than 16384), in cache/bm500/bc1q/ -- about 310 MB a tile, 2.4 GB a month.  It is done once: a finished quarter is never made
again.  portview.py starts this by itself for the month it needs; it can also be run by hand, e.g. before a flight.

--lights does the same for NASA's Black Marble 2016 at 500 m, the city lights by night: the eight greyscale pictures (21600 x 21600, the same
tiling as the Blue Marble's, 15 arc seconds a pixel) in cache/nightlights500/ become quarters in cache/bm500/nl/, tinted the warm white of the
3 km map portview has always used (so the two join without a seam) and compressed the same way.  portview starts it by itself.

Needs numpy and Pillow, no graphics card.

File format (.bm5): b"BM5\\0", uint32 width, height, levels, GL internal format; then, per level from 0, uint32 byte count and the blocks.
"""
import argparse
import multiprocessing
import os
import shutil
import struct
import subprocess
import sys
import time

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache", "bm500")
RAW = os.path.join(CACHE, "raw")
OUT = os.path.join(CACHE, "bc1q")
LIGHTS_RAW = os.path.join(HERE, "cache", "nightlights500")     # NASA's BlackMarble_2016_<tile>_gray.jpg
LIGHTS_OUT = os.path.join(CACHE, "nl")                         # the quarters: nl500_<tile><q>.bm5 (month 0 stands for the lights below)
# The 3 km lights portview has always used are warm white, R:G:B = 1 : 0.917 : 0.788 where bright (measured on cache/nightlights.jpg).  A grey value
# g becomes that colour with the same mean of the three channels, so a 500 m pixel and the 3 km pixel that averages it agree.
LIGHTS_TINT = np.array([1.0, 0.917, 0.788], np.float32) * 3.0 / (1.0 + 0.917 + 0.788)
TILES = ("A1", "B1", "C1", "D1", "A2", "B2", "C2", "D2")
BC1_SRGB = 0x8C4C                    # GL_COMPRESSED_SRGB_S3TC_DXT1_EXT
QUARTER_BYTES = 8 * 10800 * 10800 // 16 * 4 // 3       # one output file, about
STRIP = 512                          # pixel rows worked at a time


def source_path(month, tile):
    if month == 0:
        return os.path.join(LIGHTS_RAW, "BlackMarble_2016_%s_gray.jpg" % tile)
    return os.path.join(RAW, "world.2004%02d.3x21600x21600.%s.jpg" % (month, tile))


def quarter_path(month, tile, q):
    """Quarter q of a tile: 0 north-west, 1 north-east, 2 south-west, 3 south-east."""
    if month == 0:
        return os.path.join(LIGHTS_OUT, "nl500_%s%d.bm5" % (tile, q))
    return os.path.join(OUT, "bm500_%02d_%s%d.bm5" % (month, tile, q))


def tile_converted(month, tile):
    return all(os.path.exists(quarter_path(month, tile, q)) for q in range(4))


def months_available():
    """The months whose eight tiles are all here, as pictures or already converted."""
    return [m for m in range(1, 13) if all(os.path.exists(source_path(m, t)) or tile_converted(m, t) for t in TILES)]


def month_state(month):
    """(source pictures present of 8, converted quarters present of 32) for a month: what a status report and the wizard's pre-flight say."""
    raw = sum(1 for t in TILES if os.path.exists(source_path(month, t)))
    conv = sum(1 for t in TILES for q in range(4) if os.path.exists(quarter_path(month, t, q)))
    return raw, conv


def closest_month(month, among):
    """The month in `among` fewest months from `month` round the year (the earlier of two equally near), or None."""
    return min(among, key=lambda m: (min((m - month) % 12, (month - m) % 12), (m - month) % 12 <= 6)) if among else None


def encode_bc1(rgb):
    """BC1 blocks of an (h, w, 3) uint8 image (edges repeated to a multiple of four): the two ends of each block's colour range, pulled in a
    little, and each pixel the nearest of the four colours on the line between them."""
    h, w, _ = rgb.shape
    if h % 4 or w % 4:
        rgb = np.pad(rgb, ((0, -h % 4), (0, -w % 4), (0, 0)), mode="edge")
        h, w, _ = rgb.shape
    p = rgb.reshape(h // 4, 4, w // 4, 4, 3).transpose(0, 2, 1, 3, 4).reshape(-1, 16, 3).astype(np.float32)
    lo, hi = p.min(axis=1), p.max(axis=1)
    mean = p.mean(axis=1)
    flat = (hi - lo).max(axis=1) <= FLAT
    c = p - mean[:, None, :]
    for k in (0, 2):                          # red or blue running against green: that channel's ends belong the other way round
        against = np.einsum("ij,ij->i", c[:, :, k], c[:, :, 1]) < 0
        lo[against, k], hi[against, k] = hi[against, k], lo[against, k].copy()
    inset = (hi - lo) / 16.0
    scale = np.array([31.0, 63.0, 31.0], np.float32) / 255.0
    q0 = np.rint(np.clip(hi - inset, 0, 255) * scale).astype(np.uint16)
    q1 = np.rint(np.clip(lo + inset, 0, 255) * scale).astype(np.uint16)
    v0 = (q0[:, 0] << 11) | (q0[:, 1] << 5) | q0[:, 2]
    v1 = (q1[:, 0] << 11) | (q1[:, 1] << 5) | q1[:, 2]
    swap = v0 < v1                            # the four-colour mode is the one with the larger value first
    v0, v1 = np.where(swap, v1, v0), np.where(swap, v0, v1)
    q0, q1 = np.where(swap[:, None], q1, q0), np.where(swap[:, None], q0, q1)

    def expand(q):
        r, g, b = q[:, 0], q[:, 1], q[:, 2]
        return np.stack([(r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)], axis=1).astype(np.float32)

    e0, e1 = expand(q0), expand(q1)
    d = e0 - e1
    dd = np.einsum("ij,ij->i", d, d)
    t = np.einsum("ikj,ij->ik", p - e1[:, None, :], d) / np.maximum(dd, 1.0)[:, None]
    step = np.clip(np.rint(t * 3.0), 0, 3).astype(np.uint8)            # 0 at colour 1 ... 3 at colour 0
    index = np.array([1, 3, 2, 0], np.uint32)[step]
    index[v0 == v1] = 0
    bits = np.bitwise_or.reduce(index << (2 * np.arange(16, dtype=np.uint32)), axis=1)
    if flat.any():
        # 565 ends are up to 4 steps off a colour, which tints a whole ocean; a point a third of the way between two of them comes within 1
        m = np.clip(np.rint(mean[flat]), 0, 255).astype(np.intp)
        r, g, b = _FLAT5[m[:, 0]], _FLAT6[m[:, 1]], _FLAT5[m[:, 2]]
        a0 = (r[:, 0] << 11) | (g[:, 0] << 5) | b[:, 0]
        a1 = (r[:, 1] << 11) | (g[:, 1] << 5) | b[:, 1]
        turned = a0 < a1                      # ends the other way round: the same point is then the other third
        v0[flat], v1[flat] = np.maximum(a0, a1), np.minimum(a0, a1)
        bits[flat] = np.where(a0 == a1, 0, np.where(turned, 0xFFFFFFFF, 0xAAAAAAAA)).astype(np.uint32)
    out = np.empty(len(v0), dtype=[("c0", "<u2"), ("c1", "<u2"), ("i", "<u4")])
    out["c0"], out["c1"], out["i"] = v0, v1, bits
    return out.tobytes()


def _flat_table(bits):
    """For each 8-bit value the pair of `bits`-bit ends whose two-thirds point comes nearest it."""
    n = np.arange(1 << bits)
    e = (n << (8 - bits)) | (n >> (2 * bits - 8))
    third = (2 * e[:, None] + e[None, :]) / 3.0
    spread = np.abs(e[:, None] - e[None, :])
    cost = np.abs(third.reshape(1, -1) - np.arange(256)[:, None]) + 0.03 * spread.reshape(1, -1)
    best = np.argmin(cost, axis=1)
    return np.stack([best >> bits, best & ((1 << bits) - 1)], axis=1).astype(np.uint16)


_FLAT5, _FLAT6 = _flat_table(5), _flat_table(6)
FLAT = 4                             # a block no channel of which varies more than this is one colour (the ocean): matched by the tables


_TO_LINEAR = np.where(np.arange(256) / 255.0 <= 0.04045, np.arange(256) / 255.0 / 12.92,
                      ((np.arange(256) / 255.0 + 0.055) / 1.055) ** 2.4).astype(np.float32)


def halve(rgb):
    """The next mipmap level down: 2 x 2 averaged in linear light (an odd last row or column is dropped), a strip at a time."""
    if rgb.shape[0] < 2:
        rgb = np.repeat(rgb, 2, axis=0)
    if rgb.shape[1] < 2:
        rgb = np.repeat(rgb, 2, axis=1)
    h, w = rgb.shape[0] // 2, rgb.shape[1] // 2
    out = np.empty((h, w, 3), np.uint8)
    for y in range(0, h, STRIP // 2):
        n = min(STRIP // 2, h - y)
        lin = _TO_LINEAR[rgb[2 * y: 2 * (y + n), :2 * w]]
        m = lin.reshape(n, 2, w, 2, 3).mean(axis=(1, 3))
        s = np.where(m <= 0.0031308, m * 12.92, 1.055 * np.power(m, 1 / 2.4) - 0.055)
        out[y: y + n] = np.clip(np.rint(s * 255.0), 0, 255)
    return out


def write_quarter(rgb, out):
    """One square quarter picture, with its whole mipmap chain, into the file `out` (made whole or not at all)."""
    size = rgb.shape[0]
    levels = size.bit_length()
    tmp = "%s.tmp%d" % (out, os.getpid())
    try:
        with open(tmp, "wb") as f:
            f.write(b"BM5\0" + struct.pack("<4I", size, size, levels, BC1_SRGB))
            for lv in range(levels):
                if lv:
                    rgb = halve(rgb)
                side = rgb.shape[0]
                f.write(struct.pack("<I", ((side + 3) // 4) ** 2 * 8))
                for y in range(0, side, STRIP):
                    f.write(encode_bc1(rgb[y: y + STRIP]))
        os.replace(tmp, out)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def convert_tile(job):
    """(month, tile) -> its four quarters; returns (name, seconds, error or None)."""
    month, tile = job
    name = "%02d %s" % (month, tile)
    t0 = time.time()
    try:
        Image.MAX_IMAGE_PIXELS = None
        with Image.open(source_path(month, tile)) as img:
            w, h = img.size
            if h != w or w % 2:
                raise ValueError("unexpected picture %dx%d" % (w, h))
            half = w // 2
            img.load()                        # the whole picture once, about 1.9 GB as Pillow holds it; then a quarter at a time
            for q in range(4):
                if not os.path.exists(quarter_path(month, tile, q)):
                    x, y = (q % 2) * half, (q // 2) * half
                    with img.crop((x, y, x + half, y + half)) as part:
                        if month == 0:                # the lights: a grey picture, tinted
                            g = np.asarray(part.convert("L"), np.float32)
                            a = np.clip(np.rint(g[:, :, None] * LIGHTS_TINT), 0, 255).astype(np.uint8)
                        else:
                            a = np.asarray(part if part.mode == "RGB" else part.convert("RGB"))
                    write_quarter(a, quarter_path(month, tile, q))
                    del a
    except Exception as e:                    # noqa: one tile's failure is reported and the others carry on
        return name, time.time() - t0, str(e) or type(e).__name__
    return name, time.time() - t0, None


def pid_alive(pid):
    if os.name == "nt":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)           # PROCESS_QUERY_LIMITED_INFORMATION
        if h:
            ctypes.windll.kernel32.CloseHandle(h)
        return bool(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


def take_lock(out=None):
    """True if no other conversion is running (a lock left by a dead one is taken over)."""
    path = os.path.join(out or OUT, "converting.pid")
    try:
        with open(path) as f:
            other = int(f.read().strip())
        if other != os.getpid() and pid_alive(other):
            return False
    except (OSError, ValueError):
        pass
    with open(path, "w") as f:
        f.write("%d\n" % os.getpid())
    return True


def default_jobs():
    """Tiles converted at once: each needs 3 to 4.5 GB while it is worked (3.1 measured on Linux, 4.2 on macOS) and a simulation may be flying beside, so one for every 16 GB of
    memory, and never more than two."""
    jobs = max(1, min(2, (os.cpu_count() or 4) // 4))
    try:
        jobs = max(1, min(jobs, int(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / (15.0 * 2 ** 30))))
    except (AttributeError, ValueError, OSError):
        jobs = 1
    return jobs


def detach(args):
    """Start this program again, with `args`, as a process of nobody's, and leave.  portview uses it on Windows, where a simulation being
    ended kills a program's whole tree (taskkill /T follows each process's parent): the converter's parent is this one, already gone."""
    how = ({"creationflags": 0x08000000 | 0x00000200} if os.name == "nt"        # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
           else {"start_new_session": True})
    subprocess.Popen([sys.executable, "-u", os.path.abspath(__file__)] + args, stdin=subprocess.DEVNULL, stdout=sys.stdout, stderr=sys.stderr, **how)
    return 0


def main():
    if "--detach" in sys.argv[1:]:
        return detach([a for a in sys.argv[1:] if a != "--detach"])
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--month", type=int, help="1-12 (default: every month whose pictures are here)")
    ap.add_argument("--lights", action="store_true", help="the 500 m Black Marble city lights instead of a Blue Marble month")
    ap.add_argument("--tiles", default=",".join(TILES), help="which, and in what order (default all eight)")
    ap.add_argument("--jobs", type=int, default=default_jobs(), help="tiles converted at once (default %(default)s; each takes 3 to 4.5 GB of memory)")
    a = ap.parse_args()
    months = [0] if a.lights else [a.month] if a.month else range(1, 13)
    out_dir = LIGHTS_OUT if a.lights else OUT
    jobs = [(m, t) for m in months for t in a.tiles.split(",") if os.path.exists(source_path(m, t)) and not tile_converted(m, t)]
    if not jobs:
        print("convert_bm500: nothing to convert", flush=True)
        return 0
    os.makedirs(out_dir, exist_ok=True)
    need, free = 4 * len(jobs) * QUARTER_BYTES, shutil.disk_usage(out_dir).free
    if free < need + 2 ** 30:
        print("convert_bm500: %.1f GB of disk needed and %.1f GB free; nothing converted" % (need / 1e9, free / 1e9), flush=True)
        return 1
    if not take_lock(out_dir):
        print("convert_bm500: another conversion is already running", flush=True)
        return 0
    for f in os.listdir(out_dir):              # half-made files of a conversion that was stopped
        if ".tmp" in f:
            try:
                os.unlink(os.path.join(out_dir, f))
            except OSError:
                pass
    if hasattr(os, "nice"):
        os.nice(10)                           # a simulation may be flying beside this
    print("convert_bm500: %d tile(s) to convert, %.1f GB, %d at a time" % (len(jobs), need / 1e9, a.jobs), flush=True)
    t0, failed = time.time(), 0
    try:
        with multiprocessing.Pool(max(1, a.jobs)) as pool:
            for n, (name, secs, err) in enumerate(pool.imap_unordered(convert_tile, jobs), 1):
                failed += err is not None
                print("convert_bm500: %d/%d tile %s %s" % (n, len(jobs), name, "FAILED: " + err if err else "in %.0f s" % secs), flush=True)
    finally:
        try:
            os.unlink(os.path.join(out_dir, "converting.pid"))
        except OSError:
            pass
    print("convert_bm500: done in %.0f s%s" % (time.time() - t0, ", %d failed" % failed if failed else ""), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
