"""Tests of the throttle lever's arithmetic and device path (sbtc.py), with a fake joystick: no hardware, no window."""
import json
import os
import sys
import tempfile
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sbtc  # noqa: E402


class FakeJs:
    def __init__(self):
        self.axes, self.buttons = [0.0, 0.0, 0.0], [0, 0, 0]

    def get_axis(self, i):
        return self.axes[i]

    def get_button(self, b):
        return self.buttons[b]


def profile(closed, open_, axis=1, button=2):
    return {"controls": {"lever_closed": {"axis": axis, "value": closed}, "lever_open": {"axis": axis, "value": open_},
                         "takeover": {"button": button}}}


class LeverFraction(unittest.TestCase):
    def test_either_orientation(self):
        for closed, open_ in ((-1.0, 1.0), (1.0, -1.0), (0.0, 1.0), (1.0, 0.0), (-0.9, 0.8)):
            self.assertAlmostEqual(sbtc.lever_fraction(closed, closed, open_), 0.0)
            self.assertAlmostEqual(sbtc.lever_fraction(open_, closed, open_), 1.0)
            self.assertAlmostEqual(sbtc.lever_fraction((closed + open_) / 2, closed, open_), 0.5)

    def test_clamped_and_degenerate(self):
        self.assertEqual(sbtc.lever_fraction(2.0, -1.0, 1.0), 1.0)
        self.assertEqual(sbtc.lever_fraction(-2.0, -1.0, 1.0), 0.0)
        self.assertEqual(sbtc.lever_fraction(0.3, 0.5, 0.5), 0.0)

    def test_pass_counts_follow(self):
        # a full lever is the 98.6 deg PASS limit: the same arithmetic the slider uses
        self.assertEqual(sbtc.counts_for(sbtc.lever_fraction(1.0, -1.0, 1.0)), sbtc.counts_for(1.0))


class Profile(unittest.TestCase):
    def write(self, d):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump(d, f)
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_good(self):
        self.assertIsNotNone(sbtc.load_throttle_profile(self.write(profile(-1.0, 1.0))))

    def test_two_axes_refused(self):
        p = profile(-1.0, 1.0)
        p["controls"]["lever_open"]["axis"] = 2
        self.assertIsNone(sbtc.load_throttle_profile(self.write(p)))

    def test_missing_end_refused(self):
        p = profile(-1.0, 1.0)
        p["controls"]["lever_open"]["value"] = None
        self.assertIsNone(sbtc.load_throttle_profile(self.write(p)))

    def test_no_file(self):
        self.assertIsNone(sbtc.load_throttle_profile("/nonexistent/throttle.json"))


class Device(unittest.TestCase):
    def setUp(self):
        import pygame
        pygame.init()
        self.js, self.sb = FakeJs(), sbtc.Sbtc("lh")
        self.dev = sbtc.ThrottleDevice(self.js, profile(1.0, -1.0))      # closed reads +1: a reversed device

    def test_first_poll_does_not_jump_the_lever(self):
        self.sb.lever = 0.3
        self.js.axes[1] = -1.0
        self.dev.poll(self.sb)
        self.assertEqual(self.sb.lever, 0.3)

    def test_moving_sets_the_lever(self):
        self.js.axes[1] = 1.0
        self.dev.poll(self.sb)
        self.js.axes[1] = 0.0
        self.dev.poll(self.sb)
        self.assertAlmostEqual(self.sb.lever, 0.5)
        self.js.axes[1] = -1.0
        self.dev.poll(self.sb)
        self.assertAlmostEqual(self.sb.lever, 1.0)

    def test_noise_does_not_override_the_window(self):
        self.js.axes[1] = 1.0
        self.dev.poll(self.sb)
        self.sb.lever = 0.7                  # set by the mouse
        self.js.axes[1] = 0.999
        self.dev.poll(self.sb)
        self.assertEqual(self.sb.lever, 0.7)

    def test_takeover_button(self):
        self.js.buttons[2] = 1
        self.dev.poll(self.sb)
        self.assertTrue(self.sb.takeover())
        self.js.buttons[2] = 0
        self.dev.poll(self.sb)
        self.assertFalse(self.sb.takeover())


if __name__ == "__main__":
    unittest.main()
