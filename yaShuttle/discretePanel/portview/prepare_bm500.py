#!/usr/bin/env python3
"""Prepare NASA's 500 m Blue Marble Next Generation for portview's optional fine Earth layer (a MAINTAINER step, like fetch_assets.py).

    prepare_bm500.py --month 1 [--tiles A1,B1,...] [--download] [--keep]

The Blue Marble NG is published in eight tiles per month, each 21600 x 21600 pixels (A1 B1 C1 D1 across the northern hemisphere from 180W, A2 B2 C2
D2 across the southern).  Each is read from cache/bm500/raw/ (--download fetches it there from NASA first), compressed to BC7 (BPTC) with its whole
mipmap chain by the GL driver, and written to cache/bm500/bm5/bm500_MM_T.bm5 for portview to stream in near the Orbiter's ground track.  portview
without these files (or without GL_ARB_texture_compression_bptc, or with too little video memory) uses the ordinary 16384 x 8192 map, as it always has.

The driver does the compression, so this needs a GL context on a GPU whose driver compresses BPTC on upload (NVIDIA's does; Mesa's software
renderer does not).  Run it with a display: DISPLAY=:0 ./prepare_bm500.py --month 1.

File format (.bm5): b"BM5\\0", uint32 width, height, levels, internal format (0x8E8D); then, per level from 0, uint32 byte count and the blocks.
"""
import argparse
import ctypes
import os
import struct
import subprocess
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache", "bm500")
RAW = os.path.join(CACHE, "raw")
OUT = os.path.join(CACHE, "bm5")
TILES = ("A1", "B1", "C1", "D1", "A2", "B2", "C2", "D2")
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
URL = ("https://assets.science.nasa.gov/content/dam/science/esd/eo/images/bmng/bmng-base/%s/world.2004%02d.3x21600x21600.%s.jpg")
BPTC_SRGB = 0x8E8D


def raw_path(month, tile):
    return os.path.join(RAW, "world.2004%02d.3x21600x21600.%s.jpg" % (month, tile))


def bm5_path(month, tile):
    return os.path.join(OUT, "bm500_%02d_%s.bm5" % (month, tile))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--month", type=int, required=True)
    ap.add_argument("--tiles", default=",".join(TILES))
    ap.add_argument("--download", action="store_true", help="fetch a missing tile from NASA first")
    ap.add_argument("--keep", action="store_true", help="keep the JPEG tile after it is converted (default: keep; --delete-raw removes it)")
    ap.add_argument("--delete-raw", action="store_true")
    args = ap.parse_args()
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    from PyQt6 import QtGui
    from OpenGL import GL
    from OpenGL.raw.GL.VERSION.GL_1_3 import glGetCompressedTexImage as _raw_get_
    global _raw_get
    _raw_get = _raw_get_                       # PyOpenGL's wrapper of it corrupted the heap on a big texture
    app = QtGui.QGuiApplication(sys.argv[:1])
    fmt = QtGui.QSurfaceFormat()
    fmt.setVersion(4, 1)
    fmt.setProfile(QtGui.QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    ctx = QtGui.QOpenGLContext()
    ctx.setFormat(fmt)
    if not ctx.create():
        sys.exit("prepare_bm500: no GL context")
    surf = QtGui.QOffscreenSurface()
    surf.setFormat(fmt)
    surf.create()
    ctx.makeCurrent(surf)
    print("GL:", GL.glGetString(GL.GL_RENDERER).decode(), GL.glGetString(GL.GL_VERSION).decode())
    exts = {GL.glGetStringi(GL.GL_EXTENSIONS, i).decode() for i in range(GL.glGetIntegerv(GL.GL_NUM_EXTENSIONS))}
    if "GL_ARB_texture_compression_bptc" not in exts:
        sys.exit("prepare_bm500: this GL driver has no BPTC (BC7) compression")
    os.makedirs(RAW, exist_ok=True)
    os.makedirs(OUT, exist_ok=True)
    for tile in args.tiles.split(","):
        out = bm5_path(args.month, tile)
        if os.path.exists(out):
            print(tile, "already prepared")
            continue
        src = raw_path(args.month, tile)
        if not os.path.exists(src):
            if not args.download:
                sys.exit("prepare_bm500: %s is missing (--download fetches it)" % src)
            subprocess.check_call(["curl", "-s", "-f", "-L", "-o", src, URL % (MONTHS[args.month - 1], args.month, tile)])
        t0 = time.time()
        img = np.ascontiguousarray(np.asarray(Image.open(src).convert("RGB")))
        h, w, _ = img.shape
        print(tile, "decoded %dx%d in %.0f s" % (w, h, time.time() - t0))
        tid = GL.glGenTextures(1)
        GL.glBindTexture(GL.GL_TEXTURE_2D, tid)
        GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
        t0 = time.time()
        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, BPTC_SRGB, w, h, 0, GL.GL_RGB, GL.GL_UNSIGNED_BYTE, img)
        del img
        GL.glGenerateMipmap(GL.GL_TEXTURE_2D)
        GL.glFinish()
        levels = int(np.floor(np.log2(max(w, h)))) + 1
        print(tile, "compressed with %d levels in %.0f s" % (levels, time.time() - t0))
        tmp = out + ".part"
        with open(tmp, "wb") as f:
            f.write(b"BM5\0" + struct.pack("<4I", w, h, levels, BPTC_SRGB))
            for lv in range(levels):
                if not GL.glGetTexLevelParameteriv(GL.GL_TEXTURE_2D, lv, GL.GL_TEXTURE_COMPRESSED):
                    sys.exit("prepare_bm500: level %d did not stay compressed" % lv)
                lw, lh = max(1, w >> lv), max(1, h >> lv)
                n = ((lw + 3) // 4) * ((lh + 3) // 4) * 16                   # BC7: 16 bytes a 4 x 4 block (the driver's own figure for it has been wrong)
                q = GL.glGetTexLevelParameteriv(GL.GL_TEXTURE_2D, lv, GL.GL_TEXTURE_COMPRESSED_IMAGE_SIZE)
                if q != n:
                    print("  level %d: the driver says %d bytes, %d computed" % (lv, q, n))
                buf = np.zeros(n + 65536, np.uint8)         # the driver writes whole blocks: a margin for the 1 x 1 levels
                _raw_get(GL.GL_TEXTURE_2D, lv, buf.ctypes.data_as(ctypes.c_void_p))
                b = buf[:n].tobytes()
                assert len(b) == n, (lv, len(b), n)
                f.write(struct.pack("<I", n))
                f.write(b)
        os.replace(tmp, out)
        GL.glDeleteTextures([tid])
        print(tile, "->", out, "%.0f MB" % (os.path.getsize(out) / 1e6))
        if args.delete_raw:
            os.remove(src)


if __name__ == "__main__":
    main()
