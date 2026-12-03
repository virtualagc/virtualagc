#!/usr/bin/env python3
"""WATCH GITHUB CI FOR A PUSHED COMMIT, RETRY RUNNER FLAKES, SAY SOMETHING ONLY WHEN IT MATTERS.

    ci_watch.py [SHA] [--delay 600] [--attempts 3] [--timeout 2400]

Waits --delay seconds after the push (the run has to be queued and some jobs finish), then:
  * run green                          -> prints GREEN, exit 0 (nothing to tell anyone);
  * jobs CANCELLED only (a Mac runner that was never acquired, a hosted-runner timeout; the code never ran) -> `gh run rerun
    --failed`, wait again, up to --attempts runs in all;
  * a job FAILED (a step failed: the code, a test, a build)          -> prints CODE FAILURE with the failing logs' tail, exit 2;
  * still cancelled after --attempts                                  -> prints PERSISTENT FLAKE, exit 3.
No CI run for the commit (a Python/docs-only push: ci.yml is path-filtered to C/C++/cmake) -> exit 0, nothing to check.  Needs `gh` logged in.  Every external call is bounded by a timeout.
Why: 2026-12-03, a run of "cancelled Mac job" notices (six in 40 runs, every one a runner that never ran the code); the owner wants
to hear only about the second or third failure or a real code failure."""
import argparse
import json
import subprocess
import sys
import time


def gh(*a, t=90):
    r = subprocess.run(["gh", *a], capture_output=True, text=True, timeout=t)
    return r.stdout


def find_run(sha, wait_s):
    end = time.time() + wait_s
    while True:
        out = gh("run", "list", "--workflow", "ci", "--commit", sha, "--json", "databaseId,status,conclusion", "--limit", "5")
        runs = json.loads(out or "[]")
        if runs:
            return runs[0]["databaseId"]
        if time.time() > end:
            return None
        time.sleep(30)


def settle(run, timeout_s):
    end = time.time() + timeout_s
    while time.time() < end:
        j = json.loads(gh("run", "view", str(run), "--json", "status,conclusion,jobs") or "{}")
        if j.get("status") == "completed":
            return j
        time.sleep(30)
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("sha", nargs="?", default=None, help="commit (default: origin/master as fetched)")
    ap.add_argument("--delay", type=int, default=600, help="seconds to wait after the push before the first look")
    ap.add_argument("--attempts", type=int, default=3, help="runs in all, the first plus the reruns")
    ap.add_argument("--timeout", type=int, default=2400, help="seconds to wait for one run to finish")
    a = ap.parse_args()
    sha = subprocess.run(["git", "rev-parse", a.sha or "origin/master"], capture_output=True, text=True).stdout.strip()   # gh wants the full hash
    time.sleep(a.delay)
    run = find_run(sha, 600)
    if run is None:
        # ci.yml runs only for pushes that touch C, C++, cmake or the workflow itself: a Python/docs push has no run, and that is fine
        print("NO CI RUN for %s (the workflow is path-filtered to C/C++/cmake pushes): nothing to check" % sha[:9])
        return 0
    for attempt in range(1, a.attempts + 1):
        j = settle(run, a.timeout)
        if j is None:
            print("CI run %d did not finish in %d s (attempt %d)" % (run, a.timeout, attempt))
            return 3
        if j.get("conclusion") == "success":
            print("GREEN %s (run %d, attempt %d)" % (sha[:9], run, attempt))
            return 0
        bad = [x for x in j["jobs"] if x["conclusion"] not in ("success", "skipped")]
        failed = [x["name"] for x in bad if x["conclusion"] == "failure"]
        if failed:
            log = gh("run", "view", str(run), "--log-failed", t=180)
            print("CODE FAILURE %s (run %d): %s\n%s" % (sha[:9], run, ", ".join(failed), "\n".join(log.splitlines()[-60:])))
            return 2
        if attempt == a.attempts:
            print("PERSISTENT FLAKE %s (run %d): still cancelled after %d runs: %s" %
                  (sha[:9], run, attempt, ", ".join(x["name"] for x in bad)))
            return 3
        gh("run", "rerun", str(run), "--failed")
        time.sleep(60)
    return 3


if __name__ == "__main__":
    sys.exit(main())
