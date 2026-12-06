#!/usr/bin/env python3
"""Convert portview's 500 m Blue Marble tiles for graphics hardware that cannot use them as distributed.

    convert_bm500.py [--month N] [--tiles A1,B1,...] [--jobs N]

The tiles (cache/bm500/bm5/bm500_MM_T.bm5) are distributed in one format only: BC7, 21600 x 21600 pixels.  A GPU without BC7
(GL_ARB_texture_compression_bptc: macOS's OpenGL has none), or whose largest texture is smaller than that, needs them as four quarters of 10800
x 10800 in BC1 (S3TC, which has existed everywhere for twenty years), written to cache/bm500/bc1q/.  It is done once: a finished quarter is
never made again.  portview.py starts this by itself when it needs to; it can also be run by hand, e.g. before a flight.

BC1 is half the size of BC7 (about 2.4 GB of disk for a month's eight tiles) and visibly coarser.  Needs numpy and Pillow, no graphics card.

File format, as the .bm5 tiles: b"BM5\\0", uint32 width, height, levels, GL internal format; then, per level from 0, uint32 byte count and the blocks.
"""
import argparse
import multiprocessing
import os
import shutil
import struct
import sys
import time

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache", "bm500")
SRC = os.path.join(CACHE, "bm5")
OUT = os.path.join(CACHE, "bc1q")
TILES = ("A1", "B1", "C1", "D1", "A2", "B2", "C2", "D2")
BC7_SRGB = 0x8E8D
BC1_SRGB = 0x8C4C                    # GL_COMPRESSED_SRGB_S3TC_DXT1_EXT
QUARTER_BYTES = 8 * 10800 * 10800 // 16 * 4 // 3       # one output file, about
DECODED_LEVELS = 5                   # levels 0-4 of a tile halve exactly into quarters (1350 -> 675); below, they are made from level 4
STRIP = 512                          # pixel rows converted at a time


def source_path(month, tile):
    return os.path.join(SRC, "bm500_%02d_%s.bm5" % (month, tile))


def quarter_path(month, tile, q):
    """Quarter q of a tile: 0 north-west, 1 north-east, 2 south-west, 3 south-east."""
    return os.path.join(OUT, "bm500_%02d_%s%d.bm5" % (month, tile, q))


def read_levels(path):
    """(width, height, format, [(offset, bytes) per level])."""
    with open(path, "rb") as f:
        head = f.read(20)
        if head[:4] != b"BM5\0":
            raise ValueError("%s is not a .bm5 tile" % path)
        w, h, levels, fmt = struct.unpack("<4I", head[4:20])
        offs, pos = [], 20
        for _ in range(levels):
            f.seek(pos)
            n = struct.unpack("<I", f.read(4))[0]
            offs.append((pos + 4, n))
            pos += 4 + n
    return w, h, fmt, offs


def decode_bc7(mm, off, width, x0, y0, w, h):
    """The pixel rectangle (x0, y0, w, h) of a BC7 level `width` pixels wide, as an (h, w, 3) array."""
    bw = (width + 3) // 4
    bx0, bx1, by0, by1 = x0 // 4, (x0 + w + 3) // 4, y0 // 4, (y0 + h + 3) // 4
    rows = mm[off + by0 * bw * 16: off + by1 * bw * 16].reshape(by1 - by0, bw, 16)
    data = rows[:, bx0:bx1].tobytes()
    img = Image.frombytes("RGBA", ((bx1 - bx0) * 4, (by1 - by0) * 4), data, "bcn", 7)
    a = np.asarray(img)[y0 - by0 * 4: y0 - by0 * 4 + h, x0 - bx0 * 4: x0 - bx0 * 4 + w, :3]
    return a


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


_TO_LINEAR = np.where(np.arange(256) / 255.0 <= 0.04045, np.arange(256) / 255.0 / 12.92,
                      ((np.arange(256) / 255.0 + 0.055) / 1.055) ** 2.4).astype(np.float32)


def halve(rgb):
    """The next mipmap level down: 2 x 2 averaged in linear light (an odd last row or column is dropped)."""
    h, w = max(1, rgb.shape[0] // 2), max(1, rgb.shape[1] // 2)
    if rgb.shape[0] < 2:
        rgb = np.repeat(rgb, 2, axis=0)
    if rgb.shape[1] < 2:
        rgb = np.repeat(rgb, 2, axis=1)
    lin = _TO_LINEAR[rgb[:2 * h, :2 * w]]
    m = lin.reshape(h, 2, w, 2, 3).mean(axis=(1, 3))
    s = np.where(m <= 0.0031308, m * 12.92, 1.055 * np.power(m, 1 / 2.4) - 0.055)
    return np.clip(np.rint(s * 255.0), 0, 255).astype(np.uint8)


def convert_quarter(job):
    """(month, tile, q) -> the quarter's file; returns (name, seconds, error or None)."""
    month, tile, q = job
    out = quarter_path(month, tile, q)
    name = os.path.basename(out)
    t0 = time.time()
    if os.path.exists(out):
        return name, 0.0, None
    tmp = "%s.tmp%d" % (out, os.getpid())
    try:
        w, h, fmt, offs = read_levels(source_path(month, tile))
        if fmt != BC7_SRGB or w != h or w % 2:
            raise ValueError("unexpected tile %dx%d format %#x" % (w, h, fmt))
        mm = np.memmap(source_path(month, tile), dtype=np.uint8, mode="r")
        size = w // 2
        levels = size.bit_length()
        prev = None
        with open(tmp, "wb") as f:
            f.write(b"BM5\0" + struct.pack("<4I", size, size, levels, BC1_SRGB))
            for lv in range(levels):
                side = max(1, size >> lv)
                where = f.tell()
                f.write(struct.pack("<I", 0))
                if lv < DECODED_LEVELS and lv < len(offs):
                    full = max(1, w >> lv)
                    x0, y0 = (q % 2) * side, (q // 2) * side
                    keep = [] if lv == DECODED_LEVELS - 1 else None
                    for y in range(0, side, STRIP):
                        rgb = decode_bc7(mm, offs[lv][0], full, x0, y0 + y, side, min(STRIP, side - y))
                        f.write(encode_bc1(rgb))
                        if keep is not None:
                            keep.append(np.array(rgb))
                    if keep is not None:
                        prev = np.concatenate(keep)
                else:
                    prev = halve(prev)
                    f.write(encode_bc1(prev))
                end = f.tell()
                f.seek(where)
                f.write(struct.pack("<I", end - where - 4))
                f.seek(end)
        os.replace(tmp, out)
    except Exception as e:                    # noqa: one quarter's failure is reported and the others carry on
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return name, time.time() - t0, str(e)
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


def take_lock():
    """True if no other conversion is running (a lock left by a dead one is taken over)."""
    path = os.path.join(OUT, "converting.pid")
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


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--month", type=int, help="1-12 (default: every month with tiles)")
    ap.add_argument("--tiles", default=",".join(TILES), help="which, and in what order (default all eight)")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 4) // 4), help="quarters converted at once (default a quarter of the cores)")
    a = ap.parse_args()
    months = [a.month] if a.month else range(1, 13)
    jobs = [(m, t, q) for m in months for t in a.tiles.split(",") if os.path.exists(source_path(m, t)) for q in range(4)
            if not os.path.exists(quarter_path(m, t, q))]
    if not jobs:
        print("convert_bm500: nothing to convert", flush=True)
        return 0
    os.makedirs(OUT, exist_ok=True)
    need, free = len(jobs) * QUARTER_BYTES, shutil.disk_usage(OUT).free
    if free < need + 2 ** 30:
        print("convert_bm500: %.1f GB of disk needed and %.1f GB free; nothing converted" % (need / 1e9, free / 1e9), flush=True)
        return 1
    if not take_lock():
        print("convert_bm500: another conversion is already running", flush=True)
        return 0
    if hasattr(os, "nice"):
        os.nice(10)                           # a simulation may be flying beside this
    print("convert_bm500: %d quarter tile(s) to make, %.1f GB, %d at a time" % (len(jobs), need / 1e9, a.jobs), flush=True)
    t0, failed = time.time(), 0
    try:
        with multiprocessing.Pool(max(1, a.jobs)) as pool:
            for n, (name, secs, err) in enumerate(pool.imap_unordered(convert_quarter, jobs), 1):
                failed += err is not None
                print("convert_bm500: %d/%d %s %s" % (n, len(jobs), name, "FAILED: " + err if err else "in %.0f s" % secs), flush=True)
    finally:
        try:
            os.unlink(os.path.join(OUT, "converting.pid"))
        except OSError:
            pass
    print("convert_bm500: done in %.0f s%s" % (time.time() - t0, ", %d failed" % failed if failed else ""), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
