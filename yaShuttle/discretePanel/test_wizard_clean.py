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


a, b, c = stand_in(39211), stand_in(30000), stand_in(44411)       # one on a chosen base, one on the default base, one on another
time.sleep(0.5)
try:
    check({p[0] for p in W.run_processes({39211})} == {a.pid}, "a base finds only the processes on that base")
    check(os.getpid() not in {p[0] for p in W.run_processes({39211, 30000, 44411})}, "never itself")
    check(W.clean_runs(39211, True) == 0, "--clean --port-base ends that run")
    time.sleep(0.5)
    check(a.poll() is not None and b.poll() is None and c.poll() is None, "no other base is touched")
    check(W.clean_runs(None, True) == 0 and (time.sleep(0.5) or b.poll() is not None), "--clean with no base means the default base, 30000")
    check(c.poll() is None, "a run on another base survives")
    check(W.clean_runs(39999, True) == 0, "nothing to end is not an error")
finally:
    for p in (a, b, c):
        if p.poll() is None:
            p.kill()
        p.wait()
for cmd, want in [('"C:\\Program Files\\Git\\usr\\bin\\bash.exe" -c python x --port-base 1', True),
                  ("C:\\Program Files\\Git\\usr\\bin\\timeout.exe 100 python --port-base 1", True),
                  ("/bin/bash -c x --port-base 1", True), ("timeout 3000 python3 y --port-base 1", True),
                  ("python3 -u flightwizard.py --port-base 1", False), ("C:\\Python311\\python.exe fly.py --port-base 1", False),
                  ("/usr/bin/python3 shell.py --port-base 1", False)]:
    check(W._is_wrapper(cmd) == want, "a wrapper is recognised (or not) on Unix and Windows command lines: %s" % cmd[:50])
print("\n%s" % ("ALL PASSED" if not FAILED else "%d FAILED: %s" % (len(FAILED), "; ".join(FAILED))))
sys.exit(1 if FAILED else 0)
