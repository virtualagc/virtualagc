#!/usr/bin/env python3
"""The 500 m Blue Marble converter: its BC1 encoder and mipmaps (decoded again with Pillow), a whole small tile, and the choice of month."""
import os
import struct
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "portview"))
import convert_bm500 as C


def decode(blocks, w, h):
    return np.asarray(Image.frombytes("RGBA", (w, h), blocks, "bcn", 1))[..., :3].astype(int)


class BC1Test(unittest.TestCase):
    def test_flat_colours_keep_their_colour(self):
        for colour in ((2, 5, 20), (10, 30, 60), (255, 255, 255), (0, 0, 0), (123, 77, 201), (4, 4, 4)):
            a = np.full((8, 8, 3), colour, np.uint8)
            self.assertLessEqual(np.abs(decode(C.encode_bc1(a), 8, 8) - a).max(), 2, colour)

    def test_ramps_both_ways(self):
        x = np.linspace(20, 220, 64).astype(np.uint8)
        a = np.zeros((16, 64, 3), np.uint8)
        a[..., 0], a[..., 1], a[..., 2] = x, 255 - x, x // 2            # red running against green
        self.assertLess(np.abs(decode(C.encode_bc1(a), 64, 16) - a).mean(), 4.0)

    def test_odd_sizes_and_halving(self):
        a = np.full((5, 5, 3), 90, np.uint8)
        self.assertEqual(len(C.encode_bc1(a)), 4 * 8)
        self.assertEqual(C.halve(a).shape, (2, 2, 3))
        self.assertEqual(C.halve(C.halve(C.halve(a))).shape, (1, 1, 3))
        self.assertTrue((C.halve(a) == 90).all())
        big = np.random.RandomState(1).randint(0, 256, (1200, 8, 3)).astype(np.uint8)          # more than one strip
        self.assertTrue((C.halve(big)[300:] == C.halve(big[600:])).all())


class LightsTest(unittest.TestCase):
    def test_a_grey_lights_tile_becomes_four_tinted_quarters(self):
        with tempfile.TemporaryDirectory() as d:
            keep = C.LIGHTS_RAW, C.LIGHTS_OUT
            C.LIGHTS_RAW, C.LIGHTS_OUT = d, d
            try:
                a = np.zeros((64, 64), np.uint8)
                greys = (200, 80, 40, 0)                                  # NW, NE, SW, SE
                for q, g in enumerate(greys):
                    a[32 * (q // 2): 32 * (q // 2) + 32, 32 * (q % 2): 32 * (q % 2) + 32] = g
                Image.fromarray(a).save(C.source_path(0, "C2"), quality=100)
                self.assertIsNone(C.convert_tile((0, "C2"))[2])
                self.assertTrue(C.tile_converted(0, "C2"))
                self.assertEqual(os.path.basename(C.quarter_path(0, "C2", 3)), "nl500_C23.bm5")
                for q, g in enumerate(greys):
                    with open(C.quarter_path(0, "C2", q), "rb") as f:
                        data = f.read()
                    w, h, levels, fmt = struct.unpack("<4I", data[4:20])
                    self.assertEqual((w, h, fmt), (32, 32, C.BC1_SRGB))
                    n = struct.unpack("<I", data[20:24])[0]
                    px = decode(data[24:24 + n], 32, 32)[16, 16]
                    want = np.clip(np.rint(g * C.LIGHTS_TINT), 0, 255)
                    self.assertLessEqual(np.abs(px - want).max(), 3, (q, px, want))
                    if g >= 80:
                        self.assertGreater(px[0], px[1])                   # warm: red over green over blue
                        self.assertGreater(px[1], px[2])
            finally:
                C.LIGHTS_RAW, C.LIGHTS_OUT = keep


class TileTest(unittest.TestCase):
    def test_a_tile_becomes_four_quarters_in_the_right_places(self):
        with tempfile.TemporaryDirectory() as d:
            keep = C.RAW, C.OUT
            C.RAW, C.OUT = d, d
            try:
                a = np.zeros((64, 64, 3), np.uint8)
                colours = ((200, 40, 40), (40, 200, 40), (40, 40, 200), (200, 200, 40))        # NW, NE, SW, SE
                for q, c in enumerate(colours):
                    a[32 * (q // 2): 32 * (q // 2) + 32, 32 * (q % 2): 32 * (q % 2) + 32] = c
                Image.fromarray(a).save(C.source_path(5, "B1"), quality=100, subsampling=0)
                self.assertEqual(C.months_available(), [])
                self.assertIsNone(C.convert_tile((5, "B1"))[2])
                self.assertTrue(C.tile_converted(5, "B1"))
                for q, c in enumerate(colours):
                    with open(C.quarter_path(5, "B1", q), "rb") as f:
                        data = f.read()
                    w, h, levels, fmt = struct.unpack("<4I", data[4:20])
                    self.assertEqual((w, h, levels, fmt), (32, 32, 6, C.BC1_SRGB))
                    n = struct.unpack("<I", data[20:24])[0]
                    self.assertEqual(n, 8 * 8 * 8)
                    self.assertLessEqual(np.abs(decode(data[24:24 + n], 32, 32)[4:28, 4:28] - np.array(c)).max(), 6)
            finally:
                C.RAW, C.OUT = keep


class MonthTest(unittest.TestCase):
    def test_closest_month(self):
        self.assertIsNone(C.closest_month(5, []))
        self.assertEqual(C.closest_month(5, [1, 7, 11]), 7)
        self.assertEqual(C.closest_month(1, [11, 5]), 11)            # round the year
        self.assertEqual(C.closest_month(5, [4, 6]), 4)              # equally near: the earlier
        self.assertEqual(C.closest_month(1, [12, 2]), 12)


if __name__ == "__main__":
    unittest.main()
