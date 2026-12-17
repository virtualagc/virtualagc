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
    def on_remote(ref, name, blob):
        """Is NAME at BLOB already in REF (the remote's tip, or every remote branch for a new one)?  Then it was checked when it went there."""
        refs = [ref] if ref != ZERO else git("for-each-ref", "--format=%(refname)", "refs/remotes").decode().split()
        for r in refs:
            try:
                if git("rev-parse", "%s:%s" % (r, name), stderr=subprocess.DEVNULL).decode().strip() == blob:
                    return True
            except subprocess.CalledProcessError:
                pass
        return False

    blobs = {}
    for line in sys.stdin:
        _, local, _, remote = line.split()
        if local == ZERO:
            continue
        rng = [local, "--not", "--remotes"] if remote == ZERO else ["%s..%s" % (remote, local)]
        for commit in git("rev-list", *rng).decode().split():
            for name in git("diff-tree", "--root", "-m", "-r", "--no-commit-id", "--name-only", "--diff-filter=AMRC", commit).decode().splitlines():
                if WATCHED.search(name):
                    blob = git("rev-parse", "%s:%s" % (commit, name)).decode().strip()
                    if not on_remote(remote, name, blob):
                        blobs[(blob, name)] = commit
    for (blob, name), commit in blobs.items():
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, os.path.basename(name)), "wb") as fh:
                fh.write(git("cat-file", "blob", blob))
            print("push_guard: checking %s as of %s" % (name, commit[:9]), flush=True)
            r = subprocess.run([sys.executable, os.path.join(top, "yaShuttle", "discretePanel", "flightwizard.py"), "--scrub-check", tmp],
                               stdin=subprocess.DEVNULL, env=dict(os.environ, PUSH_GUARD="1"))
            if r.returncode:
                missing = [v for v in ("PASSWORD0", "PASSWORD1", "PASSWORD2", "PASSWORD3") if not os.environ.get(v)]
                if missing:       # outside a developer's login shell (a git GUI, cron) the volumes cannot be opened at all
                    sys.exit("push_guard: PUSH STOPPED: %s (commit %s) is an encrypted snapshot archive, and it cannot be checked unless %s "
                             "is available in the environment." % (name, commit[:9], "/".join(missing)))
                sys.exit("push_guard: PUSH STOPPED: %s in commit %s did not pass the scrub check" % (name, commit[:9]))


if __name__ == "__main__":
    main()
