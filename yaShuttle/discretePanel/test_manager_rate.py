#!/usr/bin/env python3
"""The Manager's achieved-rate meter."""
import unittest

from manager import RateMeter


class RateMeterTest(unittest.TestCase):
    def feed(self, m, w, t, rate, seconds):
        for i in range(1, int(seconds * 2) + 1):
            m.add(w + i * 0.5, t + i * 0.5 * rate)
        return w + int(seconds * 2) * 0.5, t + int(seconds * 2) * 0.5 * rate

    def test_rate_follows_the_last_few_seconds(self):
        m = RateMeter()
        self.assertIsNone(m.rate(0))
        w, t = self.feed(m, 0, 100, 4.3, 10)
        self.assertAlmostEqual(m.rate(w), 4.3)
        w, t = self.feed(m, w, t, 1.0, 5)
        self.assertAlmostEqual(m.rate(w), 1.0)

    def test_stopped_and_restored(self):
        m = RateMeter()
        w, t = self.feed(m, 0, 5000, 3.0, 5)
        self.assertEqual(m.rate(w + 5), 0.0)             # nothing arriving: held
        m.add(w + 6, 100.0)                              # restored to an earlier time
        self.assertIsNone(m.rate(w + 6))
        w, t = self.feed(m, w + 6, 100.0, 2.0, 4)
        self.assertAlmostEqual(m.rate(w), 2.0)


if __name__ == "__main__":
    unittest.main()
