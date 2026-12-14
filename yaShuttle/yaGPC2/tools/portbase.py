#!/usr/bin/env python3
"""PORT BASES FOR SIMULATIONS: hand each run its own, never two on one, know what is running.

A simulation uses a block of ports from its --port-base up (200 are reserved for each).  Two on one base make a GPC flap between HALT and RUN and the
second refuses to start, or worse, starts and misbehaves.  This keeps an sqlite3 database of the ELIGIBLE bases (40000..49800 in steps of 200: the range
this project's Claude sessions use; Codex's is 50000 and up) and of what holds each, so a new run always gets a free one and the number of runs under way
is one query.

    portbase.py claim LABEL            print a free base, record LABEL against it (the claim lapses by itself if its owner never starts: see --ttl)
    portbase.py run LABEL CMD...       claim a base, run CMD with {PB} replaced by it (and PORT_BASE set), release when it exits, however it exits
    portbase.py attach BASE PID        say which process holds BASE (a claim with a live PID is kept; with a dead one it is reaped)
    portbase.py release BASE           give it back
    portbase.py list                   what is running on which base (stale claims reaped first)
    portbase.py reap                   drop the claims whose owner has gone, and say what is still listening on a base nobody claims

A base is free only if (a) no live claim holds it, (b) no process listens on any port of its block (`ss`), and (c) no live process has it in a
`--port-base` argument.  The check and the claim happen in one IMMEDIATE transaction, so two sessions asking at once get different bases.

    nohup portbase.py run ecal-wal python3 -u fly_sts134.py --port-base {PB} ... > log 2>&1 &

The database is ~/.claude/portbases.db (override with PORTBASE_DB).  Not flight software; safe to delete (it is rebuilt).
"""
import os
import re
import sqlite3
import subprocess
import sys
import time

DB = os.environ.get("PORTBASE_DB", os.path.expanduser("~/.claude/portbases.db"))
LO, HI, STEP = 40000, 49800, 200          # eligible bases; a block is BASE .. BASE+STEP-1
CLAIM_TTL = 900                            # seconds a claim may stay without a PID before it lapses


def conn():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    c = sqlite3.connect(DB, timeout=30, isolation_level=None)
    c.execute("CREATE TABLE IF NOT EXISTS base (base INTEGER PRIMARY KEY, label TEXT, pid INTEGER, owner TEXT, claimed REAL)")
    return c


def alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def listening():
    """{port: 'process'} for every listening TCP/UDP socket (ss)."""
    out = {}
    r = subprocess.run(["ss", "-lntup"], capture_output=True, text=True)
    for line in r.stdout.splitlines()[1:]:
        f = line.split()
        if len(f) >= 5:
            m = re.search(r":(\d+)$", f[4])
            if m:
                out[int(m.group(1))] = f[-1][:60]
    return out


def argv_bases():
    """Bases named by --port-base in any live process's command line."""
    s = set()
    r = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True)
    for line in r.stdout.splitlines():
        for m in re.finditer(r"--port-base[= ](\d+)", line):
            s.add(int(m.group(1)))
    return s


def reap(c):
    gone = []
    for base, label, pid, claimed in c.execute("SELECT base, label, pid, claimed FROM base").fetchall():
        if pid and not alive(pid) or (not pid and time.time() - claimed > CLAIM_TTL):
            c.execute("DELETE FROM base WHERE base=?", (base,))
            gone.append((base, label))
    return gone


def block_busy(base, ports):
    return [p for p in range(base, base + STEP) if p in ports]


def claim(label, c=None):
    c = c or conn()
    c.execute("BEGIN IMMEDIATE")
    try:
        reap(c)
        held = {r[0] for r in c.execute("SELECT base FROM base")}
        ports, named = listening(), argv_bases()
        for base in range(LO, HI + 1, STEP):
            if base in held or base in named or block_busy(base, ports):
                continue
            c.execute("INSERT INTO base(base, label, pid, owner, claimed) VALUES (?,?,?,?,?)",
                      (base, label, None, "%s@%d" % (os.environ.get("USER", "?"), os.getpid()), time.time()))
            c.execute("COMMIT")
            return base
        c.execute("ROLLBACK")
    except Exception:
        c.execute("ROLLBACK")
        raise
    sys.exit("portbase: no eligible base is free (%d..%d); `portbase.py list`" % (LO, HI))


def release(base):
    conn().execute("DELETE FROM base WHERE base=?", (base,))


def cmd_run(label, argv):
    c = conn()
    base = claim(label, c)
    cmd = [a.replace("{PB}", str(base)) for a in argv]
    env = dict(os.environ, PORT_BASE=str(base))
    try:
        p = subprocess.Popen(cmd, env=env)
        c.execute("UPDATE base SET pid=? WHERE base=?", (p.pid, base))
        rc = p.wait()
    finally:
        release(base)
    return rc


def cmd_list():
    c = conn()
    for base, label in reap(c):
        print("(reaped: %d %s)" % (base, label))
    rows = c.execute("SELECT base, label, pid, claimed FROM base ORDER BY base").fetchall()
    ports = listening()
    for base, label, pid, claimed in rows:
        print("%5d  %-22s pid %-8s %s  %4.0f min" % (base, label, pid or "-", "running" if pid else "claimed", (time.time() - claimed) / 60))
    print("%d run(s) recorded; %d free of %d" % (len(rows), (HI - LO) // STEP + 1 - len(rows), (HI - LO) // STEP + 1))
    held = {r[0] for r in rows}
    for base in range(LO, HI + 1, STEP):
        if base not in held and block_busy(base, ports):
            print("  NOT CLAIMED but listening: %d (%s)" % (base, ports[block_busy(base, ports)[0]]))


def main(a):
    if len(a) < 2:
        sys.exit(__doc__)
    cmd = a[1]
    if cmd == "claim" and len(a) >= 3:
        print(claim(a[2]))
    elif cmd == "run" and len(a) >= 4:
        sys.exit(cmd_run(a[2], a[3:]))
    elif cmd == "attach" and len(a) == 4:
        conn().execute("UPDATE base SET pid=? WHERE base=?", (int(a[3]), int(a[2])))
    elif cmd == "release" and len(a) == 3:
        release(int(a[2]))
    elif cmd in ("list", "reap"):
        cmd_list()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
