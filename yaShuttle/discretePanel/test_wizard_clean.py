#!/usr/bin/env python3
"""flightwizard.py --clean: what it finds and ends, and what it leaves alone.  No simulation: stand-in processes that carry --port-base.

    python3 test_wizard_clean.py
"""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import flightwizard as W  # noqa: E402

FAILED = []


def check(ok, what):
    print("%s  %s" % ("ok  " if ok else "FAIL", what))
    if not ok:
        FAILED.append(what)


def stand_in(base):
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", "--port-base", str(base)])


a, b, c = stand_in(39211), stand_in(39411), stand_in(44411)       # two in the wizard's range, one in someone else's
time.sleep(0.5)
try:
    pids = {p[0] for p in W.run_processes(None)}
    check(a.pid in pids and b.pid in pids and c.pid not in pids, "the wizard's range finds its own runs, not another range's")
    check({p[0] for p in W.run_processes({44411})} == {c.pid}, "a given base finds only that base")
    check(os.getpid() not in pids, "never itself")
    check(W.clean_runs(39211, True) == 0, "--clean --port-base ends that run")
    time.sleep(0.5)
    check(a.poll() is not None and b.poll() is None, "the other base is untouched")
    check(W.clean_runs(None, True) == 0 and (time.sleep(0.5) or b.poll() is not None), "--clean with no base ends every wizard-range run")
    check(c.poll() is None, "a run outside the wizard's range survives")
    check(W.clean_runs(39999, True) == 0, "nothing to end is not an error")
finally:
    for p in (a, b, c):
        if p.poll() is None:
            p.kill()
        p.wait()
print("\n%s" % ("ALL PASSED" if not FAILED else "%d FAILED: %s" % (len(FAILED), "; ".join(FAILED))))
sys.exit(1 if FAILED else 0)
