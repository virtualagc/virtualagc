#!/usr/bin/env python3
"""THE git pre-push GUARD: a push that adds or changes a snapshot archive is stopped unless the archive, opened and searched, passes
(flightwizard.py --scrub-check).  `push_guard.py --install` makes this the repository's pre-push hook on this machine; it works only
where the volumes and their PASSWORDx variables are, and anything it cannot check it stops.
"""
import os
import re
import subprocess
import sys
import tempfile

WATCHED = re.compile(r"snapshots?[^/]*\.7z$", re.I)
ZERO = "0" * 40


def git(*args, **kw):
    return subprocess.run(["git"] + list(args), check=True, stdout=subprocess.PIPE, **kw).stdout


def main():
    top = git("rev-parse", "--show-toplevel").decode().strip()
    if "--install" in sys.argv:
        hooks = git("rev-parse", "--git-path", "hooks").decode().strip()
        path = os.path.join(hooks, "pre-push")
        if os.path.exists(path) and "push_guard.py" not in open(path).read():
            sys.exit("push_guard: %s exists and is not this guard; not overwritten" % path)
        with open(path, "w") as fh:
            fh.write('#!/bin/sh\nexec python3 "$(git rev-parse --show-toplevel)/yaShuttle/yaGPC2/tools/push_guard.py" "$@"\n')
        os.chmod(path, 0o755)
        print("push_guard: installed as", os.path.abspath(path))
        return
    blobs = {}
    for line in sys.stdin:
        _, local, _, remote = line.split()
        if local == ZERO:
            continue
        rng = [local, "--not", "--remotes"] if remote == ZERO else ["%s..%s" % (remote, local)]
        for commit in git("rev-list", *rng).decode().split():
            for name in git("diff-tree", "--root", "-m", "-r", "--no-commit-id", "--name-only", "--diff-filter=AMRC", commit).decode().splitlines():
                if WATCHED.search(name):
                    blobs[(git("rev-parse", "%s:%s" % (commit, name)).decode().strip(), name)] = commit
    for (blob, name), commit in blobs.items():
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, os.path.basename(name)), "wb") as fh:
                fh.write(git("cat-file", "blob", blob))
            print("push_guard: checking %s as of %s" % (name, commit[:9]), flush=True)
            r = subprocess.run([sys.executable, os.path.join(top, "yaShuttle", "discretePanel", "flightwizard.py"), "--scrub-check", tmp],
                               stdin=subprocess.DEVNULL, env=dict(os.environ, PUSH_GUARD="1"))
            if r.returncode:
                missing = [v for v in ("PASSWORD0", "PASSWORD1", "PASSWORD2", "PASSWORD3") if not os.environ.get(v)]
                if missing:       # the usual cause outside a developer's login shell (a git GUI, cron): the volumes could not be opened at all
                    sys.exit("push_guard: PUSH STOPPED: %s in commit %s was NOT CHECKED -- %s not set in this environment, so the encrypted volumes "
                             "could not be opened (this is not a scrub failure).  Push from a shell that has them." % (name, commit[:9], ", ".join(missing)))
                sys.exit("push_guard: PUSH STOPPED: %s in commit %s did not pass the scrub check" % (name, commit[:9]))


if __name__ == "__main__":
    main()
