#!/usr/bin/env python3
"""Tests of flightwizard2.py's screens, offscreen: no simulation is started, and nothing under local/ is touched (a scratch FLIGHTWIZARD_LOCAL)."""
import argparse
import os
import sys
import tempfile
import unittest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
SCRATCH = tempfile.mkdtemp(prefix="fw2test-")
os.environ["FLIGHTWIZARD_LOCAL"] = SCRATCH
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt6 import QtWidgets  # noqa: E402
import flightwizard2 as W  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def wizard():
    return W.Wizard(argparse.Namespace(port_base=None, tapes_dir=None, no_save=True))


def pick_mission(w, mid):
    w.mission_group.button(next(i for i, (m, p, t) in enumerate(w.entries) if m["id"] == mid)).setChecked(True)


def pick_part(w, scn):
    w.part_group.button(w.part_ids.index(scn)).setChecked(True)


class Screens(unittest.TestCase):
    def test_first_screen(self):
        w = wizard()
        self.assertEqual(w.stack.currentIndex(), w.MISSION)
        self.assertFalse(w.bFinish.isEnabled(), "Finish needs a part flown before for the mission")
        self.assertFalse(w.bBack.isVisible() and w.isVisible())
        w.close()

    def test_part_statuses(self):
        w = wizard()
        pick_mission(w, "STS-117")
        w.on_next()
        st = {scn: (w.part_group.button(i).isEnabled(), "dark" if W.DARK in w.part_group.button(i).styleSheet() else
                    "light" if W.LIGHT in w.part_group.button(i).styleSheet() else "normal") for i, scn in enumerate(w.part_ids)}
        self.assertEqual(st["ato"], (True, "normal"), "STS-117 ATO was flown at two failure times")
        self.assertEqual(st["return"], (False, "light"), "STS-117 has no return coast")
        self.assertEqual(st["coast"], (True, "dark"))
        self.assertEqual(st["ecal"], (True, "normal"))
        w.close()
        w = wizard()
        pick_mission(w, "STS-134")
        w.on_next()
        b = w.part_group.button(w.part_ids.index("ecal"))
        self.assertTrue(b.isEnabled() and W.DARK not in b.styleSheet(), "STS-134's ECAL was flown at six fields")
        a = w.part_group.button(w.part_ids.index("ato"))
        self.assertTrue(a.isEnabled() and W.DARK not in a.styleSheet(), "STS-134's ATO was flown at three failure times")
        w.close()

    def test_new_part_defaults(self):
        w = wizard()
        pick_mission(w, "STS-134")
        w.on_next()
        for scn, station in (("launch", "fwd"), ("rendezvous", "both"), ("undock", "both")):
            pick_part(w, scn)
            w.on_next()
            if w.page == w.SUB:
                w.on_next()
            v = w.option_values()
            self.assertEqual((v["starcore"], v["stargain"], v["station"], v["ambience"], v["hold"]), (0.1, 0.7, station, True, True), scn)
            w.on_back()
            if w.page == w.SUB:
                w.on_back()
        w.close()

    def test_sub_screens(self):
        w = wizard()
        pick_mission(w, "STS-117")
        w.on_next()
        pick_part(w, "tal")
        w.on_next()
        self.assertEqual(w.page, w.SUB)
        self.assertEqual(w.sub_values, ["ZZA", "MRN", "BEN"])
        w.sub_group.button(1).setChecked(True)
        w.on_next()
        self.assertEqual(w.option_values()["site"], "MRN")
        self.assertNotIn("site", w.opt, "the site was chosen on its own screen")
        w.close()

    def test_manual_start(self):
        w = wizard()
        pick_mission(w, "STS-117")
        w.on_next()
        pick_part(w, "manual")
        w.on_next()
        self.assertEqual(w.page, w.SUB)
        self.assertIn("ST5-deorbit-prep-S117/sts134r-pre-ops301", w.sub_values)
        self.assertIn("ST6-prelaunch-S117/sts117-imu", w.sub_values)
        w.sub_group.button(w.sub_values.index("ST5-deorbit-prep-S117/sts134r-pre-ops301")).setChecked(True)
        w.on_next()
        self.assertEqual(w.sub, {"snapshot": "ST5-deorbit-prep-S117/sts134r-pre-ops301"})
        self.assertNotIn("snapshot", w.opt, "the snapshot was chosen on its own screen")
        w.on_back()
        scroll = w.pages[w.SUB].findChild(QtWidgets.QScrollArea)
        self.assertIsNotNone(scroll, "the snapshot list scrolls")
        self.assertTrue(w.bNext.isEnabled() or w.bBack.isEnabled())
        w.close()

    def test_rate_arrows(self):
        w = wizard()
        pick_mission(w, "STS-134")
        w.on_next()
        pick_part(w, "launch")
        w.on_next()
        r = w.opt["rate"][1]
        seen = []
        r.setValue(2.0)
        for _ in range(5):
            r.stepBy(-1)
            seen.append(round(r.value(), 3))
        self.assertEqual(seen, [1.5, 1.0, 0.5, 0.5, 0.5], "the down arrow stops at 0.5")
        self.assertFalse(r.stepEnabled() & W.QtWidgets.QAbstractSpinBox.StepEnabledFlag.StepDownEnabled)
        r.setValue(0.25)
        r.stepBy(-1)
        self.assertEqual(r.value(), 0.25, "a typed rate below 0.5 is left alone by the down arrow")
        r.stepBy(1)
        self.assertEqual(r.value(), 0.5)
        r.stepBy(1)
        self.assertEqual(r.value(), 1.0)
        r.setValue(0.0)
        self.assertEqual(r.value(), 0.001, "typing 0 gives the simulator's floor")
        w.close()

    def test_save_messages(self):
        w = wizard()
        pick_mission(w, "STS-134")
        w.scn_id = "launch"
        w.log_lines = ["first line", "second line"]
        w.state = "running"
        w.show_page(w.RUN)
        self.assertFalse(w.bSave.isVisibleTo(w), "no buttons while the simulation runs")
        w.state = "ended"
        w.show_page(w.RUN)
        self.assertTrue(w.bSave.isVisibleTo(w) and w.bClose.isVisibleTo(w), "Save beside Close at the end")
        path = os.path.join(SCRATCH, "messages.txt")
        real = QtWidgets.QFileDialog.getSaveFileName
        QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (path, ""))
        try:
            w.on_save()
        finally:
            QtWidgets.QFileDialog.getSaveFileName = real
        self.assertEqual(open(path).read(), "first line\nsecond line\n")
        w.close()

    def test_remembered_options(self):
        w = wizard()
        pick_mission(w, "STS-134")
        w.on_next()
        pick_part(w, "launch")
        w.on_next()
        w.opt["rate"][1].setValue(3.0)
        w.settings[W.settings_key("launch")] = {k: v for k, v in w.option_values().items() if k != "hold"}
        w.settings.setdefault("_gui", {"part": {}, "sub": {}})["part"]["STS-134/OI340700"] = "launch"
        w.close()
        sc = W.FW.SCENARIOS["launch"]
        self.assertEqual(W.initial_options(sc, "launch", w.settings)["rate"], 3.0)
        self.assertEqual(W.initial_options(sc, "launch", w.settings)["starcore"], 0.1, "remembered, not the distribution default")


if __name__ == "__main__":
    unittest.main()
