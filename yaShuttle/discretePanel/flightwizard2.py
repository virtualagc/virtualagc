#!/usr/bin/env python3
"""FLIGHT WIZARD 2: flightwizard.py as one window of screens, each replacing the one before.

    python3 flightwizard2.py [--port-base N] [--tapes-dir DIR] [--no-save]

THE SCREENS, in order (Cancel quits; Back returns to the screen before; Finish runs with the choices the remaining screens would have):
  1  the mission (radio buttons; the one of the last run is the default)
  2  the part of the flight (radio buttons; the one last flown for that mission is the default).  Every part is listed:
         black       it has been flown here
         dark gray   it should work but has not been vetted (the radio button is enabled)
         light gray  it cannot be flown: the mission's flight had no such part, or it has not been worked out (disabled)
  3  (TAL, ECAL, the pre-rendezvous coast, and any part with later starts) the site or the milestone
  4  the options (each editable on its own), remembered for the mission and the part, as flightwizard.py remembers them (the same
     local/wizard-settings.json); a part never flown before starts with star core 0.1, star gain 0.7, the forward station (both for the
     rendezvous and the undocking, which look aft) and the environmental audio on
  5  the simulation coming up: its messages scroll by, no splash is shown, and Run (the hold flightwizard.py ends with Enter) is
     enabled when every window is up and nothing is moving yet
  6  the simulation running: its messages, and no buttons (the Manager has the controls)

It reuses flightwizard.py (the missions, the volumes, the snapshots, the command it builds); nothing is duplicated but the questions.
Needs PyQt6, which portview needs anyway.  The password of an encrypted volume is asked for in a dialog and never written anywhere.
"""
import argparse
import contextlib
import os
import re
import subprocess
import sys
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

try:
    from PyQt6 import QtCore, QtGui, QtWidgets
    from PyQt6.QtCore import Qt
except ImportError:
    sys.exit("flightwizard2: PyQt6 is needed (pip install PyQt6); it is what portview.py uses too")

import flightwizard as FW  # noqa: E402
import wizard_missions as WM  # noqa: E402
import crewscript  # noqa: E402

# ---------------------------------------------------------------- the parts of a flight
# (scenario id in flightwizard.py or None, the name shown).  The pre-rendezvous coast is flightwizard.py's `coast`, the post-rendezvous
# coast its `return`.  ATO is STS-134's only so far (2026-12-27); STS-81 and STS-117 have none yet.
PARTS = [("ipl", "IPL"),
         ("prelaunch", "Prelaunch"),
         ("launch", "Launch / Ascent"),
         ("ato", "ATO (abort to orbit)"),
         ("rtls", "RTLS (return to launch site)"),
         ("tal", "TAL (transoceanic abort landing)"),
         ("ecal", "ECAL (East Coast abort landing)"),
         ("coast", "Pre-rendezvous coast"),
         ("rendezvous", "Rendezvous / docking"),
         ("undock", "Undocking"),
         ("return", "Post-rendezvous coast"),
         ("landing", "Deorbit / entry / landing"),
         ("manual", "Start only (no scripted actions)")]

# WHAT HAS BEEN FLOWN (the programmer's judgement, to be edited here as parts are vetted): for each mission the scenarios that were flown
# through to their end, at the volume and snapshot set shipped.  A scenario the mission's combination offers that is not listed is shown
# dark gray; one it does not offer, light gray and disabled.
VETTED = {
    "STS-134": {"ipl", "prelaunch", "launch", "rtls", "tal", "ato", "ecal", "rendezvous", "undock", "return", "landing"},
    "STS-81": {"ipl", "prelaunch", "launch", "tal", "ato", "rendezvous", "undock", "return", "landing"},
    "STS-117": {"ipl", "prelaunch", "launch", "rtls", "tal", "ato", "ecal", "rendezvous", "undock", "landing", "manual"},
}
PROXIMITY = ("rendezvous", "undock")        # the parts that look aft: the crew station defaults to both for them
TAL_SITES = [("ZZA", "Zaragoza, Spain"), ("MRN", "Moron, Spain"), ("BEN", "Ben Guerir, Morocco"), ("FMI", "Istres, France")]
VIEWS = ("front", "up", "left", "right", "aft", "cctv", "rpop")
NEW_DEFAULTS = {"starcore": 0.1, "stargain": 0.7, "ambience": True}      # for a part never flown (the station: see option_values)
DARK, LIGHT = "#555555", "#b4b4b4"


def part_status(mission_id, scn_id):
    """'ok', 'unvetted' or 'impossible' for SCN_ID of the mission now selected (flightwizard's SCENARIOS)."""
    if scn_id not in FW.SCENARIOS or scn_id not in FW.ORDER:
        return "impossible"
    return "ok" if scn_id in VETTED.get(mission_id, ()) else "unvetted"


def settings_key(scn_id):
    return FW.COMBO.get("settings_prefix", "") + scn_id


def gui_state(settings):
    return settings.setdefault("_gui", {"part": {}, "sub": {}})


def initial_options(sc, scn_id, settings):
    """The options of SCN_ID for the combination now selected: the remembered ones, or for a part never flown the distribution defaults
    with the owner's changes (star core and gain, the station, the audio)."""
    dflt = FW.defaults_for(sc)
    mine = dict(dflt)
    saved = settings.get(settings_key(scn_id))
    if saved is not None:
        mine.update({k: v for k, v in saved.items() if k in dflt})
    else:
        for k, v in NEW_DEFAULTS.items():
            if k in mine:
                mine[k] = v
        if "station" in mine:
            mine["station"] = "both" if scn_id in PROXIMITY else "fwd"
    if mine.get("station") == "all":
        mine["station"] = "both"
    if mine.get("pilot") in FW.PILOT_OLD_NAMES:
        mine["pilot"] = FW.PILOT_OLD_NAMES[mine["pilot"]]
    return mine


def relative(path):
    """PATH as the wizard stores it: relative to this folder when it is inside it."""
    path = os.path.abspath(os.path.expanduser(path))
    rel = os.path.relpath(path, HERE)
    return path if rel.startswith("..") or os.path.isabs(rel) else rel


def monospace():
    return QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)


class RateSpinBox(QtWidgets.QDoubleSpinBox):
    """The simulation rate: steps of 0.5 by the arrows, which never go below 0.5 (so never to the 0.001 floor and a run of 0.501, 1.001, ...);
    a smaller rate may still be typed, down to 0.001 (the simulator refuses 0), and the up arrow takes it to 0.5."""
    STEP = 0.5

    def stepBy(self, steps):
        v = self.value()
        if steps < 0:
            if v > self.STEP:
                self.setValue(max(v + steps * self.STEP, self.STEP))
        else:
            self.setValue(self.STEP if v < self.STEP else v + steps * self.STEP)

    def stepEnabled(self):
        flags = QtWidgets.QAbstractSpinBox.StepEnabledFlag.StepUpEnabled
        if self.value() > self.STEP:
            flags |= QtWidgets.QAbstractSpinBox.StepEnabledFlag.StepDownEnabled
        return flags


class LogStream(object):
    """A file-like object for sys.stdout in the worker thread: whole lines go to the log by a signal."""

    def __init__(self, emit):
        self.emit, self.buf = emit, ""

    def write(self, s):
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self.emit(line)
        return len(s)

    def flush(self):
        pass


class Wizard(QtWidgets.QMainWindow):
    log_line = QtCore.pyqtSignal(str)
    held = QtCore.pyqtSignal()
    running = QtCore.pyqtSignal()
    ended = QtCore.pyqtSignal(int)
    failed = QtCore.pyqtSignal()
    stopped = QtCore.pyqtSignal()
    password_needed = QtCore.pyqtSignal(str)

    MISSION, PART, SUB, OPTIONS, RUN = range(5)

    def __init__(self, args):
        super().__init__()
        self.args = args
        self.settings = FW.load_settings()
        self.entries = WM.entries()
        self.entry = None                   # (mission, pass id, text)
        self.scn_id = None
        self.sub = {}
        self.opt = {}
        self.proc = None
        self.worker = None
        self.base = None
        self.helpers = []
        self.cancel = False
        self.after_stop = None
        self.state = "idle"
        self.page = -1
        self.pw_event, self.pw_answer = threading.Event(), None
        self.setWindowTitle("Flight Wizard")
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        outer = QtWidgets.QVBoxLayout(central)
        self.stack = QtWidgets.QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.pages = [QtWidgets.QWidget() for _ in range(5)]
        for p in self.pages:
            self.stack.addWidget(p)
        bar = QtWidgets.QHBoxLayout()
        self.bCancel, self.bBack, self.bNext, self.bFinish, self.bRun = (QtWidgets.QPushButton(t) for t in
                                                                         ("Cancel", "Back", "Next", "Finish", "Run"))
        self.bClose = QtWidgets.QPushButton("Close")
        self.bSave = QtWidgets.QPushButton("Save")
        self.bSave.setToolTip("Save the text of the messages in a file")
        self.log_lines = []                          # every message, whole: the box keeps only the last 50,000 lines
        bar.addWidget(self.bCancel)
        bar.addStretch(1)
        for b in (self.bBack, self.bNext, self.bFinish, self.bRun, self.bSave, self.bClose):
            bar.addWidget(b)
        outer.addLayout(bar)
        self.bCancel.clicked.connect(self.on_cancel)
        self.bBack.clicked.connect(self.on_back)
        self.bNext.clicked.connect(self.on_next)
        self.bFinish.clicked.connect(self.on_finish)
        self.bRun.clicked.connect(self.on_run)
        self.bClose.clicked.connect(self.close)
        self.bSave.clicked.connect(self.on_save)
        self.log_line.connect(self.add_log)
        self.held.connect(self.on_held)
        self.running.connect(self.on_running)
        self.ended.connect(self.on_ended)
        self.failed.connect(self.on_failed)
        self.stopped.connect(self.on_stopped)
        self.password_needed.connect(self.ask_password)
        import getpass
        getpass.getpass = self.worker_password          # flightwizard.py asks for passwords with getpass: ask in a dialog
        self.build_mission_page()
        self.show_page(self.MISSION)
        self.resize(940, 720)

    # ------------------------------------------------------------ navigation
    def show_page(self, n):
        self.stack.setCurrentIndex(n)
        self.page = n
        bring = n == self.RUN and self.state in ("bringup", "held", "failed")
        self.bCancel.setVisible(n != self.RUN or bring)
        self.bBack.setVisible(n != self.MISSION and (n != self.RUN or bring))
        self.bNext.setVisible(n in (self.MISSION, self.PART, self.SUB))
        self.bFinish.setVisible(n in (self.MISSION, self.PART, self.SUB, self.OPTIONS))
        self.bRun.setVisible(bring and self.state != "failed")
        self.bRun.setEnabled(self.state == "held")
        self.bClose.setVisible(n == self.RUN and self.state == "ended")
        self.bSave.setVisible(n == self.RUN and self.state in ("ended", "failed"))
        if n == self.OPTIONS:
            self.bNext.setVisible(False)
        self.bFinish.setEnabled(True)
        if n == self.MISSION:
            self.refresh_finish()

    def on_save(self):
        """Save the text of the messages (all of them, not just what the box still holds) in a file the user names."""
        start = os.path.join(getattr(self, "save_dir", None) or os.path.join(FW.LOCAL, "runs"),
                             "%s-%s-messages-%s.txt" % (FW.MISSION["id"].lower().replace("-", ""), self.scn_id, time.strftime("%Y%m%d-%H%M%S")))
        path, _f = QtWidgets.QFileDialog.getSaveFileName(self, "Save the messages", start, "Text files (*.txt);;All files (*)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("\n".join(self.log_lines) + "\n")
        except OSError as e:
            QtWidgets.QMessageBox.warning(self, "Save the messages", "Cannot save %s: %s" % (path, e))
            return
        self.save_dir = os.path.dirname(path)

    def on_cancel(self):
        self.close()

    def on_back(self):
        if self.page == self.RUN:
            self.after_stop = "back"
            self.stop_run()
            return
        if self.page == self.OPTIONS:
            self.show_page(self.SUB if self.sub_kind() else self.PART)
        elif self.page == self.SUB:
            self.show_page(self.PART)
        elif self.page == self.PART:
            self.show_page(self.MISSION)

    def on_next(self):
        if self.page == self.MISSION:
            self.pick_mission()
            self.build_part_page()
            self.show_page(self.PART)
        elif self.page == self.PART:
            self.pick_part()
            if self.sub_kind():
                self.build_sub_page()
                self.show_page(self.SUB)
            else:
                self.build_options_page()
                self.show_page(self.OPTIONS)
        elif self.page == self.SUB:
            self.pick_sub()
            self.build_options_page()
            self.show_page(self.OPTIONS)

    def on_finish(self):
        """Run with what this screen shows and what the screens after it would have started with."""
        if self.page == self.MISSION:
            self.pick_mission()
            part = self.last_part()
            if not part:
                return
            self.build_part_page(preselect=part)
        if self.page in (self.MISSION, self.PART):
            self.pick_part()
            if self.sub_kind():
                self.build_sub_page()
                self.pick_sub()
        elif self.page == self.SUB:
            self.pick_sub()
        if self.page != self.OPTIONS:
            self.build_options_page()
        if self.collect_ok():
            self.start_run()

    # ------------------------------------------------------------ 1: the mission
    def build_mission_page(self):
        lay = QtWidgets.QVBoxLayout(self.pages[self.MISSION])
        lay.addWidget(self.heading("Which mission is being simulated?"))
        self.mission_group = QtWidgets.QButtonGroup(self)
        last_m, last_p = self.settings.get("_mission"), self.settings.get("_pass")
        chosen = None
        for i, (m, pid, text) in enumerate(self.entries):
            rb = QtWidgets.QRadioButton(text + ("" if m["combos"] else "   (not available yet)"))
            rb.setEnabled(bool(m["combos"]))
            self.mission_group.addButton(rb, i)
            lay.addWidget(rb)
            if m["combos"] and (chosen is None or (m["id"] == last_m and pid in (last_p, None))):
                chosen = i
        if chosen is not None:
            self.mission_group.button(chosen).setChecked(True)
        self.mission_group.idToggled.connect(lambda *_: self.refresh_finish())
        lay.addStretch(1)

    def heading(self, text):
        label = QtWidgets.QLabel(text)
        f = label.font()
        f.setBold(True)
        if f.pointSizeF() > 0:
            f.setPointSizeF(f.pointSizeF() * 1.25)
        label.setFont(f)
        return label

    def refresh_finish(self):
        if self.page != self.MISSION:
            return
        self.pick_mission()
        ok = self.last_part() is not None
        self.bFinish.setEnabled(ok)
        self.bFinish.setToolTip("" if ok else "Nothing has been flown for this mission yet: choose the part with Next.")

    def pick_mission(self):
        i = self.mission_group.checkedId()
        self.entry = self.entries[i]
        FW.use_combo(self.entry[0], self.combo())

    def combo(self):
        m, pid, _ = self.entry
        ctl = WM.controls_for(m, pid or WM.passes(m)[0][0])
        return WM.combo(m, pid or WM.passes(m)[0][0], ctl[0][0])

    def last_part(self):
        k = self.entry[0]["id"] + "/" + (self.entry[1] or "")
        p = gui_state(self.settings)["part"].get(k)
        return p if p in FW.SCENARIOS else None

    # ------------------------------------------------------------ 2: the part of the flight
    def build_part_page(self, preselect=None):
        page = self.pages[self.PART]
        if page.layout() is not None:
            QtWidgets.QWidget().setLayout(page.layout())            # drop the old layout and its widgets
        lay = QtWidgets.QVBoxLayout(page)
        m = self.entry[0]
        lay.addWidget(self.heading("%s: which part of the flight?" % m["id"]))
        self.part_group = QtWidgets.QButtonGroup(self)
        self.part_ids = []
        want = preselect or self.last_part()
        first_ok = None
        for scn, name in PARTS:
            st = part_status(m["id"], scn)
            rb = QtWidgets.QRadioButton(name)
            rb.setEnabled(st != "impossible")
            if st == "unvetted":
                rb.setStyleSheet("QRadioButton { color: %s; }" % DARK)
                rb.setToolTip("Should work, but has not been vetted.")
            elif st == "impossible":
                rb.setStyleSheet("QRadioButton { color: %s; }" % LIGHT)
                rb.setToolTip("Not available for %s: %s." % (m["id"], "its flight had no such part, or it is not set up"))
            self.part_group.addButton(rb, len(self.part_ids))
            self.part_ids.append(scn)
            lay.addWidget(rb)
            if st != "impossible" and first_ok is None:
                first_ok = rb
            if scn == want and st != "impossible":
                rb.setChecked(True)
        if self.part_group.checkedId() < 0 and first_ok is not None:
            first_ok.setChecked(True)
        self.part_text = QtWidgets.QLabel()
        self.part_text.setWordWrap(True)
        self.part_text.setMinimumHeight(70)
        lay.addSpacing(8)
        lay.addWidget(self.part_text)
        legend = QtWidgets.QLabel('<span style="color:%s">dark gray: should work, not vetted</span> &nbsp; '
                                  '<span style="color:%s">light gray: cannot be flown</span>' % (DARK, LIGHT))
        lay.addWidget(legend)
        lay.addStretch(1)
        self.part_group.idToggled.connect(lambda *_: self.describe_part())
        self.describe_part()

    def describe_part(self):
        i = self.part_group.checkedId()
        if i < 0:
            self.part_text.setText("")
            return
        sc = FW.SCENARIOS.get(self.part_ids[i])
        if sc is None:
            self.part_text.setText("")
            return
        self.part_text.setText("%s\n%s" % (sc["title"], sc.get("note", "")))

    def pick_part(self):
        self.scn_id = self.part_ids[self.part_group.checkedId()]
        self.sub = {}

    # ------------------------------------------------------------ 3: the site or milestone
    def sub_kind(self):
        if self.scn_id in ("tal", "ecal"):
            return "site"
        if self.scn_id == "coast":
            return "milestone"
        if self.scn_id == "manual":
            return "snapshot"
        if self.scn_id in FW.STARTS and len(self.offered_starts()) > 1:
            return "start"
        return None

    def offered_starts(self):
        try:
            have = {r["name"] for r in FW.snapshot_rows()}
        except SystemExit:
            return []
        return [x for x in FW.STARTS.get(self.scn_id, []) if x[2] in have]

    def orbit_milestones(self):
        """[(label, when)]: the snapshots on orbit before the rendezvous starts (the coast begins at one of them, at the time it names)."""
        try:
            rows = FW.snapshot_rows()
        except SystemExit:
            return []
        stop = None
        if FW.STARTS.get("rendezvous"):
            stop = next((r for r in rows if r["name"] == FW.STARTS["rendezvous"][0][2]), None)
        limit = FW.row_seconds(stop, True) if stop else None
        out = []
        for r in rows:
            if r["set"].startswith(("IPL", "ST6")):
                continue
            s = FW.row_seconds(r, True)
            if s is None or (limit is not None and s > limit):
                continue
            out.append((s, "%s   (MET %s, GMT %s)" % (r["name"], r.get("met"), r.get("gmt")), "M" + r["met"]))
        return [(label, when) for _, label, when in sorted(out)]

    def build_sub_page(self):
        page = self.pages[self.SUB]
        if page.layout() is not None:
            QtWidgets.QWidget().setLayout(page.layout())
        outer = QtWidgets.QVBoxLayout(page)         # the choices scroll: a long list (the snapshots) must not push the buttons off the screen
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QtWidgets.QWidget()
        scroll.setWidget(inner)
        outer.addWidget(scroll, 1)
        lay = QtWidgets.QVBoxLayout(inner)
        sc = FW.SCENARIOS[self.scn_id]
        kind = self.sub_kind()
        skey = settings_key(self.scn_id)
        saved = gui_state(self.settings)["sub"].get(self.entry[0]["id"] + "/" + skey, {})
        mine = initial_options(sc, self.scn_id, self.settings)
        self.sub_group = QtWidgets.QButtonGroup(self)
        self.sub_values = []
        if kind == "site":
            ch = FW.site_choices(sc) or TAL_SITES
            lay.addWidget(self.heading("%s landing site" % ("TAL" if self.scn_id == "tal" else "East Coast")))
            want = saved.get("site") or mine.get("site") or sc.get("site_default")
            for code, name in ch:
                self.add_sub_radio(lay, "%s   %s" % (code, name), code, code == want)
        elif kind == "snapshot":
            lay.addWidget(self.heading("Which snapshot to start from?  Nothing is keyed or burned for you."))
            want = saved.get("snapshot")
            try:
                rows = FW.snapshot_rows()
            except SystemExit:
                rows = []
            for name, text in FW.manual_choices(rows):
                self.add_sub_radio(lay, text, name, name == want)
        elif kind == "milestone":
            lay.addWidget(self.heading("Where does the coast begin?"))
            want = saved.get("when")
            for label, when in self.orbit_milestones():
                self.add_sub_radio(lay, label, when, when == want)
        else:
            lay.addWidget(self.heading("Where to begin?  (a later start skips the flight before it)"))
            want = saved.get("start")
            for x in self.offered_starts():
                self.add_sub_radio(lay, "%s: %s -- about %s at rate 1" % (x[0], x[1], FW.duration_text(x[4])), x[0], x[0] == want)
        if self.sub_group.checkedId() < 0 and self.sub_group.buttons():
            self.sub_group.buttons()[0].setChecked(True)
        lay.addStretch(1)

    def add_sub_radio(self, lay, text, value, checked):
        rb = QtWidgets.QRadioButton(text)
        self.sub_group.addButton(rb, len(self.sub_values))
        self.sub_values.append(value)
        lay.addWidget(rb)
        rb.setChecked(bool(checked))

    def pick_sub(self):
        kind = self.sub_kind() if self.scn_id else None
        self.sub = {}
        if not kind or not getattr(self, "sub_group", None):
            return
        i = self.sub_group.checkedId()
        if i >= 0:
            self.sub[{"site": "site", "milestone": "when", "start": "start", "snapshot": "snapshot"}[kind]] = self.sub_values[i]

    # ------------------------------------------------------------ 4: the options
    def build_options_page(self):
        page = self.pages[self.OPTIONS]
        if page.layout() is not None:
            QtWidgets.QWidget().setLayout(page.layout())
        outer = QtWidgets.QVBoxLayout(page)
        sc = FW.SCENARIOS[self.scn_id]
        outer.addWidget(self.heading("%s: %s" % (self.entry[0]["id"], dict(PARTS)[self.scn_id])))
        about = QtWidgets.QLabel(" ".join("%s: %s" % (k, v) for k, v in self.sub.items()) if self.sub else "")
        outer.addWidget(about)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(inner)
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        scroll.setWidget(inner)
        outer.addWidget(scroll, 1)
        mine = initial_options(sc, self.scn_id, self.settings)
        self.opt = {}
        keys = [k for k in sc["opts"] if k not in ("site", "when", "hold", "snapshot")]
        if sc["stop"] and len(sc["stop"][1]) > 1:
            keys.append("stop")
        for k in keys:
            self.add_option(form, k, sc, mine.get(k))
        self.link_options()

    def add_option(self, form, key, sc, value):
        q = FW.OPTIONS[key][0]
        kind = FW.OPTIONS[key][1]
        if key == "pilot":
            q = FW.pilot_question(sc)
        if key == "stop":
            q = "%s (%s)" % (q, ", ".join(sc["stop"][1]))
        if key in ("size",):
            w = QtWidgets.QDoubleSpinBox()
            w.setRange(10, 400)
            w.setSingleStep(5)
            w.setDecimals(1)
            w.setSuffix(" %")
            w.setValue(float(value))
            get = w.value
        elif key in ("rate", "starcore", "stargain", "failat"):
            w = RateSpinBox() if key == "rate" else QtWidgets.QDoubleSpinBox()
            w.setRange(0.0 if key != "rate" else 0.001, 100000.0 if key in ("rate", "failat") else 10.0)
            w.setDecimals(3 if key == "rate" else 2)
            w.setSingleStep(0.5 if key in ("rate", "failat") else 0.1)
            w.setValue(float(value))
            get = w.value
        elif key in ("crts", "engine"):
            w = QtWidgets.QSpinBox()
            w.setRange(1, 4 if key == "crts" else 3)
            w.setValue(int(value))
            get = w.value
        elif kind is bool:
            w = QtWidgets.QCheckBox()
            w.setChecked(bool(value))
            get = w.isChecked
        elif key == "views":
            w = QtWidgets.QWidget()
            g = QtWidgets.QGridLayout(w)
            g.setContentsMargins(0, 0, 0, 0)
            have = set(str(value).split(","))
            boxes = []
            for i, v in enumerate(VIEWS):
                cb = QtWidgets.QCheckBox(v)
                cb.setChecked(v in have)
                g.addWidget(cb, 0, i)
                boxes.append(cb)
            w.boxes = boxes
            get = lambda boxes=boxes: ",".join(c.text() for c in boxes if c.isChecked())     # noqa: E731
        elif key in ("station", "input", "predictor", "pilot", "stop", "runway"):
            w = QtWidgets.QComboBox()
            choices = {"station": ("fwd", "aft", "both", "auto"), "input": ("joystick", "virtual", "both", "auto", "none"),
                       "predictor": ("coast", "hold"), "runway": ("15", "33")}.get(key)
            if key == "pilot":
                choices = tuple(sc.get("modes", ("pass",)))
            if key == "stop":
                choices = tuple(sc["stop"][1])
            w.addItems(list(choices))
            w.setCurrentText(str(value))
            get = w.currentText
            if key == "runway":
                get = lambda w=w: int(w.currentText())                                  # noqa: E731
        elif key in ("keys", "layout"):
            w = QtWidgets.QWidget()
            h = QtWidgets.QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            edit = QtWidgets.QLineEdit(str(value or ""))
            browse, clear = QtWidgets.QPushButton("Browse..."), QtWidgets.QPushButton("Clear")
            h.addWidget(edit, 1)
            h.addWidget(browse)
            h.addWidget(clear)
            where = os.path.join(HERE, "local" if key == "keys" else "layouts")
            filt = "Hotkey files (*.json);;All files (*)" if key == "keys" else "Layouts (*.layout);;All files (*)"

            def pick(_=False, edit=edit, where=where, filt=filt, key=key):
                start = edit.text() and os.path.join(HERE, edit.text())
                path, _f = QtWidgets.QFileDialog.getOpenFileName(self, "Choose the %s file" % key,
                                                                  start if start and os.path.exists(start) else where, filt)
                if path:
                    edit.setText(relative(path))
            browse.clicked.connect(pick)
            clear.clicked.connect(lambda _=False, edit=edit: edit.setText(""))
            w.edit = edit
            get = edit.text
        else:
            w = QtWidgets.QLineEdit(str(value or ""))
            get = w.text
        w.setToolTip(q)
        label = QtWidgets.QLabel("<b>%s</b>" % key)
        label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        cell = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(cell)
        v.setContentsMargins(0, 0, 0, 6)
        v.setSpacing(1)
        v.addWidget(w)
        note = QtWidgets.QLabel(q)
        note.setWordWrap(True)
        f = note.font()
        if f.pointSizeF() > 0:
            f.setPointSizeF(max(7.0, f.pointSizeF() * 0.85))
        note.setFont(f)
        note.setStyleSheet("color: %s;" % DARK)
        v.addWidget(note)
        form.addRow(label, cell)
        self.opt[key] = ((label, note), w, get)

    def link_options(self):
        """What depends on what: no views means no view options; no hand controller means no hotkey file."""
        def sync(*_):
            pv = self.opt.get("portview")
            on = pv[1].isChecked() if pv else True
            for k in ("views", "starcore", "stargain"):
                if k in self.opt:
                    for x in self.opt[k][0] + (self.opt[k][1],):
                        x.setEnabled(on)
            inp = self.opt.get("input")
            for k in ("keys",):
                if k in self.opt and inp:
                    ok = inp[1].currentText() != "none"
                    for x in self.opt[k][0] + (self.opt[k][1],):
                        x.setEnabled(ok)
        if "portview" in self.opt:
            self.opt["portview"][1].toggled.connect(sync)
        if "input" in self.opt:
            self.opt["input"][1].currentTextChanged.connect(sync)
        sync()

    def collect_ok(self):
        """Check the options; True when a run may start."""
        mine = self.option_values()
        for key in ("keys", "layout"):
            if mine.get(key) and not os.path.isfile(os.path.join(HERE, mine[key])):
                QtWidgets.QMessageBox.warning(self, "Flight Wizard", "There is no %s file %s." % (key, mine[key]))
                self.show_page(self.OPTIONS)
                return False
        return True

    def option_values(self):
        sc = FW.SCENARIOS[self.scn_id]
        mine = initial_options(sc, self.scn_id, self.settings)
        for k, (_l, _w, get) in self.opt.items():
            mine[k] = get()
        if self.sub.get("site"):
            mine["site"] = self.sub["site"]
        mine["hold"] = True                     # the Run button is the hold
        return mine

    # ------------------------------------------------------------ 5/6: the simulation
    def start_run(self):
        mine = self.option_values()
        sub = dict(self.sub)
        m, pid, _ = self.entry
        self.settings["_mission"], self.settings["_pass"] = m["id"], pid or WM.passes(m)[0][0]
        gs = gui_state(self.settings)
        gs["part"][m["id"] + "/" + (pid or "")] = self.scn_id
        gs["sub"][m["id"] + "/" + settings_key(self.scn_id)] = sub
        self.settings[settings_key(self.scn_id)] = {k: v for k, v in mine.items() if k not in ("when", "hold", "snapshot")}
        if not self.args.no_save:
            FW.save_settings(self.settings)
        page = self.pages[self.RUN]
        if page.layout() is None:
            lay = QtWidgets.QVBoxLayout(page)
            self.run_title = self.heading("")
            lay.addWidget(self.run_title)
            self.log = QtWidgets.QPlainTextEdit()
            self.log.setReadOnly(True)
            self.log.setFont(monospace())
            self.log.setMaximumBlockCount(50000)
            self.log.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
            lay.addWidget(self.log, 1)
        self.log.clear()
        self.log_lines = []
        self.run_title.setText("%s: %s" % (m["id"], dict(PARTS)[self.scn_id]))
        self.state = "bringup"
        self.cancel = False
        self.saw_held = False
        self.show_page(self.RUN)
        self.worker = threading.Thread(target=self.work, args=(m, self.combo(), self.scn_id, mine, sub), daemon=True)
        self.worker.start()

    def add_log(self, line):
        self.log_lines.append(line)
        self.log.appendPlainText(line)
        if self.state == "bringup":
            if re.search(r"\bHELD\b", line) and not self.saw_held:
                self.saw_held = True
                self.state = "held"
                self.bRun.setEnabled(True)
        if self.state in ("held", "bringup") and re.search(r"released: the vehicle|go: the vehicle starts|vehicle is running", line):
            self.on_running()

    def work(self, m, combo, scn_id, mine, sub):
        """The worker thread: everything flightwizard.py does between the answers and the run, then the run's messages."""
        out = LogStream(self.log_line.emit)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                self.prepare_and_run(m, combo, scn_id, mine, sub)
        except SystemExit as e:
            self.log_line.emit("flightwizard2: %s" % (e.code if isinstance(e.code, str) else "stopped (%s)" % e.code))
            self.failed.emit()
        except Exception:
            self.log_line.emit(traceback.format_exc())
            self.failed.emit()
        finally:
            out.flush()

    def prepare_and_run(self, m, combo, scn_id, mine, sub):
        FW.use_combo(m, combo)
        sc = dict(FW.SCENARIOS[scn_id])
        mine = dict(mine)
        if scn_id in FW.STARTS:
            offered = [x for x in FW.STARTS[scn_id] if x[2] in {r["name"] for r in FW.snapshot_rows()}]
            chosen = next((x for x in offered if x[0] == sub.get("start")), offered[0] if offered else None)
            if chosen:
                args = list(sc["args"])
                args[args.index("--from") + 1] = chosen[3]
                sc = dict(sc, snap=chosen[2], capture="sts134r-" + chosen[2].rsplit("sts134r-", 1)[1], args=args, flight_s=chosen[4])
                if chosen[5]:
                    sc["stop"] = None
                    sc["args"] = args + ["--to", chosen[5]]
                if chosen is not offered[0]:
                    sc["also"] = []
        if sc.get("flight_s"):
            print("Running time: about %s at rate %g." % (FW.duration_text(sc["flight_s"] / max(float(mine.get("rate") or 1.0), 1e-9)),
                                                            float(mine.get("rate") or 1.0)))
        if sub.get("when"):
            mine["when"] = sub["when"]
        if sub.get("snapshot"):
            mine["snapshot"] = sub["snapshot"]
        if mine.get("pilot") == "pilot" and mine.get("input") == "none":
            print("(flying by hand needs the hand controllers: input virtual instead of none)")
            mine["input"] = "virtual"
        rows = FW.snapshot_rows() if sc["snap"] or scn_id in ("coast", "manual") else []
        if scn_id == "ipl":
            row = None
        elif scn_id == "manual":
            row = FW.pick_manual(rows, mine.get("snapshot"), FW.Asker(True, {}))
            sc = dict(sc, need=FW.manual_ops(row)[1])
            print("Starting at snapshot %s: %s." % (row["name"], FW.manual_ops(row)[0]))
        elif scn_id == "coast":
            row, off = FW.coast_snapshot(rows, mine["when"])
            print("Starting at snapshot %s (GMT %s, MET %s)." % (row["name"], row.get("gmt"), row.get("met", "-")))
        else:
            row = next((r for r in rows if r["name"] == sc["snap"]), None)
            if row is None:
                sys.exit("the snapshot %s is not in your snapshot set" % sc["snap"])
        self.check_cancel()
        vols = FW.Volumes(self.args.tapes_dir)
        asker = FW.Asker(True, {})
        tier, tape, venv, how = vols.choose(sc["need"], FW.accepted_digests(row) if row else {t["sha"] for t in FW.TIERS}, asker)
        print("Volume: %s (%s) -- %s" % (tier["name"], tier["text"], how))
        if mine.get("portview"):
            ok, why = FW.textures_check()
            if not ok:
                print("portview cannot start here (%s): the run goes without the out-the-window views." % why)
                mine["portview"] = False
            elif "basic" in why:
                print(why)
        if mine.get("portview") and FW.MISSION.get("month"):
            other = FW.imagery_month(FW.MISSION["month"], asker, os.environ)
            if other:
                venv = dict(venv, NSTS_PORTVIEW_BM500_MONTH=str(other))
        self.check_cancel()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        run = os.path.join(FW.LOCAL, "runs", "%s%s-%s" % (FW.COMBO.get("run_prefix", ""), scn_id, stamp))
        os.makedirs(run, exist_ok=True)
        if sc["capture"]:
            FW.stage_snapshot(row, os.path.join(run, sc["capture"]), vols, asker)
            for name, cap in sc.get("also", []):
                FW.stage_snapshot(next(r for r in rows if r["name"] == name), os.path.join(run, cap), vols, asker)
        elif row:
            row["_arg"] = row["_dir"] if row.get("_dir") else "%s::%s" % (FW.SNAPSHOT_ARCHIVE, row["name"])
        self.check_cancel()
        base = self.args.port_base or FW.free_base()
        self.base = base
        argv, env, cwd = FW.build(scn_id, sc, mine, tape, run, base, row, rows, venv)
        env.update(venv)
        manual = mine.get("pilot") == "pilot" and sc.get("modes") == FW.LANDING_MODES
        landing_up = manual or (sc.get("modes") == FW.LANDING_MODES and mine.get("input") in ("virtual", "both")
                                and mine.get("station") in ("fwd", "both", "auto"))
        if landing_up and mine.get("pilot") == "wizard":
            env.setdefault("FLY_TOE_BRAKES", "1.0")
        child = dict(os.environ)
        child.update(env)
        child.update({"FLY_HOLD_EXTERNAL": "1", "NSTS_NO_SPLASH": "1", "PYTHONUNBUFFERED": "1"})
        print("Run directory: %s" % run)
        print("%s\n" % " ".join(argv))
        if landing_up:
            sys.path.insert(0, FW.FLIGHTS)
            import landing_controls
            self.helpers = landing_controls.start(base, run, scale=0.8, env=child)
            self.landing_controls = landing_controls
            print("Speedbrake lever and pedals started on port base %d." % base)
        FW.record_run(base, run)
        self.check_cancel()
        self.proc = subprocess.Popen(argv, cwd=cwd, env=child, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, universal_newlines=True, encoding="utf-8", errors="replace", bufsize=1)
        for line in self.proc.stdout:
            self.log_line.emit(line.rstrip("\n"))
        rc = self.proc.wait()
        if self.helpers:
            self.landing_controls.stop(self.helpers)
            self.helpers = []
        self.ended.emit(rc)

    def check_cancel(self):
        if self.cancel:
            raise SystemExit("cancelled")

    def worker_password(self, prompt="Password: ", stream=None):
        """flightwizard.py's getpass, called in the worker thread: ask in a dialog (never echoed, never logged)."""
        self.pw_event.clear()
        self.password_needed.emit(prompt)
        self.pw_event.wait()
        if self.pw_answer is None:
            raise SystemExit("no password given")
        return self.pw_answer

    def ask_password(self, prompt):
        text, ok = QtWidgets.QInputDialog.getText(self, "Flight Wizard", prompt, QtWidgets.QLineEdit.EchoMode.Password)
        self.pw_answer = text if ok else None
        self.pw_event.set()

    def on_held(self):
        self.state = "held"
        self.bRun.setEnabled(True)

    def on_run(self):
        self.bRun.setEnabled(False)
        try:
            crewscript.send_session("go", self.base)
        except OSError as e:
            self.add_log("flightwizard2: cannot reach the simulation: %s" % e)
            self.bRun.setEnabled(True)
            return
        self.on_running()

    def on_running(self):
        if self.state in ("running", "ended"):
            return
        self.state = "running"
        self.show_page(self.RUN)

    def on_ended(self, rc):
        self.add_log("\n(the simulation ended, exit code %d)" % rc)
        if self.after_stop:
            return                                   # being stopped: on_stopped goes on from here
        self.state = "ended"
        self.show_page(self.RUN)

    def on_failed(self):
        if self.after_stop:
            return
        self.state = "failed"
        self.show_page(self.RUN)

    def stop_run(self):
        """End the simulation (and the helpers), off the GUI thread; `stopped` says when."""
        self.cancel = True

        def stopper():
            for _ in range(1500):                    # still preparing: its next step sees the cancel and ends it
                if self.worker is None or not self.worker.is_alive() or self.proc is not None:
                    break
                time.sleep(0.2)
            p = self.proc
            if p is not None and p.poll() is None:
                try:
                    crewscript.send_session("quit", self.base)
                except OSError:
                    pass
                for _ in range(100):
                    if p.poll() is not None:
                        break
                    time.sleep(0.2)
                if p.poll() is None:
                    p.terminate()
                    time.sleep(3)
                if p.poll() is None:
                    p.kill()
            if self.base:
                try:
                    FW.clean_runs(self.base, True)
                except Exception:
                    pass
            if self.helpers:
                try:
                    self.landing_controls.stop(self.helpers)
                except Exception:
                    pass
                self.helpers = []
            self.stopped.emit()
        threading.Thread(target=stopper, daemon=True).start()
        for b in (self.bCancel, self.bBack, self.bRun):
            b.setEnabled(False)

    def on_stopped(self):
        action, self.after_stop = self.after_stop, None
        self.proc = None
        self.state = "idle"
        for b in (self.bCancel, self.bBack):
            b.setEnabled(True)
        if action == "quit":
            QtWidgets.QApplication.quit()
        elif action == "back":
            self.show_page(self.OPTIONS)

    def closeEvent(self, ev):
        busy = self.state in ("bringup", "held", "running") and self.proc is not None and self.proc.poll() is None
        if busy:
            if self.state == "running":
                ans = QtWidgets.QMessageBox.question(self, "Flight Wizard", "A simulation is running.  End it and close?")
                if ans != QtWidgets.QMessageBox.StandardButton.Yes:
                    ev.ignore()
                    return
            self.after_stop = "quit"
            self.stop_run()
            ev.ignore()
            return
        if self.state == "bringup" and self.worker is not None and self.worker.is_alive():
            self.after_stop = "quit"
            self.stop_run()
            ev.ignore()
            return
        ev.accept()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port-base", type=int, help="the simulator's first TCP port (default: a free one)")
    ap.add_argument("--tapes-dir", help="where the OI340700-OPS*.7z are (default: this directory); for tests")
    ap.add_argument("--no-save", action="store_true", help="do not remember the answers")
    args = ap.parse_args()
    app = QtWidgets.QApplication(sys.argv[:1])
    w = Wizard(args)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
