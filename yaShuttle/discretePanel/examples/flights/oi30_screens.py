#!/usr/bin/env python3
"""Screen captures of every DPS page a flight-software build answers, for comparing builds' menus (OI-30 against the OI-32 guide).

    SHOTS_LABEL=OPS201 RETURN_RESUME_FROM=<a capture dir> python3 oi30_screens.py --logs DIR --tape T --from DEORBIT --to DEORBIT --port-base N --input none --crts 1

Restores the capture named by RETURN_RESUME_FROM (fly_return's resume, any capture; --from DEORBIT is only how it is entered), then, in that major mode, keys  SPEC n PRO  for n = SHOTS_LO..SHOTS_HI (default 0..199), and for each: waits for the page to
settle, saves the CRT's text and a screenshot of the MDU window (real colors and intensities, via X, so run on a display no other
window covers it -- the window is raised first), then RESUME and CLEAR to return.  A number the software refuses ("ILLEGAL ENTRY") is
recorded without a picture.  Output, in LOGS/shots/:  LABEL-spec-NNN.png, and LABEL.json (one record per number tried).
SHOTS_KINDS=SPEC,OPS also tries OPS m m m PRO is NOT done: an OPS transition changes the vehicle; capture each major mode from its own state.
"""
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
os.chdir(os.path.dirname(HERE))
import fly_sts134 as f  # noqa: E402
import fly_return as FR  # noqa: E402   (its Flight subclass has .ears, the CRT text feed, and RETURN_RESUME_FROM: any capture)


def meds_window(base):
    """The X window of this run's CRT 1 (MEDS2.py --port-base BASE ... crt1)."""
    for p in os.listdir("/proc"):
        if not p.isdigit():
            continue
        try:
            cmd = open("/proc/%s/cmdline" % p, "rb").read().decode().split("\0")
        except OSError:
            continue
        if any(c.endswith("MEDS2.py") for c in cmd) and "crt1" in cmd and str(base) in cmd:
            out = subprocess.run(["xdotool", "search", "--pid", p], capture_output=True, text=True).stdout.split()
            for w in out:
                name = subprocess.run(["xdotool", "getwindowname", w], capture_output=True, text=True).stdout.strip()
                if name == "CRT1":
                    return w
    return None


def shots(self):
    label = os.environ.get("SHOTS_LABEL", "SHOTS")
    lo, hi = int(os.environ.get("SHOTS_LO", "0")), int(os.environ.get("SHOTS_HI", "199"))
    out = os.path.join(self.a.logs, "shots")
    os.makedirs(out, exist_ok=True)
    win = meds_window(self.base)
    if not win:
        raise SystemExit("oi30_screens: no CRT1 window for port base %d (DISPLAY set?)" % self.base)
    self.say("SHOTS: %s, CRT window %s, SPEC %d..%d" % (label, win, lo, hi))

    def grab(name):
        subprocess.run(["xdotool", "windowraise", win], capture_output=True)
        time.sleep(0.8)
        path = os.path.join(out, name + ".png")
        subprocess.run(["import", "-window", win, path], capture_output=True)
        return os.path.basename(path)

    def settle(before):
        t0 = time.time()
        last, since = None, time.time()
        while time.time() - t0 < 10.0:
            txt = self.ears.screen("crt1")
            if txt != last:
                last, since = txt, time.time()
            elif txt != before and time.time() - since > 1.6:
                break
            time.sleep(0.3)
        return self.ears.screen("crt1")

    cat = []
    cat.append(dict(kind="BASE", num=None, text=self.ears.screen("crt1"), png=grab(label + "-base")))
    pre = os.environ.get("SHOTS_PRE")        # crew-script texts (lines ';'-separated, steps '|'-separated): each played, then the screen shown
    for k, step in enumerate(pre.split("|") if pre else []):
        if step.startswith("@"):          # "@120 keys ..." : wait 120 SIMULATED seconds first (a script step's own delay is too slow)
            w, _, step = step[1:].partition(" ")
            self.wait_sim(float(w))
        self.play(step.replace(";", "\n") + "\n", "shot-pre")
        self.script_done("shot-pre", 120)
        time.sleep(3)
        cat.append(dict(kind="PRE", num=k, text=self.ears.screen("crt1"), png=grab("%s-pre%d" % (label, k))))
        self.say("SHOTS: PRE %d %s\n%s" % (k, step, "\n".join(l for l in self.ears.screen("crt1").splitlines()[:26] if l.strip())))
    nums = [int(x) for x in os.environ["SHOTS_NUMS"].split(",") if x] if os.environ.get("SHOTS_NUMS") else range(lo, hi + 1)
    for n in nums:
        before = self.ears.screen("crt1")
        self.play("+0.5   keys SPEC %s PRO\n" % " ".join(str(n)), "shot-key")
        self.script_done("shot-key", 90)
        text = settle(before)
        # a page is real if its title line carries the number asked for (after the display ID: "2011/020/", "2011/   /099");
        # a refused number leaves the old page up, often with ILLEGAL ENTRY still on the screen, so that word proves nothing
        import re
        title = (text.splitlines() or [""])[0]
        body = re.sub(r"^\s*\d{4}/", "", title)
        bad = not re.search(r"(^|/)\s*0*%d(/|\s|$)|\b%03d\b" % (n, n), body) or text == before
        rec = dict(kind="SPEC", num=n, text=text, illegal=bad)
        if not bad:
            # a refused number's "ILLEGAL ENTRY" can still be on the message line: CLEAR it (up to three times) so the capture is the page alone
            for _ in range(3):
                if "ILLEGAL ENTRY" not in text:
                    break
                self.play("+0.5   keys CLEAR\n", "shot-clear")
                self.script_done("shot-clear", 30)
                time.sleep(2.0)
                text = self.ears.screen("crt1")
            rec["text"] = text
            rec["png"] = grab("%s-spec-%03d" % (label, n))
        cat.append(rec)
        self.say("SHOTS: SPEC %3d %s %s" % (n, "illegal" if bad else "PAGE   ",
                                           (text.splitlines() or [""])[0].strip()[:60] if not bad else ""))
        self.play("+0.5   keys RESUME\n+0.5   keys CLEAR\n", "shot-back")
        self.script_done("shot-back", 60)
        time.sleep(1.5)
        json.dump(cat, open(os.path.join(out, label + ".json"), "w"), indent=1)
    self.say("SHOTS: done, %d pages in %s" % (sum(1 for c in cat if c.get("png")), out))


FR.Return.deorbit = shots

if __name__ == "__main__":
    FR.main()
