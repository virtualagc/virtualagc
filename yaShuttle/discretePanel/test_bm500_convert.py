#!/usr/bin/env python3
"""The 500 m Blue Marble converter's BC1 encoder and mipmap step, decoded again with Pillow."""
import os
import sys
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


if __name__ == "__main__":
    unittest.main()
