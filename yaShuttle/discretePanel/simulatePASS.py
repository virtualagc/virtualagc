#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run the Space Shuttle flight software on one to four simulated GPCs, with
the crew station around them: MEDS2.py displays, the stsKeyboard.py DPS
keyboards, the panelO6.py GPC and IDP panel, and -- with more than one computer --
cam.py's GPC STATUS lamps.  yaGPC2 is the computer.

    python3 simulatePASS.py --tape OI340700-v44boot.mmv
    python3 simulatePASS.py --gpcs 1,2 --tape OI340700-v44boot.mmv
    python3 simulatePASS.py --gpcs 1-3 --tape ... --size 640 --scale 0.9
    python3 simulatePASS.py --gpcs 1,2 --instructions  # the steps, then exit

The switch-and-keyboard steps for a configuration are printed by the same
command with --instructions added, which starts nothing -- run it in a second
terminal, where the programs' output will not scroll the steps away.  Once
everything is up, press Enter in this terminal (or Ctrl-C) to shut it all
down.  With --create-log each program's output goes to a log in --logs; the previous run's are
kept in a prev-<time> directory there.

The steps are the ones the scripted runs followed, which reached OPS 2 with
two, three and four computers.

CREW SCRIPTS.  --script FILE (also spelled --panel-script) is one file for the
whole scripted crew: panel switches, 'keys ...' keystrokes, 'subtitle ...'
captions and 'wait gpc N mode-tb RUN|IPL|BP' lines, all in seconds, played by
panelO6.py on one clock so switches and keys stay in step.  The commands are
listed at the end of this help, and 'python3 crewscript.py FILE' checks a
script without running anything; examples/4gpc-startup.script brings up four
GPCs to OPS 2.  A SCRIPTED RUN IS USUALLY A DEMONSTRATION, so it is set up to
be watched: the panel window stays up so the switches are seen to move, and
the script holds until someone clicks in that window -- which is after the
layout has been applied, and is the moment to start a recording.  For an
unattended measurement, --hide-panel drops the window and --no-wait-user
starts at once; without the latter such a run waits for ever.  Leave
--duration off when waiting, since it counts from start-up.  A 'wait user'
line in the script gives the same pause at any other point (it also
shows the panel), so a script can stay fit to run unattended.  The paragraphs
below describe the older split, which still works.

UNATTENDED RUNS.  --panel-script hands panelO6.py a timed script ('<seconds>
<command>' per line, decimals allowed; 'gpc <n>' picks the column, and
'idppower N on|off', 'majfunc N GNC|SM|PL', 'kybdsel left 1|3', 'kybdsel right
2|3' and 'idpload N' work the IDP switches), --keys a file of '<seconds> KEY
KEY ...' lines typed on a keyboard bus (keys as on the keyboard: ITEM EXEC OPS
PRO SPEC RESUME CLEAR + - . 0-9 A-F; KB1, KB2 or KB3 sends the rest of the
line on the left, right or aft keyboard, KB1 by default; also IDP_POWER_ON,
IDP_POWER_OFF and DEU_LOAD for IDP 1 and IDP2_POWER_ON, IDP2_POWER_OFF and
DEU_LOAD2 for IDP 2, which the panel follows as if its switches had been
thrown), and --duration ends the run after that many seconds.  Key and panel
times both count from when the panel starts; a time written '+N' is instead N
seconds after the line before, in either file.

CAPTIONS FOR VIDEOS.  '<seconds> SUBTITLE text ...' in the keys file, or
'<seconds> subtitle text ...' in the panel script, shows the text in
subtitles.py's borderless caption box (the same line with no text clears it;
\\n starts a new line; a leading <left>, <center> or <right> aligns that
caption alone).  This program does not start the box of its own accord, since
no default size or place suits every recording: run subtitles.py yourself with
the same --port-base, and use its --edit to find the options that suit -- or
name it in a --layout file, which says where it goes and starts one.  When a
script captions, the log says so and gives the command.

WAITING INSTEAD OF GUESSING.  A line 'WAIT gpc N mode-tb RUN|IPL|BP [timeout S]'
in either file holds that file until GPC N's MODE talkback on panel O6 shows
the state -- RUN when a load is complete, IPL while a bootstrap is in, BP
(barberpole) otherwise, as the GPC drives it -- and the times of the lines
after it count from that moment.  The keys file learns the talkback from the
panel's log; a wait that times out stops that file, logged, rather than
typing on as if the GPC were ready.
"""

import argparse
import atexit
import datetime
import getpass
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import textwrap
import threading
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
YAGPC_DIR = os.path.normpath(os.path.join(HERE, "..", "yaGPC2"))
MCAST_GROUP = "239.255.1.1"
IFACE = os.environ.get("NSTS_BUS_IFACE", "127.0.0.1")

# The DPS keyboard scan codes and MDU -> IDP messages live with the crew script
# language, which --keys playback below shares.
import crewscript
import procinfo
import windowLayout
from crewscript import SCAN, IDP_MSG
MAJOR_FUNC = {"PL": 0, "GNC": 1, "SM": 2}


_T_START = time.time()


def log(msg):
    # seconds since start, so that "why does it take so long to come up?" has
    # an answer in the log (owner, 2026-10-12)
    print("[%6.1fs] simulatePASS: %s" % (time.time() - _T_START, msg), flush=True)


def parse_gpcs(text):
    out = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        lo, _, hi = part.partition("-")
        out.update(range(int(lo), int(hi or lo) + 1))
    gpcs = sorted(out)
    # FIVE, BECAUSE THE VEHICLE HAS FIVE.  This launcher was written for "one
    # to four GPCs" (bc5c3e473) and the bound was that commit's scope, not a
    # constraint anything else imposes: crewscript.py validates the GPC column
    # as [1-5] throughout, the O6 panel model carries five columns, the
    # emulator's per-GPC arrays are all [6], and a five-machine vehicle has
    # been run before -- ledger #140, which had to drive yaGPC2 directly
    # because this refused.  The orbiter flies four PASS computers and a fifth
    # as the Backup Flight System, so the fifth machine is the ordinary case.
    if not gpcs or gpcs[0] < 1 or gpcs[-1] > 5:
        raise argparse.ArgumentTypeError("GPCs 1 to 5, e.g. 1  or  1,2  or  1-4")
    return gpcs


# ---------------------------------------------------------------------------
# The procedure

def procedure_text(gpcs, crts):
    g = gpcs
    n = len(g)
    L = []
    L.append("-" * 72)
    L.append("INSTRUCTIONS: GPC%s %s with %d CRT%s"
             % ("s" if n > 1 else "", ", ".join(map(str, g)), crts, "s" if crts > 1 else ""))
    L.append("-" * 72)
    L.append("")
    # Only what this configuration needs: its keyboards, its IDP/CRT sets.
    kb = ["keyboard 1 (left) types on CRT1"]
    if crts >= 2:
        kb.append("keyboard 2 (right) on CRT2")
    if crts >= 3:
        kb.append("either reaches CRT3 with its IDP/CRT SEL at 3")
    if crts == 4:
        kb.append("keyboard 3 (aft) on CRT4")
    L += textwrap.wrap("Keyboards: " + "; ".join(kb) + ".  On a DPS page the digit "
                       "before the time is the GPC driving it, and the box at the foot "
                       "is its IDP.", 78)
    L.append("")
    names = ["GPC%d" % x for x in g]
    gpcs_named = names[0] if n == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    L.append("BEFORE ANY IPL  (every switch is on panelO6)")
    # The GPCs are powered first, as on the vehicle, though the switches drive
    # nothing yet.
    L.append("  a. O6: GENERAL PURPOSE COMPUTER POWER -> ON for %s." % gpcs_named)
    L.append("  b. C2: IDP/CRT %s POWER -> ON, MAJ FUNC -> GNC."
             % ", ".join(str(k) for k in range(1, min(crts, 3) + 1)))
    if crts == 4:
        L.append("     R11: IDP/CRT 4 POWER -> ON, MAJ FUNC -> GNC.")
    L.append("     (\"MDU IS AUTONOMOUS\" goes away.)")
    if crts == 1:
        L.append("  c. C2: LEFT IDP/CRT SEL -> 1.")
    else:
        L.append("  c. C2: LEFT IDP/CRT SEL -> 1, RIGHT IDP/CRT SEL -> 2.")
    L.append("  d. MODE -> HALT for %s." % gpcs_named)
    L.append("")
    if n == 1:
        gpc = g[0]
        L += [
            "IPL GPC%d" % gpc,
            "  1. BFC CRT SELECT -> 1+2, BFC CRT DISPLAY -> ON   (GPCIPL uses CRT1)",
            "  2. IPL SOURCE -> MMU 1",
            "  3. GPC%d column: press and release IPL" % gpc,
            "  4. GPC%d MODE -> STBY" % gpc,
            "     ... the GPCIPL MENU appears on CRT1 and loads the display.  Wait.",
            "  5. On the left keyboard: ITEM 1 EXEC   (the system software loads, ~1 minute;",
            "     the MM1 ACTIVITY lamp flickers red while it reads, green when done)",
            "  6. BFC CRT DISPLAY -> OFF          (after the load, before RUN)",
            "  7. GPC%d MODE -> RUN" % gpc,
            "  8. IPL SOURCE -> OFF               (after RUN)",
            "",
            "TO RE-IPL: IPL SOURCE -> MMU 1, BFC CRT DISPLAY -> ON, MODE -> HALT, O6: IDP 1",
            "LOAD, press IPL, MODE -> STBY, and on from step 4.",
        ]
        return "\n".join(L)
    L.append("IPL THE COMPUTERS ONE AT A TIME: finish each one completely before starting")
    L.append("the next.  IPL SOURCE and BFC CRT SELECT are single switches shared by every")
    L.append("computer, and GPCIPL drives one display: the first CRT named by BFC CRT SELECT.")
    L.append("Every computer loads from MMU 1; the MM1 ACTIVITY lamp is red while the unit is")
    L.append("reading and green when it is idle.")
    L.append("")
    for i, gpc in enumerate(g):
        if i == 0 or crts == 1:
            crt, sel, kb = 1, "1+2", "left"
        else:
            crt, sel, kb = 2, "2+3", "right"
        L.append("IPL GPC%d  (on CRT%d)" % (gpc, crt))
        steps = ["IPL SOURCE -> MMU 1",
                 "BFC CRT SELECT -> %s, BFC CRT DISPLAY -> ON" % sel]
        if i > 0:
            steps.append("O6: IDP %d LOAD  (PASS on GPC%d has loaded that display; without this"
                         "\n      GPC%d's menu never appears, or is drawn over PASS's page)"
                         % (crt, g[0], gpc))
        # PASS User's Guide Table 2-2's order: the load completes in STBY, the
        # CRT is deselected, THEN RUN, and the IPL source comes off last.
        steps += ["GPC%d column: press and release IPL" % gpc,
                  "GPC%d MODE -> STBY" % gpc,
                  "wait for the GPCIPL MENU on CRT%d (\"GPCIPL MENU (1)  %d\"; its clock counts"
                  "\n      up from 000/00:00:00)" % (crt, gpc),
                  "on the %s keyboard: ITEM 1 EXEC  (the system software loads: the MM1"
                  "\n      lamp flickers red)" % kb,
                  "when the MM1 lamp has stayed green (roughly 80 s after ITEM 1 EXEC):"
                  "\n      BFC CRT DISPLAY -> OFF, then GPC%d MODE -> RUN, then IPL SOURCE -> OFF."
                  "\n      GPC%d now runs PASS OPS 0; leave its switches alone from here on.%s"
                  % (gpc, gpc, "" if crt == 1 else
                     "\n      GPC%d takes CRT2 back: both CRTs show its GPC MEMORY page until"
                     " OPS 2." % g[0])]
        for k, st in enumerate(steps, 1):
            L.append("  %d. %s" % (k, st))
        L.append("")
    # The NBAT the verified runs entered.  CRT 1 must go to the first computer:
    # given to another, no OPS 2 page ever appeared on it.
    strings = {2: [1, 1, 2, 2], 3: [1, 1, 3, 2], 4: [1, 2, 3, 4]}[n]
    strings = [g[s - 1] for s in strings]
    rows = [("1", 2, "memory configuration 2 (GN&C)")]
    rows += [(str(2 + k), gpc, "target set: GPC%d" % gpc) for k, gpc in enumerate(g)]
    rows += [(str(7 + k), gpc, "flight-critical string %d -> GPC%d" % (k + 1, gpc))
             for k, gpc in enumerate(strings)]
    rows += [("11", g[0], "payload bus -> GPC%d" % g[0]),
             ("12", g[0], "CRT 1 -> GPC%d   (keep CRT 1 on GPC%d)" % (g[0], g[0])),
             ("13", g[1], "CRT 2 -> GPC%d" % g[1]),
             ("18", g[0], "mass memory 1 -> GPC%d" % g[0]),
             ("19", g[1], "mass memory 2 -> GPC%d" % g[1])]
    if crts >= 3:
        # Not yet entered in any run.  PASS drives at most three CRTs at a
        # time (DPS Workbook USA005350 Rev B), so CRT 4 is left unassigned.
        c3 = g[2] if n >= 3 else g[0]
        rows.append(("14", c3, "CRT 3 -> GPC%d   (not yet tried)" % c3))
    L.append("THE NBAT, on CRT1 with the left keyboard (PASS on GPC%d drives it now).  Each"
             % g[0])
    L.append("line ends in EXEC.")
    for item, val, what in rows:
        L.append("   %-24s %s" % ("ITEM %s + %d EXEC" % (" ".join(item), val), what))
    L += [
        "",
        "THE REDUNDANT SET AND OPS 2",
        "   OPS 2 0 1 PRO",
        "  The computers form their set within seconds, the OPS 2 overlay loads from",
        "  mass memory (about half a minute), and CRT1 shows UNIV PTG (page 2011).",
        "  The CAM stays dark while the set is healthy.  A computer voted out lights",
        "  its column; one that finds itself alone lights its own diagonal.",
    ]
    if crts >= 2:
        L.append("  CRT2 then shows GPC%d's pages (header digit %d), typed on the right keyboard."
                 % (g[1], g[1]))
    if crts >= 3:
        L.append("  CRT3 is typed on whichever forward keyboard has its IDP/CRT SEL at 3.")
    if crts == 4:
        L.append("  CRT4 is typed on the aft keyboard.  PASS drives at most three CRTs at a time,")
        L.append("  so to use it the NBAT must give up CRT3 (ITEM 14) for CRT4 (ITEM 15); not")
        L.append("  yet tried here.")
    return "\n".join(L)


# ---------------------------------------------------------------------------
# Processes

def layout_positions(path):
    """{role: (x, y, w, h)} of the windows a --layout names with a place: where
    each program is started, so that it opens THERE and is not moved there
    afterwards (owner, 2026-10-12: the panels shown late were already in
    place, everything else opened at the desktop's choice and then jumped).
    The layout's numbers carry a window-manager frame offset, so this is
    close, not exact; the restore that follows settles the last few pixels."""
    out = {}
    try:
        with open(path) as fh:
            for w in json.load(fh).get("windows", []):
                if "x" in w and "y" in w and not w.get("min"):
                    out[w["role"]] = (int(w["x"]), int(w["y"]), int(w.get("w") or 0), int(w.get("h") or 0))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return out


def _sigint(signum, frame):
    """THE SESSION LISTENER'S WAKE-UP, NOT A SECOND WAY TO SHUT DOWN.  The
    listener records a command in SESSION and then signals this process; a
    main thread that is polling (a --duration run, the hold) has usually seen
    the command already and moved on, so the signal landed later -- in
    take_snapshot, or past the loop's try -- and went to the outer handler,
    which shuts the whole run down.  A scripted run died that way at its
    third capture (2026-10-16, full-B: 'save mc1-tig' then 'shutting
    down').  So a signal that arrives with a command pending is ignored
    unless the main thread is parked in input(), the one place that needs
    it; Ctrl-C with nothing pending is Ctrl-C."""
    # THE SIGNAL CAN ALSO LAND AFTER THE COMMAND IS TAKEN: under a loaded
    # host the listener is held up between recording it and signalling, the
    # polling main thread takes it and clears it, and the signal then arrived
    # with nothing pending (2026-12-05, a coast lost at its 48th save).  So the
    # listener counts its signals, and one it sent is never mistaken for
    # Ctrl-C.
    if SESSION.get("wakes", 0) > 0:
        SESSION["wakes"] -= 1
        if not SESSION.get("in_input"):
            return
        raise KeyboardInterrupt
    if SESSION["action"] is not None and not SESSION.get("in_input"):
        return
    raise KeyboardInterrupt


class Splash(object):
    """splash.py, in front of everything while the simulation comes up: what it
    is doing and that the user should wait (owner, 2026-10-12: "how can we
    tell the user at startup that he has to wait?").  Any failure -- no
    display, no Tk -- leaves the run as it was."""

    def __init__(self, enabled):
        self.p = None
        if not enabled or (os.name != "nt" and not os.environ.get("DISPLAY")
                           and sys.platform != "darwin"):
            return
        try:
            self.p = subprocess.Popen([sys.executable, os.path.join(HERE, "splash.py")],
                                      stdin=subprocess.PIPE, text=True, bufsize=1,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            self.p = None

    def _say(self, line):
        if self.p is None:
            return
        try:
            self.p.stdin.write(line + "\n")
            self.p.stdin.flush()
        except (OSError, ValueError):
            self.p = None

    def stage(self, text):
        self._say("STAGE " + text)

    def ready(self, text="Everything is up."):
        self._say("READY " + text)
        if self.p is not None:
            try:
                self.p.stdin.close()
            except OSError:
                pass


def start_environmental_audio(launcher, python, env, base):
    if env.get("NSTS_NO_AUDIO") == "1":
        env.pop("NSTS_ENV_AUDIO", None)
        log("environmentalAudio: disabled by NSTS_NO_AUDIO=1")
        return
    script = os.path.abspath(os.path.join(HERE, "..", "environmentalAudio", "environmentalAudio.py"))
    if not os.path.isfile(script):
        env.pop("NSTS_ENV_AUDIO", None)
        log("environmentalAudio: missing %s" % script)
        return
    path = os.path.join(launcher.logs, "environment-%d-%d.jsonl" % (base, time.time_ns()))
    env["NSTS_ENV_AUDIO"] = "1"
    argv = [python, script, "live", "--port-base", str(base), "--station", env["NSTS_STATION"],
            "--record", path, "--parent-stdin", "--wait-for-start"]
    try:
        child = launcher.start("environmentalAudio", argv, HERE, env)
        log("environmentalAudio: waiting for vehicle start, replay log %s" % path)
        return child
    except OSError as exc:
        env.pop("NSTS_ENV_AUDIO", None)
        log("environmentalAudio unavailable: %s" % exc)


class Launcher(object):
    def __init__(self, logs, keep=True):
        self.logs = logs
        self.keep = keep                # False: the programs' output is discarded
        self.procs = []
        self.specs = {}
        self.revived = {}
        # REVIVE MUST NOT RUN WHILE A RESUME IS STOPPING EVERYTHING.  It runs
        # every 5 s on the display watcher's thread, and stop() takes seconds
        # (yaGPC2 alone is given 10): a MEDS2 that stop() had just ended was
        # seen as one that had died, started again with its old arguments,
        # and left out of the new list -- so the restored run had two CRT1s,
        # the stray one fighting the restored one for IDP1 (owner,
        # 2026-11-14).  stop() holds this and forgets the stopped programs'
        # specs, so revive() neither overlaps it nor finds anything after it.
        self.lock = threading.RLock()

    def start(self, name, argv, cwd, env=None, pass_fds=(), stdin_text=None):
        """stdin_text, if given, is written to the child's standard input,
        which is then closed. Only the audio lifetime pipe stays open."""
        path = os.path.join(self.logs, name + ".log") if self.keep else os.devnull
        fh = open(path, "w")
        kw = {}
        if pass_fds:
            kw["pass_fds"] = pass_fds
        if os.name == "posix":
            kw["start_new_session"] = True          # its own group, so it can be killed whole
        else:
            # Its own group here too, which on Windows means the terminal's
            # Ctrl-C does not reach it: this program stops the children, in
            # its own order.
            kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        p = subprocess.Popen(argv, cwd=cwd, env=env, stdout=fh, stderr=subprocess.STDOUT,
                             stdin=(subprocess.DEVNULL if stdin_text is None and name != "environmentalAudio"
                                    else subprocess.PIPE), **kw)
        if stdin_text is not None:
            try:
                p.stdin.write(stdin_text.encode())
                p.stdin.close()
            except OSError:
                pass                # it has gone already, and its log says why
        with self.lock:
            self.procs.append((name, p, fh))
            self.specs[name] = (argv, cwd, env, pass_fds)
        log("%-9s started (pid %d%s)" % (name, p.pid, ", log %s" % path if self.keep else ""))
        return p

    def revive(self, prefix="meds", limit=5):
        """Start again any display process (MEDS2: meds1, meds2, meds-afd1...)
        that has exited, appending to its log.

        A DISPLAY'S PROCESS HOLDS ITS IDP, and every snapshot needs every
        IDP's state: a CRT2 process that went away 30 s into an unattended
        overnight run made each of the driver's captures fail, and the driver
        stopped the whole run when it came to restart from one
        (owner, 2026-10-13).  A revived process comes up as a fresh one --
        its IDP powered off, as at the start -- and the log says so."""
        with self.lock:
            self._revive(prefix, limit)

    def _revive(self, prefix, limit):
        for entry in list(self.procs):
            name, p, fh = entry
            if not name.startswith(prefix) or p.poll() is None or name not in self.specs:
                continue
            if self.revived.get(name, 0) >= limit:
                continue
            self.revived[name] = self.revived.get(name, 0) + 1
            argv, cwd, env, pass_fds = self.specs[name]
            try:
                fh2 = open(os.path.join(self.logs, name + ".log") if self.keep else os.devnull, "a")
                fh2.write("\n=== %s had exited (code %s); started again by simulatePASS (%d of %d) ===\n"
                          % (name, p.returncode, self.revived[name], limit))
                fh2.flush()
                kw = {"pass_fds": pass_fds} if pass_fds else {}
                if os.name == "posix":
                    kw["start_new_session"] = True
                else:                       # as start() does
                    kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                q = subprocess.Popen(argv, cwd=cwd, env=env, stdout=fh2, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, **kw)
            except OSError as e:
                log("%s had exited and could not be started again: %s" % (name, e))
                continue
            try:
                self.procs[self.procs.index(entry)] = (name, q, fh2)
            except ValueError:
                pass
            log("%-9s had exited (code %s): started again (pid %d)" % (name, p.returncode, q.pid))

    def stop(self, keep=()):
        """Stop the children, except any whose name is in `keep`.

        A RESUME KEEPS THE MANAGER.  It is the window the person just clicked
        Restore in, and taking it down and putting it back would lose what is
        typed in its path boxes and make the click look like a crash.  It is
        also a sibling, not a parent, so nothing else depends on it going.
        """
        with self.lock:
            self._stop(keep)

    def _stop(self, keep):
        for name, p, fh in self.procs:
            if name not in keep:
                self.specs.pop(name, None)      # nothing for revive() to restart
        kept = [e for e in self.procs if e[0] in keep]
        self.procs = [e for e in self.procs if e[0] not in keep]
        # yaGPC2 first, with SIGINT: that is the signal it treats as the end of
        # a run, printing its stop reason and device reports.  A TERM kills it
        # before it can.  Then everything else.
        for name, p, fh in self.procs:
            if name == "yaGPC2" and p.poll() is None:
                try:
                    signal_gpc(p, "SIGINT")
                except OSError:
                    pass
                deadline = time.time() + 10
                while p.poll() is None and time.time() < deadline:
                    time.sleep(0.1)
        for name, p, fh in self.procs:
            if name == "environmentalAudio" and p.poll() is None:
                # EOF also reaches the audio observer if this parent crashes.
                try:
                    p.stdin.close()
                    p.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        for name, p, fh in reversed(self.procs):
            if p.poll() is None:
                try:
                    if os.name == "posix":
                        os.killpg(p.pid, signal.SIGTERM)
                    else:
                        win_stop_tree(p.pid, force=False)
                except OSError:
                    pass
        deadline = time.time() + 5
        for name, p, fh in self.procs:
            while p.poll() is None and time.time() < deadline:
                time.sleep(0.1)
            if p.poll() is None:
                try:
                    if os.name == "posix":
                        os.killpg(p.pid, signal.SIGKILL)
                    else:
                        win_stop_tree(p.pid, force=True)
                except OSError:
                    pass
            fh.close()
        self.procs = kept


def signal_gpc(gpc, name):
    """Send yaGPC2 "SIGINT" (end the run in good order) or "SIGUSR1" (take a
    snapshot).  Raises OSError if it cannot be delivered.

    On Windows neither is a signal that one process can send another, so the
    emulator listens for each as a named event instead; see procinfo.py."""
    if os.name == "posix":
        gpc.send_signal(getattr(signal, name))
    elif not procinfo.send_signal(gpc.pid, name):
        raise OSError("no emulator with pid %d is listening for %s" % (gpc.pid, name))


def win_stop_tree(pid, force):
    """Windows: stop a child and everything it started.

    A TREE, because a program started from a virtual environment is two
    processes -- venv's python.exe starts the real interpreter and waits for
    it -- and there is no process group to kill them by.  Asked first
    (taskkill without /F closes a program's windows, as clicking their close
    buttons would, so it ends in its own way), then made to."""
    subprocess.run(["taskkill", "/PID", str(pid), "/T"] + (["/F"] if force else []),
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


# WHAT THE CONTROL PORT ASKED FOR, read by the main thread.
#
# The listener cannot do the work itself.  A resume stops and restarts every
# child, and the thread holding those handles is the main one, parked in
# input(); a restart driven from a listener thread would race it.  So the
# listener records the request and wakes the main thread with SIGINT, which is
# already the "stop what you are doing" path here -- main tells the two apart
# by looking at this.
SESSION = {"action": None, "dir": None, "cancel": False, "go": False}


def session_listener(port_base, stop_event):
    """Thread: 'save DIR', 'save-and-quit DIR', 'resume DIR' and 'quit' from
    manager.py, on port base + 93."""
    try:
        sock = crewscript.session_receiver(port_base)
    except OSError as e:
        log("cannot listen for session commands: %s" % e)
        return
    sock.settimeout(0.5)
    log("session commands on port %d ('save DIR', 'save-and-quit DIR', "
        "'resume DIR', 'rate X', 'patch FILE', 'go', 'quit')" % (port_base + crewscript.SESSION_OFFSET))
    while not stop_event.is_set():
        try:
            data, _ = sock.recvfrom(4096)
        except socket.timeout:
            continue
        except OSError:
            return
        text = data.decode("utf-8", errors="replace").strip()
        word, _, rest = text.partition(" ")
        word, rest = word.lower(), rest.strip()
        if word == "go":
            # --hold-start: the windows are up and placed; start the vehicle
            SESSION["go"] = True
            log("session command: go")
            continue
        if word == "cancel":
            # A FLAG, AND NO SIGNAL.  The main thread is not parked in
            # input() when this arrives -- it is inside take_snapshot,
            # waiting for files -- so interrupting it would land in the wrong
            # place entirely.  The wait polls this instead.
            SESSION["cancel"] = True
            log("session command: cancel")
            continue
        if word == "rate":
            # SIMULATED SECONDS PER WALL SECOND, changed while the vehicle
            # runs: yaGPC2's pacer reads YAGPC_RATE_FILE twice a second and
            # re-origins its clocks on a change (rtpacer.c rate_poll).  Fast
            # through quiet stretches, 1 where there is something to watch.
            try:
                v = float(rest)
                if not v >= 0.0:            # 0 HOLDS THE MACHINE (rtpacer.c: a pause; any positive rate carries on from the same instant)
                    raise ValueError
                with open(SESSION["ratefile"], "w") as fh:
                    fh.write("%g\n" % v)
                log("session command: rate %g" % v)
            except (ValueError, KeyError, OSError) as e:
                log("session command rate %r not taken: %s" % (rest, e))
            continue
        if word == "patch":
            # A LIVE MEMORY PATCH of every computer: the request file `rest` (ADDR WAS NEW lines, see run.c) is put in
            # yaGPC2's snapshot directory and yaGPC2 signalled as for a snapshot, which it takes for a patch because
            # the file is there.  The answer is `rest`.result: "ok WRITTEN SAME OTHER" summed over the computers, or
            # "failed WHY".
            result = "failed no emulator running"
            try:
                gpc, stage, ids = SESSION["gpc_fn"](), SESSION["staging"], SESSION["gpcs"]
                req = os.path.join(stage, "patch.request")
                done = [os.path.join(stage, "patch.done.%d" % g) for g in ids]
                for f in done:
                    if os.path.exists(f):
                        os.unlink(f)
                shutil.copyfile(rest, req)
                signal_gpc(gpc, "SIGUSR1")
                deadline = time.time() + 60
                while time.time() < deadline and not all(os.path.isfile(f) and os.path.getsize(f) > 0 for f in done):
                    time.sleep(0.1)
                if all(os.path.isfile(f) and os.path.getsize(f) > 0 for f in done):
                    tot = [0, 0, 0]
                    for f in done:
                        for i, v in enumerate(open(f).read().split()[:3]):
                            tot[i] += int(v)
                    result = "ok %d %d %d" % tuple(tot)
                else:
                    result = "failed the computers did not answer in 60 s"
                for f in done + [req]:
                    if os.path.exists(f):
                        os.unlink(f)
            except (OSError, KeyError, ValueError) as e:
                result = "failed %s" % e
            log("session command: patch %s -> %s" % (rest, result))
            try:
                with open(rest + ".result", "w") as fh:
                    fh.write(result + "\n")
            except OSError:
                pass
            continue
        if word not in ("save", "save-and-quit", "resume", "quit"):
            log("session command not understood: %r" % text)
            continue
        if word != "quit" and not rest:
            log("session command %s needs a directory" % word)
            continue
        if os.name != "nt":
            SESSION["wakes"] = SESSION.get("wakes", 0) + 1        # counted before the command can be seen (_sigint)
        SESSION["action"], SESSION["dir"] = word, rest
        log("session command: %s %s" % (word, rest))
        if os.name == "nt":
            # NOT ON WINDOWS, where os.kill with anything but a console
            # event is TerminateProcess: it would end this program on the
            # spot, children still running.  The main thread is not parked in
            # input() there; it looks at SESSION itself (wait_for_enter).
            continue
        try:
            os.kill(os.getpid(), signal.SIGINT)
        except OSError:
            SESSION["wakes"] -= 1


def in_foreground():
    """Whether this process may touch its terminal without being STOPPED.

    A BACKGROUND JOB (`simulatePASS.py ... &`, or Ctrl-Z then `bg`) that
    reads its terminal is sent SIGTTIN, and one that sets its modes is sent
    SIGTTOU; either stops the whole process, the session listener thread
    included.  So End Simulation in the Manager went through all of its
    motions, the 'quit' sat unread in the socket, and the run ended only
    when the job was brought back with `fg` (owner, 2026-11-14)."""
    try:
        return os.tcgetpgrp(sys.stdin.fileno()) == os.getpgrp()
    except (OSError, AttributeError, ValueError):
        return False


def tty_wait_for_enter():
    """POSIX with a terminal: return when Enter is pressed there, or when the
    session listener has left a request in SESSION.  Raises EOFError on
    Ctrl-D, as input() does.

    In place of input(), which a background job cannot call without being
    stopped (in_foreground).  The terminal is read only while this is the
    foreground job; otherwise this only watches SESSION, and a job moved
    with `fg` or `bg` is followed within half a second."""
    import select
    fd = sys.stdin.fileno()
    while SESSION["action"] is None:
        if not in_foreground():
            time.sleep(0.5)
        elif select.select([fd], [], [], 0.5)[0]:
            got = os.read(fd, 4096)
            if not got:
                raise EOFError
            if b"\n" in got or b"\r" in got:
                return


def win_wait_for_enter():
    """Windows: return when Enter is pressed at the console, or when the
    session listener has left a request in SESSION.  Raises EOFError if
    there is no console to press it at, as input() does.

    In place of input(), which cannot be woken there: the listener has no
    signal to send that would break a console read without ending the
    process, so this looks for a key and for a request by turns."""
    import msvcrt
    if not sys.stdin or not sys.stdin.isatty():
        raise EOFError
    while SESSION["action"] is None:
        if msvcrt.kbhit():
            if msvcrt.getwch() in ("\r", "\n"):
                return
        else:
            time.sleep(0.1)


def snapshot_shortfall(snapdir, gpcs, crts):
    """What a snapshot is missing, in words, or "" if it is whole.

    SAVING REFUSES TO MAKE AN INCOMPLETE ONE; RESTORING USED TO LOAD ONE
    WITHOUT SAYING SO.  A snapshot with no display state comes back as a
    vehicle whose screens are blank, MEDS2 notes it in a log nobody is
    reading, and the person who pressed Restore is left to work out from the
    screens that the snapshot never had them -- which is the same class of
    silent partial restore as the protect map, found the same way.

    Not a refusal.  An older snapshot is still worth restoring for what it
    does hold; what it must not do is arrive looking complete.
    """
    missing = []
    for g in gpcs:
        # THE PROTECT MAP COUNTS.  A machine restored without it runs with no
        # store protection and PASS puts up a continuous X'0503' Instruction
        # Monitor storm -- a failure that looks like a flight-software defect
        # and is a missing file.  It was not checked here, so a snapshot
        # lacking it announced itself as whole.
        for f in ("gpc%d.json" % g, "gpc%d.mem.bin" % g,
                  "gpc%d.json.protect.bin" % g):
            if not os.path.isfile(os.path.join(snapdir, f)):
                missing.append(f)
    # THE VEHICLE'S OWN DEVICES.  A capture without these restores computers
    # into a vehicle whose mass memory, intercomputer buses and timing unit
    # start from nothing, which is not the vehicle that was captured.
    # BUT ONLY THE DEVICES THIS VEHICLE HAS.  One computer has no intercomputer
    # bus (see the --mmu-model choice in main), and used to have one mass memory,
    # so a one-GPC capture made before 2026-11-20 has no icc.json or mmu2.json (a one-GPC run now carries both
    # mass memories, and a newer capture has mmu2.json, but an older one still restores: the unit starts
    # fresh from the tape), and demanding
    # them called every one-GPC snapshot incomplete (owner, 2026-11-14).
    devices = ["mmu1.json", "mtu.json"]
    if len(gpcs) > 1:
        devices += ["icc.json", "mmu2.json"]
    for f in devices:
        if not os.path.isfile(os.path.join(snapdir, f)):
            missing.append(f)
    for n in range(1, crts + 1):
        for f in crewscript.idp_snapshot_files(n):
            if not os.path.isfile(os.path.join(snapdir, f)):
                missing.append(f)
    if not os.path.isfile(os.path.join(snapdir, "panel.json")):
        missing.append("panel.json")
    if not missing:
        return ""
    idp = [m for m in missing if m.startswith("idp")]
    if len(idp) == len(missing):
        return ("it has no display state, so the screens will come up blank "
                "and stay blank -- PASS rewrites the changing fields but the "
                "format itself arrives only at DEU load time.  It was taken "
                "before snapshots carried the displays.")
    return "it is missing " + ", ".join(missing)


SEVENZ_MAGIC = b"7z\xbc\xaf\x27\x1c"
TAPE_PASSWORD = None            # asked for once, for an encrypted volume

# EVERY IDP RUNS IN A PROCESS OF ITS OWN, NOT IN ITS WINDOW'S.  An IDP answers the computer's polls within about 5 ms
# (the IOP's receive time-out); a window draws with software rendering, in Python, in the same process, and the poll
# reply waits behind the drawing: on a Raspberry Pi 5 CRT2's replies averaged 49 ms and reached 201 ms in a TAL
# (13 expired, 8 x I/O ERROR CRT2), on Linux at 2X one CRT3 first poll was missed, and the AFD display was split out
# for the same reason in October (post3, 2026-10-10).  The windows talk to their IDP over the MEDS bus either way.
# NSTS_COUPLED_IDPS=1 puts each IDP back in its window's process.
SPLIT_IDPS = not os.environ.get("NSTS_COUPLED_IDPS")


def tape_is_archive(path):
    """Whether this volume is an encrypted 7-Zip archive rather than a bare
    .mmv -- by extension, as the owner asked, or by signature, because a
    renamed archive is still an archive."""
    if path.lower().endswith(".7z"):
        return True
    try:
        with open(path, "rb") as fh:
            return fh.read(6) == SEVENZ_MAGIC
    except OSError:
        return False


def tape_password(path):
    """The password for an encrypted volume, asked for once.

    ASKED HERE RATHER THAN IN THE EMULATOR, even though the emulator can ask
    too.  This is the program with a terminal: it launches yaGPC2 with its
    standard input on /dev/null, so a prompt down there reaches nobody unless
    /dev/tty happens to be openable.  Asking once here also means asking ONCE
    for a vehicle whose two mass memories are the same archive."""
    global TAPE_PASSWORD
    if TAPE_PASSWORD is None:
        env = os.environ.get("YAGPC_TAPE_PASSWORD")
        if not env:
            sys.path.insert(0, os.path.join(YAGPC_DIR, "tools"))
            import snapshot_bundle
            env = snapshot_bundle.dev_password(path)        # developers' environment; falls back to the prompt
        if env:
            TAPE_PASSWORD = env
        else:
            TAPE_PASSWORD = getpass.getpass(
                "password for %s: " % os.path.basename(path))
    return TAPE_PASSWORD


def sevenzip():
    """The 7z program: on the PATH if it is there, and otherwise, on Windows,
    where 7-Zip's installer puts it -- which is not on the PATH.  yaGPC2 looks
    in the same places (volsource.c)."""
    found = shutil.which("7z")
    if found or os.name != "nt":
        return found or "7z"
    for var in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        exe = os.path.join(os.environ.get(var, ""), "7-Zip", "7z.exe")
        if os.path.isfile(exe):
            return exe
    return "7z"


def tape_digest(path):
    """SHA-256 of a volume, or None if it cannot be read.

    OF THE FLIGHT SOFTWARE, NOT OF THE FILE.  A snapshot records this so a
    restore can refuse a vehicle that never existed (see
    snapshot_tape_problem), and the thing that has to match is the VOLUME --
    so an encrypted archive is digested by what it contains.  Otherwise
    encrypting a tape would silently invalidate every snapshot ever taken
    with it, and two archives of one volume would not match each other."""
    try:
        h = hashlib.sha256()
        if tape_is_archive(path):
            pw = tape_password(path)
            proc = subprocess.Popen([sevenzip(), "x", "-so", "--", path],
                                    stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL)
            proc.stdin.write((pw + "\n").encode())
            proc.stdin.close()
            for chunk in iter(lambda: proc.stdout.read(1 << 20), b""):
                h.update(chunk)
            proc.stdout.close()
            if proc.wait() != 0:
                return None
            return h.hexdigest()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except (OSError, FileNotFoundError):
        return None


def snapshot_forced(snapdir):
    """What capture.json says about how this snapshot was taken, or "".

    A capture is deferred while the machines disagree about their I/O and,
    after SNAPSHOT_RETRY_MAX tries, taken anyway -- which the emulator says on
    stderr at the time and nothing has recorded since.  Months later a capture
    that was forced looks exactly like one that was not, which is the very
    difference ledger #180 is trying to find between captures that restore
    cleanly and captures that vote.
    """
    try:
        with open(os.path.join(snapdir, "capture.json")) as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return ""
    if not d.get("forced"):
        return ""
    why = str(d.get("why", "")).strip()
    return ("it was FORCED after %d deferrals -- the set never agreed about "
            "its I/O%s.  It may vote on restore; see ledger #180."
            % (int(d.get("retries", 0)), (" (%s)" % why) if why else ""))


# STS-134's liftoff, the zero of the flight's MET (fly_rndz134.MET_ZERO_UNIX).
STS134_MET_ZERO_UNIX = 1305550587.994


def restore_environment(snapdir, env):
    """What a restored vehicle needs in its environment that the snapshot does
    not carry, set in `env`.

    A snapshot with vehdyn.json was taken with the vehicle and device models
    on, and restoring it without them gives the vehicle no truth: the
    portviews dark, O3 and its MET dead, every C&W and RCS/OMS lamp lit,
    because nothing answers the flight software's MDM reads (owner,
    2026-10-13, on the rendezvous snapshots).  So they are switched on.  MET
    counts from `metEpoch` in vehicle.json where the snapshot has it (taken by
    this program from 2026-10-13), else from STS-134's liftoff for a snapshot
    taken in its flight window; the environment's own value wins."""
    if not os.path.isfile(os.path.join(snapdir, "vehdyn.json")):
        return
    said = []
    for k in ("YAGPC_VEHDYN", "YAGPC_MDM_DEVICES"):
        if env.get(k) != "1":
            env[k] = "1"
            said.append(k + "=1")
    if not env.get("YAGPC_MTU_MET_EPOCH"):
        met = None
        try:
            with open(os.path.join(snapdir, "vehicle.json")) as fh:
                v = json.load(fh)
            met = v.get("metEpoch")
            if met is None and v.get("epoch") is not None:
                e = float(v["epoch"])
                # the window of STS-134's flight, 2011-05-16 to 2011-05-31
                if 1305550000 <= e <= 1306800000:
                    met = STS134_MET_ZERO_UNIX
        except (OSError, ValueError, TypeError):
            met = None
        if met is not None:
            env["YAGPC_MTU_MET_EPOCH"] = "%.3f" % float(met)
            said.append("YAGPC_MTU_MET_EPOCH=%.3f" % float(met))
    if said:
        log("restore: %s needs the vehicle model on; set %s" % (os.path.basename(snapdir.rstrip("/")),
                                                              ", ".join(said)))


def seeded_idps(snapdir, logs, crts):
    """A copy of `snapdir` in which every IDP a CRT here needs is loaded, if
    any is not; else `snapdir` itself.

    The snapshot is not changed: the copy goes under the run's logs.  This is
    fly_rndz134.seed_idp4's method, and the reason is gpc-causes #294/#197:
    PASS loads an IDP only in OPS 0 after its IPL, in payload ops 9 or in
    SM2/SM4, so a unit powered later (CRT 2's PFD in the ascent runs; CRT 4
    for the aft station) polls for ever, and a capture of it carries that --
    CRT 2 came back showing a page's foreground and no background (a unit with
    no formats).  IDP 1's loaded state, as IDP k, is the state the unit would
    have had when the vehicle was loaded before launch.  An IDP that is
    powered and not loaded is repaired, and IDP 4 is also powered when
    `crts` reaches 4; one that is off, or already loaded, is left alone."""
    pj = os.path.join(snapdir, "panel.json")
    src = os.path.join(snapdir, "idp1.json")
    if not (os.path.isfile(pj) and os.path.isfile(src)):
        return snapdir
    try:
        panel = json.load(open(pj))
        base = json.load(open(src))
    except (OSError, ValueError):
        return snapdir
    if not base.get("ipled"):
        return snapdir
    power = list(panel.get("idp_power") or [])
    while len(power) < 4:
        power.append("OFF")
    todo = []
    for k in (2, 3, 4):
        jf = os.path.join(snapdir, "idp%d.json" % k)
        try:
            cur = json.load(open(jf))
        except (OSError, ValueError):
            cur = {}
        loaded = cur.get("ipled") and cur.get("formatsLoaded") is not False
        if power[k - 1] == "ON" and not loaded:
            todo.append((k, cur))
        elif power[k - 1] != "ON" and os.environ.get("NSTS_NO_HIDDEN_IDPS") is None:
            # ALL FOUR UNITS EXIST (see the hidden host in main): one that a capture shows off, because the run
            # that took it drew fewer CRTs, is put back powered and loaded, as the vehicle has it before launch
            todo.append((k, cur))
        elif k == 4 and crts >= 4 and power[3] != "ON":
            todo.append((k, cur))
    if not todo:
        return snapdir
    import shutil
    dest = os.path.join(logs, "restored", os.path.basename(snapdir.rstrip("/")))
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copytree(snapdir, dest)
    for k, cur in todo:
        st = dict(base)
        # keyboard 3 is wired to IDP 4 alone; the others keep their own
        st.update(id="IDP%d" % k, deuId=k, kybdSel=0 if k == 4 else cur.get("kybdSel", k))
        with open(os.path.join(dest, "idp%d.json" % k), "w") as fh:
            json.dump(st, fh)
        shutil.copyfile(os.path.join(dest, "idp1.mem.bin"), os.path.join(dest, "idp%d.mem.bin" % k))
        power[k - 1] = "ON"
    panel["idp_power"] = power
    with open(os.path.join(dest, "panel.json"), "w") as fh:
        json.dump(panel, fh)
    log("restore: IDP %s loaded from IDP 1's state in a copy of the snapshot (%s)"
        % (", ".join(str(k) for k, _ in todo), dest))
    return dest


def snapshot_from_archive(spec):
    """ARCHIVE.7z::SET/NAME -> a temporary directory holding that snapshot (removed at exit), taken out of the
    encrypted snapshot set by tools/snapshot_bundle.py, with the password asked for as for the tapes."""
    archive, _, name = spec.partition("::")
    sys.path.insert(0, os.path.join(YAGPC_DIR, "tools"))
    import snapshot_bundle
    where = tempfile.mkdtemp(prefix="snapshot-")
    atexit.register(shutil.rmtree, where, True)
    pw = (os.environ.get("YAGPC_TAPE_PASSWORD") or snapshot_bundle.dev_password(archive)
          or snapshot_bundle.getpass.getpass("snapshot set password: "))
    return snapshot_bundle.extract_one(archive, name, where, pw)


def snapshot_tape_problem(snapdir, tape, ignore_digest=False):
    """Whether `tape` is the mass memory `snapdir` was taken with: None if it
    is, ("warn", why) if the snapshot does not say, ("fail", why) if it is not.

    THE MASS MEMORY IS PART OF THE VEHICLE.  A restore used to attach none,
    on the reasoning that a restored machine is past its IPL -- but PASS
    reads mass memory for every OPS transition, not only at IPL, and a crew
    can re-IPL any computer.  So the restored vehicle needs the volume it was
    flying with, and another volume under the same memory image is a vehicle
    that never existed: refused, not degraded.

    A snapshot may name more than one volume it runs with: `tapeSha256Also`
    in vehicle.json lists the digests of other volumes it is known to work
    with (tools/stamp_snapshots.py writes it, after checking the volumes), so
    one snapshot set can serve, say, the OPS 2-only tier and the full tier.
    `ignore_digest` (--ignore-tape-digest) turns a refusal into a warning, at
    the user's own risk: the resident memory is the snapshot's, while every
    later OPS load reads THIS volume."""
    try:
        with open(os.path.join(snapdir, "vehicle.json")) as fh:
            v = json.load(fh)
    except (OSError, ValueError):
        v = {}
    want = v.get("tapeSha256")
    if not os.path.isfile(tape):
        return ("fail", "the volume %s does not exist" % tape)
    if not want:
        return ("warn", "it does not record which volume it was taken with "
                        "(taken before snapshots did); assuming %s"
                        % os.path.basename(tape))
    have = tape_digest(tape)
    if have != want and have not in (v.get("tapeSha256Also") or []):
        why = ("it was taken with %s (sha256 %s...) and this run's "
               "volume is %s (sha256 %s...)"
               % (os.path.basename(v.get("tape", "?")), want[:12],
                  os.path.basename(tape), (have or "unreadable")[:12]))
        if ignore_digest and have:
            return ("warn", "IGNORING THE MISMATCH (--ignore-tape-digest), at "
                            "your own risk: " + why)
        return ("fail", why)
    return None


# How far the vehicle's GMT is from the wall clock: zero unless
# --date-time-epoch moved it, and then what a capture must add to the wall
# time it records so that a restore resumes at the vehicle's GMT.
EPOCH_SHIFT = 0.0


def parse_epoch(text):
    """--date-time-epoch: Unix seconds, or a UTC date and time."""
    try:
        return float(text)
    except ValueError:
        import calendar
        return float(calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%S")))


def saved_epoch(snapdir):
    """The wall-clock epoch a snapshot was taken at, or None.

    Handed back to yaGPC2 as --date-time-epoch so the MEDS header clock
    CONTINUES across a restore instead of restarting.  It is the one piece of
    wall-clock time a snapshot is allowed to carry: everything inside the
    machine travels as a duration and is rebased on load, but the time of day
    is not a duration -- it is what the crew reads.
    """
    # THE VEHICLE'S OWN GMT where yaGPC2 recorded it (capture.json gmtUnix):
    # the time of day the timing unit was reporting.  The wall-clock epoch
    # below equals it only while simulated time keeps exact pace with real
    # time; any lag would move a restored vehicle's GMT -- the flight
    # software's and the truth state's -- ahead of where both had been, and
    # with a --date-time-epoch run the wall clock is not the vehicle's at all.
    try:
        with open(os.path.join(snapdir, "capture.json")) as fh:
            return float(json.load(fh)["gmtUnix"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        with open(os.path.join(snapdir, "vehicle.json")) as fh:
            return float(json.load(fh)["epoch"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def take_snapshot(staging, target, gpc, port_base, gpcs, crts=0, idps=(),
                  expect_panel=True, timeout=20.0, tape=None):
    """Bring the vehicle to a stand, write it, and say whether it worked.

    EVERYTHING IS WRITTEN TO `staging` AND SWAPPED IN AT THE END, for two
    reasons that turned out to be the same reason.

    yaGPC2's --snapshot directory is fixed when it starts, and the Save
    button names a directory when it is pressed; those need not be the same,
    and if they are not then nothing arrives where this is watching and every
    save fails.  So the emulator always writes to the one place it was told
    about, and this moves the result to wherever the save asked.

    That also stops a FAILED save destroying the last good one.  The files
    have to be cleared before the capture, or a stale file from an earlier
    save passes for a fresh one that never arrived -- but clearing the TARGET
    is how a failure took a perfectly good snapshot with it.  Clearing the
    staging directory instead costs nothing and leaves the target untouched
    until there is a complete set to put there.

    yaGPC2 does its own half on SIGUSR1: every computer parks at the
    rendezvous, each writes its own gpc<N> pair, and they all resume.  The
    panel writes its switches over its control port.  Both are asynchronous,
    so this waits for the FILES rather than for the signals -- a save that
    reports success without checking is how a half-written snapshot becomes a
    restore that silently comes up wrong.
    """
    target = os.path.abspath(target)
    try:
        shutil.rmtree(staging, ignore_errors=True)
        os.makedirs(staging, exist_ok=True)
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    except OSError as e:
        log("snapshot: cannot prepare %s: %s" % (staging, e))
        return False, "cannot prepare %s: %s" % (staging, e)

    want = []
    for g in gpcs:
        want += [os.path.join(staging, "gpc%d.json" % g),
                 os.path.join(staging, "gpc%d.mem.bin" % g)]
    panel_json = os.path.join(staging, "panel.json")
    if expect_panel:
        want.append(panel_json)
    # THE DISPLAYS.  Display memory IS the picture: the static format arrives
    # once, at DEU load time, so a restore that leaves PASS to repaint gets
    # the live numbers over an empty screen -- gpc-causes #174.
    for n in idps:
        want += [os.path.join(staging, f)
                 for f in crewscript.idp_snapshot_files(n)]

    # WHO HAS TO BE THERE, CHECKED BEFORE ANYTHING IS ASKED FOR.
    #
    # Without this the failures are silent for twenty seconds and then blame
    # the wrong thing.  Signalling a child that has exited but not been reaped
    # raises NOTHING -- measured -- so a dead emulator produced no files and
    # was reported as "the emulator may be reading a bootstrap off the tape".
    # A closed crew panel was reported only as "missing panel.json", which
    # does not say that the window someone shut is the reason.
    #
    # Both are fatal to a snapshot rather than untidy.  A capture with no
    # gpc<N> pair is not a machine; a capture with no panel.json cannot be
    # restored, because a panel brought up without one comes up with its
    # defaults -- POWER OFF and MODE HALT -- and halts the vehicle it was
    # restored beside.
    if gpc.poll() is not None:
        why = ("the emulator is not running (it exited with code %s), so "
               "there is nothing to capture" % gpc.returncode)
        log("snapshot: %s" % why)
        return False, why
    if expect_panel:
        up = {name for name, _pid in running_programs(port_base)}
        if up and "panelO6.py" not in up:
            why = ("the crew panel is not running, and without its switch "
                   "positions a restored vehicle would come up HALTED")
            log("snapshot: %s" % why)
            return False, why

    epoch = time.time() + EPOCH_SHIFT
    try:
        signal_gpc(gpc, "SIGUSR1")
    except OSError as e:
        log("snapshot: cannot signal yaGPC2: %s" % e)
        return False, "cannot signal yaGPC2: %s" % e
    crewscript.send_control("save " + panel_json, port_base)
    # One datagram to every MEDS2 on this port base; each writes the units it
    # actually owns, so the set is complete between them.
    if idps:
        crewscript.send_meds("save " + staging, port_base)

    # EVERY PART OF THE VEHICLE WRITES AT ITS OWN PACE, so the only honest
    # measure of how far along a save is, is how many of the files it needs
    # have arrived.  Reported as they land, because twenty seconds of nothing
    # is indistinguishable from a save that has already died.
    def arrived():
        return sum(1 for w in want
                   if os.path.isfile(w) and os.path.getsize(w) > 0)

    SESSION["cancel"] = False
    total, seen = len(want), -1
    crewscript.send_result("progress save 0 %d" % total, port_base)
    deadline = time.time() + timeout
    cancelled = False
    while time.time() < deadline:
        now = arrived()
        if now != seen:
            seen = now
            crewscript.send_result("progress save %d %d" % (now, total), port_base)
        if now == total:
            break
        if SESSION["cancel"]:
            cancelled = True
            break
        time.sleep(0.2)
    if cancelled:
        SESSION["cancel"] = False
        shutil.rmtree(staging, ignore_errors=True)
        log("snapshot: CANCELLED after %d of %d file(s); %s is untouched"
            % (seen, total, target))
        return False, ("cancelled after %d of %d file(s).  Nothing was written "
                       "and the previous snapshot, if any, is untouched."
                       % (seen, total))
    missing = [os.path.basename(w) for w in want
               if not (os.path.isfile(w) and os.path.getsize(w) > 0)]
    if missing:
        why = ("nothing was written at all -- the emulator may be reading a "
               "bootstrap off the tape, which cannot be captured"
               if len(missing) == len(want) else
               "missing " + ", ".join(missing))
        log("snapshot: INCOMPLETE after %.0f s -- %s; NOT usable.  %s is "
            "untouched." % (timeout, why, target))
        return False, why

    # WHERE THE WINDOWS WERE, saved with everything else.
    #
    # Restoring a vehicle and then having to place its windows by hand is an
    # extra step for something the snapshot already knew: at the instant of
    # the save, every window was somewhere, and that is as much part of "how
    # it was" as the registers are.  It also means a snapshot does not depend
    # on a separate .layout file that may have moved on since.
    #
    # Best-effort: this needs wmctrl, and a run without it should still be
    # able to save.
    try:
        n = windowLayout.save_layout(os.path.join(staging, "layout.json"),
                                     log=lambda _t: None,
                                     only_pids=windowLayout.run_pids(os.getpid(), port_base))
        log("snapshot: %d window position(s) recorded" % n)
    except Exception as e:                      # wmctrl missing, X gone, ...
        log("snapshot: window positions not recorded (%s)" % e)

    with open(os.path.join(staging, "vehicle.json"), "w") as fh:
        # AND THE VOLUME, by content: a restore attaches the same one and
        # refuses any other (snapshot_tape_problem).
        json.dump({"epoch": epoch, "gpcs": list(gpcs),
                   "taken": time.strftime("%Y-%m-%d %H:%M:%S",
                                          time.localtime(epoch)),
                   "tape": tape,
                   "tapeSha256": tape_digest(tape) if tape else None,
                   "metEpoch": (float(SESSION["met_epoch"])
                                if SESSION.get("met_epoch") else None)},
                  fh, indent=1)
        fh.write("\n")

    # INTO PLACE, and only now.  Built beside the target so the two renames
    # are within one directory, then the old one is dropped -- so the target
    # is either the snapshot that was there before or the one just taken, and
    # at no point a mixture of the two.
    incoming, previous = target + ".incoming", target + ".previous"
    try:
        shutil.rmtree(incoming, ignore_errors=True)
        shutil.rmtree(previous, ignore_errors=True)
        os.makedirs(incoming)
        # Everything, not just the files waited for: ageharness writes a
        # <name>.protect.bin beside each state file and a restore needs it.
        for name in sorted(os.listdir(staging)):
            shutil.move(os.path.join(staging, name),
                        os.path.join(incoming, name))
        if os.path.isdir(target):
            os.rename(target, previous)
        os.rename(incoming, target)
        shutil.rmtree(previous, ignore_errors=True)
    except OSError as e:
        log("snapshot: written, but cannot put it in %s: %s" % (target, e))
        return False, "cannot put the snapshot in %s: %s" % (target, e)
    # A CLOSED DISPLAY IS NOT FATAL, BUT IT IS NOT NOTHING EITHER.  The
    # capture is of a vehicle with fewer displays than the run was started
    # with, and a restore brings the missing ones back -- so the restored
    # vehicle is not quite the captured one.  Said rather than refused,
    # because it is a legitimate thing to have done.
    up = [name for name, _pid in running_programs(port_base)]
    meds = up.count("MEDS2.py")
    note = ""
    # Against the CRT COUNT, which is what says how many there should be --
    # not the number of computers, which need not be the same.
    if up and crts and meds < crts:
        note = ("  Note: %d of %d displays are running; a restore will bring "
                "back the ones that were closed." % (meds, crts))
    log("snapshot: written to %s%s" % (target, note))
    return True, ""


def _argvs():
    """(pid, argv) of every process but this one: from /proc on Linux, and
    from procinfo.py where there is no /proc (macOS)."""
    if not os.path.isdir("/proc"):
        for pid, argv in procinfo.argvs():
            if pid != os.getpid():
                yield pid, argv
        return
    for entry in os.listdir("/proc"):
        if not entry.isdigit() or int(entry) == os.getpid():
            continue
        try:
            with open("/proc/%s/cmdline" % entry, "rb") as fh:
                argv = [a.decode(errors="replace") for a in fh.read().split(b"\0") if a]
        except OSError:
            continue
        yield int(entry), argv


def running_programs(port_base):
    """[(name, pid)] of the simulation's programs on this port base.

    Which of them are up is not a detail: a snapshot taken with the crew
    panel closed cannot be restored, because a panel that comes up without
    panel.json comes up with its DEFAULTS -- POWER OFF and MODE HALT -- and
    halts the vehicle it was restored beside.
    """
    # EVERY PROGRAM a run starts, the manager and the hand controllers among
    # them: a stray manager.py left on a port base by a kill that matched only
    # the run directory (its command line has none) went unnoticed here, and a
    # fresh run started beside it hung at OPS 101 -- GNC OPS 0 after the 4th
    # mass-memory read, yaGPC2 alive -- in 1 of 3 tries (Mac-portview's hang
    # test, forClaude/ascent-hang/RATE.md, 2026-10-10; 0 of 15 on clean port
    # bases).  How it interferes is not yet known.
    names = ("yaGPC2", "MEDS2.py", "panelO6.py", "discretePanel.py", "cam.py", "stsKeyboard.py",
             "portview.py", "manager.py", "handcontrollers.py", "rpop.py", "subtitles.py",
             "truthball.py")
    found = []
    for entry, argv in _argvs():
        if not argv:
            continue
        prog = os.path.basename(argv[0])
        script = os.path.basename(argv[1]) if len(argv) > 1 else ""
        if not (prog == "yaGPC2" or (prog.startswith("python") and script in names)):
            continue
        base = 6900
        if "--port-base" in argv:
            try:
                base = int(argv[argv.index("--port-base") + 1])
            except (ValueError, IndexError):
                pass
        if base == port_base:
            found.append((prog if prog == "yaGPC2" else script, int(entry)))
    return found


def running_conflicts(port_base):
    """PIDs of a previous run's programs on this port base."""
    return [pid for _name, pid in running_programs(port_base)]


def screen_info():
    """(scale, width, height) for window placement.

    scale is how many physical pixels one Qt device-independent pixel is:
    MEDS2.py's windows are placed in device-independent pixels, the Tk ones
    (panel, keyboard, CAM) in physical pixels.  Qt is asked directly, since
    that is what MEDS2.py uses; Tk's DPI need not agree (QT_SCALE_FACTOR, for
    one).  width and height are the PRIMARY screen in physical pixels -- Tk's
    screen size spans every monitor.  Tk is the fallback, and (1, None, None)
    if neither can answer."""
    probe = ("from PyQt6.QtWidgets import QApplication\n"
             "import sys\n"
             "a = QApplication(sys.argv[:1])\n"
             "s = a.primaryScreen(); g = s.geometry(); r = s.devicePixelRatio()\n"
             "print(r, int(g.width() * r), int(g.height() * r))\n")
    try:
        out = subprocess.run([sys.executable or "python3", "-c", probe], capture_output=True,
                             text=True, timeout=20).stdout.split()
        if len(out) >= 3:
            return max(1, int(round(float(out[0])))), int(out[1]), int(out[2])
    except Exception:
        pass
    if sys.platform == "darwin":
        # NOT IN THIS PROCESS ON macOS.  A process that has opened a Tk window
        # there, even a withdrawn one, is an application with its own Dock
        # icon, and choosing Quit on it ends this process without running
        # the finally that stops the children -- which left a whole vehicle
        # running on 2026-09-28.  So ask a throwaway process, as for Qt.
        probe = ("import tkinter\n"
                 "r = tkinter.Tk(); r.withdraw()\n"
                 "print(r.winfo_fpixels('1i'), r.winfo_screenwidth(), r.winfo_screenheight())\n")
        try:
            out = subprocess.run([sys.executable or "python3", "-c", probe], capture_output=True,
                                 text=True, timeout=20).stdout.split()
            if len(out) >= 3:
                return max(1, int(round(float(out[0]) / 96.0))), int(out[1]), int(out[2])
        except Exception:
            pass
        return 1, None, None
    try:
        import tkinter
        r = tkinter.Tk()
        r.withdraw()
        dpi = r.winfo_fpixels("1i")
        w, h = r.winfo_screenwidth(), r.winfo_screenheight()
        r.destroy()
        return max(1, int(round(dpi / 96.0))), w, h
    except Exception:
        return 1, None, None


def on_wsl():
    """Running under Windows Subsystem for Linux (WSLg supplies the display)."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        with open("/proc/sys/kernel/osrelease") as fh:
            return "microsoft" in fh.read().lower()
    except OSError:
        return "WSL_DISTRO_NAME" in os.environ


# WSLg PRESENTS AN UNSCALED 96-DPI DESKTOP, whatever scaling Windows itself
# uses: Qt sees device-pixel ratio 1 and Tk sees 1.33 pixels per point.  The
# --size values were chosen on a HiDPI Linux desktop (MATE, window scaling 2)
# where three things hold at once: Qt runs at device-pixel ratio 2, Tk's FONTS
# render at Xft.dpi 192 (2.67 px/pt), and Tk's GEOMETRY stays at 96 dpi.  On
# WSL the same picture needs all three put back by hand -- QT_SCALE_FACTOR for
# MEDS2, and Xft.dpi for Tk through XENVIRONMENT, which Xlib reads alongside
# the server's resources, so that only Tk's fonts double, as on Linux, and
# every Tk program (the manager and its dialogs too) follows without code of
# its own.  Raising `tk scaling` instead would double the geometry as well.
WSL_SCALE = 2
# Helvetica's metric family.  panelO6.py lays its rows out by line spacing,
# and DejaVu Sans -- all a stock WSL Ubuntu has -- is tall enough that at the
# Linux text size the panel runs off the bottom of its window.
HELVETICA_METRIC = ("nimbus sans", "liberation sans", "arial", "helvetica", "tex gyre heros")


def wslg_prepare():
    """Before the display is measured: have Qt use X11 as on the Linux
    desktop, falling back to Wayland.  Under Wayland MEDS2 cannot place its
    own windows, and its title bars differ from every Tk window's."""
    os.environ.setdefault("QT_QPA_PLATFORM", "xcb;wayland")
    probe = ("from PyQt6.QtWidgets import QApplication\n"
             "import sys\n"
             "print(QApplication(sys.argv[:1]).platformName())\n")
    try:
        out = subprocess.run([sys.executable or "python3", "-c", probe], capture_output=True,
                             text=True, timeout=20).stdout.split()
    except Exception:
        out = []
    if not out:
        # Seen after a WSL restart, run from a shell without the venv: every
        # MEDS2 dies at its import, and says so only in its own log.
        log("WSL: this Python (%s) cannot start Qt, so the displays will not appear; "
            "is PyQt6 installed here, or is a venv not activated?" % (sys.executable or "python3"))
    elif out[-1] != "xcb" and "xcb" in os.environ["QT_QPA_PLATFORM"]:
        log("WSL: Qt cannot use X11, so the displays cannot be placed and their title "
            "bars differ; to fix:  sudo apt install libxcb-cursor0 libxkbcommon-x11-0 "
            "libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 "
            "libxcb-shape0 libxcb-xkb1")
    # windowLayout.py (--layout, and the manager's layout buttons), the caption
    # box's borderless frame, and handing focus back after a click on the
    # keyboard or the panel all use these; a stock WSL Ubuntu has none.
    missing = [t for t in ("wmctrl", "xdotool", "xprop", "xwininfo") if not shutil.which(t)]
    if missing:
        log("WSL: %s not installed, so layouts are neither saved nor restored and focus "
            "is not handed back; to fix:  sudo apt install wmctrl xdotool x11-utils"
            % ", ".join(missing))
    try:
        family = subprocess.run(["fc-match", "-f", "%{family}", "Helvetica"], capture_output=True,
                                text=True, timeout=20).stdout.split(",")[0].strip()
    except Exception:
        family = ""
    if family and family.lower() not in HELVETICA_METRIC:
        log("WSL: Helvetica is standing in as %s, which crowds the panel; to fix:  "
            "sudo apt install fonts-urw-base35" % family)


def wslg_scale(logs, s=1):
    """After the display is measured at scale 1: double Qt, and Tk's fonts.

    s is WSLg's own scale (windowLayout.wslg_output_scale): 1 at Windows'
    100% or 150%, 2 at 200%.  WSLg then draws every window s times larger
    itself, so only what is left of Linux's doubling is applied here -- none
    of it at 200% -- and Xft.dpi is shared out the same way."""
    if WSL_SCALE != s:
        os.environ["QT_SCALE_FACTOR"] = ("%g" % (float(WSL_SCALE) / s))
    # The pointer too.  Tk and Qt already draw their own themed pointers at
    # 48 px, but a Tk window that sets none inherits the WSLg window manager's
    # 24-px arrow -- where MATE's is 48 -- and XCURSOR_SIZE does not reach
    # that one.  windowLayout.claim() gives every Tk window this instead.
    os.environ.setdefault("NSTS_TK_CURSOR", "left_ptr")
    # And its size, for Tk and Qt alike.  Adwaita's 48 -- which libXcursor
    # picks for a 2160-line screen -- stood half again as large as Windows'
    # own arrow at the usual 150%; 36 matches it (Ron's eye, 2026-09-29).  At
    # a WSLg scale the pointer is drawn s times larger too, and 24 of X's
    # pixels is Windows' own arrow at 24*s.
    os.environ.setdefault("XCURSOR_SIZE", "36" if s == 1 else "24")
    # XENVIRONMENT takes the place of a ~/.Xdefaults-<hostname> file (the
    # server's own resources are still read), so one set there is not seen.
    if "XENVIRONMENT" not in os.environ:
        path = os.path.join(logs, "wslg.Xresources")
        with open(path, "w") as fh:
            fh.write("Xft.dpi: %d\n" % (96 * WSL_SCALE // s))
        os.environ["XENVIRONMENT"] = path
    log("WSL: display scale %d, of which WSLg does %d (Qt scale factor %s, Tk fonts at "
        "Xft.dpi %d)" % (WSL_SCALE, s, os.environ.get("QT_SCALE_FACTOR", "1"),
                         96 * WSL_SCALE // s))


# WINDOWS SCALES BY FRACTIONS -- 125%, 150%, 175% -- and gives each toolkit
# its own idea of what that means: Qt would run MEDS2 at a device-pixel ratio
# of 1.5, and Tk, once it has declared itself DPI-aware (windowLayout.py),
# would draw text at 2 pixels per point.  Neither is the Linux picture the
# --size values were chosen for, where the ratio is a whole number, Tk's
# geometry is in real pixels and its text is at 1.33 pixels per point times
# that number.  So the scale is rounded to a whole number here, as the Linux
# desktop's is one, and both toolkits are told it outright:
#
#   Qt     its own reading of the monitor switched off, and the ratio given
#          (QT_ENABLE_HIGHDPI_SCALING=0, QT_SCALE_FACTOR);
#   Tk     its pixels per point given (NSTS_TK_SCALING, applied by
#          windowLayout.claim); its geometry is real pixels already.
#
# At 150% that is scale 2, and the windows are, pixel for pixel, the size
# they are on a 4K Linux desktop at scale 2.  A QT_SCALE_FACTOR or
# NSTS_TK_SCALING already in the environment is left alone.
def win_scale(ws, measured):
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "0")
    os.environ.setdefault("QT_SCALE_FACTOR", str(ws))
    os.environ.setdefault("NSTS_TK_SCALING", "%.4f" % (96.0 * ws / 72.0))
    log("Windows: display scale %d (Windows' own rounds to %d): Qt scale factor %s, "
        "Tk at %s pixels per point" % (ws, measured, os.environ["QT_SCALE_FACTOR"],
                                       os.environ["NSTS_TK_SCALING"]))


# WSLg STOPS SHOWING SOME WINDOWS AFTER A MONITOR COMES BACK.  When a monitor
# is disconnected and reconnected -- a KVM switch, measured 2026-09-30 -- WSLg
# goes on taking the windows' contents from X but stops passing some of them
# to Windows: the program paints, X holds the new picture, and the screen
# keeps the old one.  Which windows is arbitrary (CRT2 and CRT3 but not CRT1,
# all on the reconnected monitor), and it lasts until the window's size
# changes -- which is why moving one by hand, the owner's discovery, cured
# it.  So on WSL a thread follows WSLg's log, and a few seconds after the
# monitors change it resizes each of this run's windows by a pixel and back.
# Only this run's: windowLayout.descendants() picks them by process, never
# the owner's own terminals.
WESTON_LOG = "/mnt/wslg/weston.log"
WSLG_SETTLE_S = 3.0             # the monitors arrive in several changes


def wslg_redraw_watcher(stop_event, start_scale=1):
    """Thread: nudge this run's windows after WSLg's monitors change.
    start_scale is WSLg's scale when the programs were started."""
    try:
        pos = os.path.getsize(WESTON_LOG)
    except OSError:
        return
    due = None
    while not stop_event.wait(0.5):
        try:
            size = os.path.getsize(WESTON_LOG)
            if size < pos:
                pos = 0         # WSLg restarted and began a new log
            if size > pos:
                with open(WESTON_LOG, errors="replace") as fh:
                    fh.seek(pos)
                    text = fh.read()
                    pos = fh.tell()
                if "DisplayLayoutChange" in text:
                    due = time.monotonic() + WSLG_SETTLE_S
        except OSError:
            continue
        if due is not None and time.monotonic() >= due:
            due = None
            n = 0
            mine = windowLayout.descendants(os.getpid())
            for w in windowLayout.windows():
                # NOT THE CAPTION BOX: subtitles.py takes any size or place it
                # did not ask for as the user's, and would keep its grown
                # height as its new minimum and its current top as its
                # anchor.  (The Linux yaGPC2 session's review.)
                if (w["pid"] not in mine or w["role"] == "subtitles"
                        or not w["w"] or not w["h"]):
                    continue
                # In X's own units (w["w"] is real pixels, which differ at a
                # WSLg scale), and back within 0.1 s -- well inside MEDS2's
                # 250-ms aspect snap, so the size is back before it looks.
                if windowLayout.nudge(w["id"]):
                    n += 1
            log("WSL: the monitors changed; redrew %d window(s)" % n)
            # A SCALE CHANGED UNDER A RUNNING SIMULATION -- Windows' scaling
            # altered, or a KVM back to monitors set differently.  The
            # programs were sized for the old one at start-up and cannot
            # follow, while windowLayout would now place by the new one.
            # (The Linux yaGPC2 session's review.)
            now = windowLayout.wslg_output_scale()
            if now != start_scale:
                log("WSL: WSLg's display scale changed from %d to %d; restart the "
                    "simulation for correct sizes" % (start_scale, now))
                start_scale = now


# WINDOWS FORGETS ITS MONITORS WHEN A KVM SWITCHES AWAY, and when they come
# back it leaves this run's windows wherever it piled them meanwhile (see
# windowLayout.win_monitors).  So on Windows a thread remembers, for each
# arrangement of monitors it has seen this run, where every window of the
# run was while that arrangement held; when the monitors change to one seen
# before, the windows are put back where they were in it.  What the owner
# asked for (2026-10-25): the windows back "where they should have stayed
# all along" -- and no warning about the KVM, which he knows he used.
#
# A RUN STARTED WHILE THE KVM WAS AWAY was sized at start-up for 96 dpi
# (win_scale), and when the real monitors arrive Windows enlarges its
# windows by half but not their text.  Nothing here can enlarge the text of
# a running program: the Tk programs measure their fonts once, and Qt's
# scale is fixed when MEDS2 starts.  So that is said, once, in this log.
WIN_SETTLE_S = 3.0              # the monitors arrive in several changes
WIN_RECHECKS = 3                # polls after a restore that put back what moved again


class MonitorMemory(object):
    """The bookkeeping, apart from Windows so that it can be tested:
    monitors() gives the arrangement's key (windowLayout.win_monitors),
    rects() {id: (rect, role)} of the run's windows, put(id, rect, size)
    moves one.  poll() is called about once a second."""

    def __init__(self, monitors, rects, put, log, now=time.monotonic):
        self.monitors, self.rects, self.put, self.log, self.now = monitors, rects, put, log, now
        self.key = monitors()
        self.start_dpis = set(m[4] for m in self.key or ())
        self.changed_at = None          # when the key last changed; None while settled
        self.saved = {}                 # key -> {id: (rect, role)}
        self.rechecks = 0
        self.told = set()

    def poll(self):
        key = self.monitors()
        t = self.now()
        if key is None:
            return
        if key != self.key:
            self.key, self.changed_at, self.rechecks = key, t, 0
            return
        if self.changed_at is not None:
            if t - self.changed_at < WIN_SETTLE_S:
                return
            self.changed_at = None
            if key in self.saved:
                n = self._put_back(key)
                self.log("the monitors are as they were before; %d window(s) put back where "
                         "they were then" % n)
                self.rechecks = WIN_RECHECKS
            else:
                # Only monitors finer than the run was sized for: the KVM
                # going away from a run started with them is not news.
                dpis = set(m[4] for m in key)
                if max(dpis) > max(self.start_dpis or {96}) and key not in self.told:
                    self.told.add(key)
                    self.log("the monitors are now at %s dpi, but this run sized its windows' "
                             "text at start-up for %s dpi, and a running program's text "
                             "cannot be resized; to have it right, save a capture and resume "
                             "it, or restart, with these monitors present"
                             % ("/".join(map(str, sorted(dpis))),
                                "/".join(map(str, sorted(self.start_dpis)))))
            return
        if self.rechecks:
            # A window that took a dpi change on its way back may have been
            # resized by its toolkit after it was put back; put it back again.
            self.rechecks -= 1
            self._put_back(key)
            return
        seen = self.rects()
        if self.monitors() != key:
            return                      # changed while measuring: not this arrangement's
        mine = self.saved.setdefault(key, {})
        mine.update(seen)

    def _put_back(self, key):
        want = self.saved[key]
        n = 0
        for wid, (rect, role) in self.rects().items():
            if wid not in want or want[wid][0] == rect:
                continue
            # NOT THE CAPTION BOX'S SIZE: subtitles.py grows its own height to
            # the caption, and takes a size it did not ask for as the user's.
            if self.put(wid, want[wid][0], role != "subtitles") is not None:
                n += 1
        return n


def win_monitor_watcher(stop_event):
    """Thread: MonitorMemory for this run's windows, once a second."""
    pids = lambda: windowLayout.descendants(os.getpid())
    mem = MonitorMemory(windowLayout.win_monitors,
                        lambda: windowLayout.win_outer_rects(pids()),
                        windowLayout.win_set_outer, log)
    while not stop_event.wait(1.0):
        try:
            mem.poll()
        except Exception as e:                  # never let the watcher end the run
            log("monitor watcher: %s" % e)


def left_inset():
    """How far in from the screen's left edge a window may start, in points
    (macOS only): the Dock's width when it is on the left, else 0.  macOS
    moves any window placed under the Dock out from under it, so without this
    the first display lands on top of the second."""
    probe = ("from PyQt6.QtWidgets import QApplication\n"
             "import sys\n"
             "a = QApplication(sys.argv[:1])\n"
             "print(a.primaryScreen().availableGeometry().x())\n")
    try:
        out = subprocess.run([sys.executable or "python3", "-c", probe], capture_output=True,
                             text=True, timeout=20).stdout.split()
        return max(0, int(out[0])) if out else 0
    except Exception:
        return 0


WAIT_TIMEOUT_S = 600
SUBTITLE_OFFSET = 90            # subtitles.py listens on port base + this


def script_has_subtitles(path, panel):
    """Does a keys file (panel=False) or panel script (panel=True) caption?"""
    if not path:
        return False
    try:
        with open(path) as fh:
            for ln in fh:
                w = ln.split("#", 1)[0].split()
                if len(w) >= 2 and w[0][:1].isdigit() and w[1].lower() == "subtitle":
                    return True
    except OSError:
        pass
    return False


class TalkbackWatch(object):
    """The MODE talkbacks as panelO6.py logs them ('GPC2 MODE tb  BP -> RUN'),
    read by following the panel's log."""
    PATTERN = re.compile(r"GPC(\d) MODE tb\s+(\S+)\s+->\s+(\S+)")

    def __init__(self, log_path):
        self.path, self.pos, self.state = log_path, 0, {}

    def poll(self):
        try:
            with open(self.path, errors="replace") as fh:
                fh.seek(self.pos)
                data = fh.read()
                self.pos = fh.tell()
        except OSError:
            return
        for m in self.PATTERN.finditer(data):
            self.state[int(m.group(1))] = m.group(3)

    def shows(self, gpc):
        return self.state.get(gpc, "BP")


def parse_wait(words):
    """['gpc', N, 'mode-tb', STATE, ('timeout', S)] -> (N, STATE, seconds)."""
    if (len(words) not in (4, 6) or words[0].lower() != "gpc"
            or words[2].lower() != "mode-tb"):
        raise ValueError("expected 'WAIT gpc N mode-tb RUN|IPL|BP [timeout S]'")
    state = {"BARBERPOLE": "BP"}.get(words[3].upper(), words[3].upper())
    if state not in ("RUN", "IPL", "BP"):
        raise ValueError("a MODE talkback shows RUN, IPL or BP, not %r" % words[3])
    timeout = WAIT_TIMEOUT_S
    if len(words) == 6:
        if words[4].lower() != "timeout":
            raise ValueError("expected 'timeout S' after the state")
        timeout = float(words[5])
    return int(words[1]), state, timeout


def send_keys_thread(port_base, path, t0, stop_event, panel_log=None):
    kb = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    kb.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(IFACE))
    kb.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
    with open(path) as fh:
        lines = [ln.split("#", 1)[0].split() for ln in fh]
    watch = TalkbackWatch(panel_log) if panel_log else None
    prev = 0.0                  # the line before's time, for '+N'
    for parts in lines:
        if not parts:
            continue
        if parts[0].upper() == "WAIT":
            try:
                gpc, state, timeout = parse_wait(parts[1:])
            except ValueError as e:
                log("keys: %s -- keys stopped: %s" % (e, " ".join(parts)))
                return
            if watch is None:
                log("keys: WAIT needs the panel's log -- keys stopped")
                return
            log("keys: waiting for GPC%d MODE tb %s" % (gpc, state))
            begun = time.time()
            while True:
                watch.poll()
                if watch.shows(gpc) == state:
                    log("keys: GPC%d MODE tb %s after %.1f s" % (gpc, state, time.time() - begun))
                    t0 = time.time()
                    prev = 0.0
                    break
                if time.time() - begun > timeout:
                    log("keys: WAIT TIMED OUT after %.0f s for GPC%d MODE tb %s -- keys stopped"
                        % (timeout, gpc, state))
                    return
                if stop_event.wait(0.2):
                    return
            continue
        # '+N' is N seconds after the line before (or the start, or the WAIT).
        at = prev + float(parts[0][1:]) if parts[0].startswith("+") else float(parts[0])
        prev = at
        while time.time() - t0 < at:
            if stop_event.wait(0.05):
                return
        if len(parts) >= 2 and parts[1].upper() == "SUBTITLE":
            text = " ".join(parts[2:])
            try:
                kb.sendto(text.encode("utf-8"), (MCAST_GROUP, port_base + SUBTITLE_OFFSET))
            except OSError as e:
                log("keys: cannot send a subtitle: %s" % e)
            log("keys at %.1f s: SUBTITLE %s" % (time.time() - t0, text or "(cleared)"))
            continue
        kbd = 1
        for key in parts[1:]:
            k = key.upper()
            if k in ("KB1", "KB2", "KB3"):
                kbd = int(k[2])          # the rest of the line on that keyboard
                continue
            idp = 1
            if k.startswith("IDP2_") or k.endswith("2") and k[:-1] in IDP_MSG:
                idp = 2
                k = k.replace("IDP2_", "IDP_") if k.startswith("IDP2_") else k[:-1]
            if k in IDP_MSG:
                kb.sendto(struct.pack(">%dH" % len(IDP_MSG[k]), *IDP_MSG[k]),
                          (MCAST_GROUP, port_base + 40 + idp))
            elif k in SCAN:
                kb.sendto(struct.pack(">H", SCAN[k]), (MCAST_GROUP, port_base + 30 + kbd))
            else:
                log("keys: unknown key %r ignored" % key)
                continue
            time.sleep(0.35)
        log("keys at %.1f s: %s" % (time.time() - t0, " ".join(parts[1:])))


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog="crew script commands (--script FILE):\n"
                                        + crewscript.HELP)
    ap.add_argument("--snapshot-dir", metavar="DIR", default=None,
                    help="where Save writes, and the default Restore reads "
                         "(default: <logs>/snapshot).  A snapshot is a "
                         "directory: gpc<N>.json and gpc<N>.mem.bin per "
                         "computer, panel.json, and vehicle.json")
    ap.add_argument("--snapshot-resume", metavar="DIR", default=None,
                    help="start from this snapshot instead of IPLing: each "
                         "computer loads its own pair, the panel comes up with "
                         "the switches it had, and the MEDS clock continues.  ARCHIVE.7z::SET/NAME takes "
                         "the snapshot out of the encrypted snapshot set (tools/snapshot_bundle.py; the "
                         "password as for --tape)")
    ap.add_argument("--ignore-tape-digest", action="store_true",
                    help="restore a snapshot even though its volume is not the one given by "
                         "--tape (a warning, not a refusal).  AT YOUR OWN RISK: the restored "
                         "memory is the snapshot's, while every later OPS load reads this volume, "
                         "and a volume whose layout differs can crash the run")
    ap.add_argument("--gpcs", type=parse_gpcs, default=[1], metavar="LIST",
                    help="which GPCs: 1 (default), 1,2, 1-3, 1-4")
    ap.add_argument("--tape", metavar="FILE",
                    help="the mass memory volume (.mmv, or an encrypted .7z of one); both "
                         "units hold it.  Default $NSTS_PASS_TAPE, or OI340700-OPS0.7z "
                         "beside this program")
    ap.add_argument("--size", type=int, default=512, metavar="PX",
                    help="MDU size; the panel, keyboard and CAM scale with it (default 512)")
    ap.add_argument("--scale", type=float, default=0.8, metavar="F",
                    help="MEDS2.py text size factor (default 0.8)")
    ap.add_argument("--hide-ascent-range", action="store_true",
                    help="no PRI/SEC range boxes on the A/E PFD in MM 101-104 (the default now; "
                         "NSTS_MEDS_HIDE_ASCENT_RANGE=0 draws them)")
    ap.add_argument("--crts", type=int, choices=(1, 2, 3, 4), default=None,
                    help="display windows CRT1 up to CRT4: 1-4 (default 2 with more than "
                         "one GPC, else 1).  CRT4 is the aft display, on IDP 4 and the aft "
                         "keyboard")
    ap.add_argument("--orbit", metavar="ELEMENTS",
                    help="the vehicle dynamics' starting orbit (with YAGPC_MDM_DEVICES=1 "
                         "YAGPC_VEHDYN=1): ALT,INCL,NODE,ARGLAT for a circular orbit, or "
                         "HA,HP,INCL,NODE,ARGP,TRUEANOM for any -- km and degrees, altitudes "
                         "above the equatorial radius, node in M50.  Default 400,51.6,0,0.  "
                         "groundstation.py sv then gives PASS the same state")
    ap.add_argument("--no-portview", dest="portview", action="store_false",
                    help="don't start portview.py, the views out of the Orbiter's windows (by "
                         "default it starts with the vehicle dynamics, YAGPC_VEHDYN=1, when "
                         "it can run here: for a machine too weak to render it, or unattended "
                         "runs)")
    ap.add_argument("--portview-views", default=None, metavar="LIST",
                    help="portview.py's --views: comma-separated, from front, up, left, right, "
                         "aft, cl (its default is front alone)")
    ap.add_argument("--portview-site", default=None, metavar="SITE",
                    help="portview.py's --site, the landing site whose close-up imagery to load "
                         "(default: portview's own, ksc; e.g. zza for a Zaragoza TAL)")
    ap.add_argument("--portview-pad", default=None, choices=("lc39a", "lc39b", "none"), metavar="PAD",
                    help="portview.py's --pad, the launch pad whose structures to draw (default lc39a, "
                         "STS-134's; lc39b for STS-81); a night launch is lit by the pad's searchlights")
    ap.add_argument("--portview-textures", choices=("auto", "full", "reduced"), default=None,
                    help="portview.py's --textures: force reduced (about 0.5 GB) textures on a GPU that "
                         "crashes or exits with the full ones, e.g. a shared-memory Intel GPU that reports "
                         "no memory size (default: portview's own auto)")
    ap.add_argument("--portview-star-core", type=float, default=None, metavar="F",
                    help="portview.py's --star-core, the faintest stars' core radius in pixels (default: portview's "
                         "own, 1.0, made for a 4K screen; 0.1 with --portview-star-gain 0.7 suits 1920x1080)")
    ap.add_argument("--portview-star-gain", type=float, default=None, metavar="G",
                    help="portview.py's --star-gain, every star's brightness times G (default: portview's own, 1.0)")
    ap.add_argument("--station", choices=("fwd", "aft", "all", "auto"), default="auto",
                    help="which flight station's panels, displays and keyboards to show: "
                         "forward, the aft flight deck (rendezvous, docking, RMS), all "
                         "(every window, left as placed: a flight script's handover "
                         "changes only the hand controllers), or auto (default: every "
                         "window to begin with, then following the station changes); the "
                         "manager's STATION row changes it")
    ap.add_argument("--no-splash", action="store_true",
                    help="no start-up splash window (it tells the user to wait while the "
                         "windows come up, in front of everything)")
    ap.add_argument("--auto-place", action="store_true",
                    help="place the windows by simulatePASS's own screen plan (the displays, "
                         "keyboards, CAM, O6, the manager, the panels' tiling) when no --layout "
                         "says where; off by default: windows then open where the window "
                         "manager puts them and a --layout places them")
    ap.add_argument("--hold-start", action="store_true",
                    help="bring every window up and place it, but hold the vehicle -- yaGPC2 "
                         "not started, so nothing moves -- until the session command 'go' "
                         "(or Enter, when this terminal is interactive): time to arrange "
                         "the windows before anything happens")
    ap.add_argument("--portview-size", type=int, default=int(os.environ.get("NSTS_PORTVIEW_SIZE") or 368), metavar="N",
                    help="portview.py's --size (768 is full size; default $NSTS_PORTVIEW_SIZE if set, "
                         "else 368, four views across one 1920-wide screen)")
    ap.add_argument("--truth-ball", action="store_true",
                    help="start truthball.py, a debugging attitude indicator driven "
                         "by the vehicle dynamics' truth state (needs YAGPC_MDM_DEVICES=1 "
                         "YAGPC_VEHDYN=1), beside PASS's own ADI attitude")
    ap.add_argument("--rhc", choices=("lh", "aft", "rh", "both"), default=None,
                    help="start handcontrollers.py for this station: lh (CDR, with the "
                         "forward THC), aft (aft RHC and THC) or rh (PLT, no THC); both "
                         "starts lh and aft together, for --station all, where a flight "
                         "script's handover only raises the aft window (the manager's "
                         "'raise aft').  Omitted, none is started")
    ap.add_argument("--ssp", metavar="FILE", default=None,
                    help="names file for the payload standard switch panels (L12U, "
                         "L12L, L11U), passed to panelO6.py; e.g. examples/sts109-ssp.txt")
    ap.add_argument("--joystick", type=int, default=None, metavar="N",
                    help="handcontrollers.py: the SDL joystick index (default 0)")
    ap.add_argument("--thc-joystick", type=int, default=None,
                    help="second THC stick index, forwarded when --rhc starts controls")
    ap.add_argument("--input", choices=("auto", "both", "joystick", "virtual"), default=None,
                    help="handcontrollers.py: auto (default) uses a joystick if one is "
                         "present at start-up, else a window of virtual controllers")
    ap.add_argument("--hc-keys", metavar="FILE", default=None,
                    help="handcontrollers.py --keys: keyboard layout JSON for the virtual RHC and THC")
    ap.add_argument("--style", choices=("split", "gimbal"), default=None,
                    help="handcontrollers.py's virtual RHC: split (touch) or gimbal "
                         "(mouse); default split if a touchscreen is found")
    ap.add_argument("--keyboards", type=int, choices=(0, 1, 2, 3), default=None,
                    help="stsKeyboard.py windows: 3 the left, right and aft keyboards; "
                         "2 the forward pair; 1 the left; 0 none.  Default: the ones the "
                         "CRTs can use -- 1 with --crts 1, 2 with --crts 2 or 3, 3 with "
                         "--crts 4 (the aft keyboard reaches only CRT4).  Which IDP each "
                         "forward keyboard reaches is panel C2's IDP/CRT SEL")
    ap.add_argument("--title", metavar="TEXT",
                    help="a prefix before each display's own name, as in "
                         "\"<TEXT> / CRT1\" (default: none -- just \"CRT1\")")
    ap.add_argument("--major-func", choices=sorted(MAJOR_FUNC), default="GNC",
                    help="the IDP MAJ FUNC switch at start (default GNC)")
    ap.add_argument("--port-base", type=int, default=6900, metavar="N",
                    help="bus port base for every program (default 6900)")
    ap.add_argument("--yagpc-extra", metavar="ARGS", default="",
                    help="extra yaGPC2 options, quoted as one string, e.g. "
                         "\"--barrier-spin-us 50 --rt-idle-poll-ms 2\"")
    ap.add_argument("--rt-factor", type=float, default=1.0, metavar="X",
                    help="simulated time per wall second (default 1). 2 was measured "
                         "clean on a one-GPC orbital coast: rate 1.92 over a minute, no bus "
                         "time-outs, no I/O errors, MEDS2 taking fills throughout. The "
                         "display bus is the limit to watch: MEDS2 answers in wall time "
                         "against a 5 ms SIMULATED receive time-out")
    ap.add_argument("--yagpc", metavar="PATH",
                    help="the yaGPC2 executable (default ../yaGPC2/yaGPC2)")
    ap.add_argument("--create-log", action="store_true",
                    help="keep each program's output as a log (default: none is kept; the run's working "
                         "files go in a temporary directory that is removed at the end).  Logs go in "
                         "--logs, by default ./simulatePASS-logs.  --logs, or --keys, implies this")
    ap.add_argument("--logs", metavar="DIR", default=None,
                    help="where the logs go; giving it keeps them (default ./simulatePASS-logs with "
                         "--create-log)")
    ap.add_argument("--window-scale", type=int, metavar="N",
                    help="physical pixels per Qt pixel, for window placement (default: "
                         "from the screen's DPI).  On macOS, how much the Tk windows' "
                         "--size is scaled into points (default 2, on any display)")
    ap.add_argument("--no-keyboard", action="store_true", help="no stsKeyboard.py "
                    "(--keyboards 0)")
    ap.add_argument("--instructions", action="store_true",
                    help="print the switch-and-keyboard steps for these --gpcs and --crts, "
                         "and exit without starting anything")
    ap.add_argument("--procedure", dest="instructions", action="store_true",
                    help=argparse.SUPPRESS)          # the old name
    ap.add_argument("--show-panel", action="store_true",
                    help="accepted and ignored: the panel is shown by default "
                         "now (kept so older command lines still run)")
    ap.add_argument("--debug", action="store_true",
                    help="show each crew-script step on the manager's status "
                         "line as it runs; off by default because it means "
                         "something only to whoever wrote the script")
    ap.add_argument("--no-wait-user", action="store_true",
                    help="start a --script run at once instead of waiting for "
                         "a click in the panel window, and let every 'wait user' "
                         "in the script go straight on; for unattended runs, "
                         "which would otherwise wait for ever")
    ap.add_argument("--headless", action="store_true",
                    help="for tests run for speed: every process runs and behaves as usual, but the display windows paint nothing "
                         "(they stay blank); NSTS_MEDS_HEADLESS=1 does the same, for runs started by the drivers")
    ap.add_argument("--hide-panel", action="store_true",
                    help="do not show panelO6's window during a --script run; "
                         "for unattended measurement, where nobody is watching "
                         "and one less window is one less thing to place")
    ap.add_argument("--wait-user", action="store_true",
                    help="hold the --script until someone clicks in panelO6's window, as if "
                         "it began with 'wait user'; shows the panel too")
    ap.add_argument("--script", "--panel-script", dest="panel_script", metavar="FILE",
                    help="crew script for panelO6.py: switches, keys, subtitles and waits "
                         "in one file (commands below)")
    ap.add_argument("--manager", dest="manager", action="store_true", default=True,
                    help="a small control window (manager.py) to play a script at any "
                         "moment, save and restore the window layout, and start the "
                         "caption box (the default)")
    ap.add_argument("--no-manager", dest="manager", action="store_false",
                    help="no control window")
    ap.add_argument("--layout-aft", metavar="FILE", default=None,
                    help="the aft station's layout: the manager applies it when the station "
                         "changes to aft -- a flight script's handover (fly_rndz134 --handover) "
                         "or its STATION row -- and --layout when it changes back to forward")
    ap.add_argument("--layout", metavar="FILE",
                    help="put the windows where this layout file says once they are up "
                         "(windowLayout.py save FILE writes one).  If it names the caption "
                         "box and none is running, one is started first: subtitles.py "
                         "--font-size 14 --bg #404040 --edit")
    ap.add_argument("--snapshot-layout", action="store_true",
                    help="on a resume, put the windows where the capture's own layout.json "
                         "says (its places AND sizes) when no --layout is given.  Off by "
                         "default: a capture records the screen it was taken on, which for "
                         "the distributed snapshots is not this one")
    ap.add_argument("--keys", metavar="FILE", help="timed keystrokes (see above)")
    ap.add_argument("--environmental-audio", action="store_true",
                    default=os.environ.get("NSTS_ENV_AUDIO") == "1",
                    help="start the environmental audio observer and retain a replay log")
    ap.add_argument("--no-audio", action="store_true",
                    help="ignore every 'audio' line in a crew script: the file is not "
                         "looked for and nothing is played (playback needs Linux's audio "
                         "players).  Passed on to the panel and manager")
    ap.add_argument("--duration", type=float, metavar="SECONDS",
                    help="shut down after this long instead of waiting for Enter")
    ap.add_argument("--date-time-epoch", metavar="WHEN",
                    help="the GMT the vehicle's clock starts at, for a fresh "
                         "(not restored) run: Unix seconds, or UTC as "
                         "YYYY-MM-DDTHH:MM:SS.  Default: now.  For a script "
                         "that must type absolute times -- an OMS burn's "
                         "TIG -- which a clock that starts at 'now' makes "
                         "impossible to know in advance")
    args = ap.parse_args()
    if args.headless:
        os.environ["NSTS_MEDS_HEADLESS"] = "1"                 # MEDS2.py reads it
    if args.hide_ascent_range:
        os.environ["NSTS_MEDS_HIDE_ASCENT_RANGE"] = "1"      # MEDS2.py reads it (every display it starts inherits it)
    if args.station == "auto":      # all windows to begin with; 'all' is the same until a script's handover
        args.station = "all"
    # SIGINT IS HOW 'quit' ARRIVES (session_listener signals this process),
    # so it must not be inherited as ignored: a run started in the
    # background from a non-interactive shell (nohup ... &, or a driver
    # started so) gets SIGINT at SIG_IGN, Python keeps it, and every 'quit'
    # was logged and did nothing (2026-10-10).
    if os.name != "nt":
        signal.signal(signal.SIGINT, _sigint)
    gpcs = args.gpcs
    multi = len(gpcs) > 1
    if args.crts is None:
        args.crts = 2 if multi else 1
    if args.keyboards is None:
        # Only keyboards that can reach a display: the right one reaches IDP 2
        # or 3, the aft one only IDP 4.
        args.keyboards = {1: 1, 2: 2, 3: 2, 4: 3}[args.crts]
    if args.no_keyboard:
        args.keyboards = 0

    if args.instructions:
        print(procedure_text(gpcs, args.crts))
        return 0

    if args.no_audio:
        crewscript.disable_audio()      # here, and in everything started below
    # A crew script with a mistake stops panelO6.py as it starts, which left
    # everything else running without a panel.  Read it here first, with the
    # same parser, and start nothing if it is wrong.
    if args.panel_script:
        try:
            with open(args.panel_script) as fh:
                crewscript.parse(fh.read(), args.panel_script)
        except (OSError, crewscript.ScriptError) as e:
            sys.exit("simulatePASS: %s: %s -- nothing started" % (args.panel_script, e))
        # AND IT MUST BE A SCRIPT FOR THIS VEHICLE.  A 4-GPC IPL script
        # started with --gpcs 1,2 brought two computers up and then waited
        # 600 s for GPC3 to load: its panel switches exist, but no computer
        # was behind them (2026-09-19).  The lines that select a computer are
        # "gpc N" and a nested script's "gpc=N".
        with open(args.panel_script) as fh:
            named = {int(n) for n in re.findall(r"\bgpc(?:\s+|=)([1-5])\b",
                                                 re.sub(r"#.*", "", fh.read()))}
        absent = sorted(named - set(args.gpcs))
        if absent:
            sys.exit("simulatePASS: %s works GPC%s, but this vehicle is --gpcs %s"
                     " -- nothing started" % (
                         args.panel_script, ", GPC".join(map(str, absent)),
                         ",".join(map(str, args.gpcs))))

    # Likewise a layout: read it now, so a bad one does not surface after
    # everything is running.
    layout_roles = []
    windows_before = set()
    if args.layout and not os.path.exists(args.layout):
        # NOT YET SAVED: a run is how one makes it.  The windows come up
        # unplaced, and the manager's layout field names this file, so its
        # Save writes it there for next time.  It used to stop everything,
        # which a driver reported only as "simulatePASS.py has exited"
        # (owner, 2026-10-09).
        log("layout %s does not exist yet: the windows are not placed; arrange them and "
            "press Save in the manager's LAYOUT row to write it" % args.layout)
    elif args.layout:
        try:
            layout_roles = windowLayout.roles_in(args.layout)
        except (OSError, ValueError, KeyError) as e:
            sys.exit("simulatePASS: %s: %s -- nothing started" % (args.layout, e))
        # What is already on screen, so this run places ITS OWN windows and
        # never another simulation's (they are named the same).
        windows_before = windowLayout.window_ids()

    # THE LEAST RESTRICTED TAPE, AS THE REPOSITORY SHIPS IT.  Every tape is
    # distributed encrypted, at three levels of access -- OPS0 (the system
    # software) < OPS2 < OPS1 (everything) -- and a password is given out for
    # the level a person is approved for.  The plain OI340700-OPS0.mmv that
    # this used to name is not in the repository, so the default only ever
    # produced "no volume".
    tape = args.tape or os.environ.get("NSTS_PASS_TAPE") or os.path.join(HERE, "OI340700-OPS0.7z")
    tape = os.path.abspath(tape)
    # A RESTORED RUN NEEDS ITS VOLUME TOO.  This used to excuse a resume,
    # reasoning that its computers are past their IPL -- but the mass memory
    # is part of the vehicle, PASS reads it for every OPS transition, and a
    # crew can re-IPL.  A restore attached none, and re-IPL inside it failed
    # (2026-09-19, examples/ipl-after-restore.script).
    if not os.path.isfile(tape):
        sys.exit("simulatePASS: no volume %s -- give --tape FILE" % tape)
    # AND IF IT IS ENCRYPTED, THAT THE PASSWORD OPENS IT -- here, before a
    # single window is on screen.  A wrong password used to cost a whole
    # start-up and then hide: the emulator said so on its own log, mass
    # memory quietly did not exist, and the only sign was that nothing ever
    # loaded.  Asking now costs one pass over the archive, which is what the
    # digest below needs anyway.
    if tape_is_archive(tape):
        if tape_digest(tape) is None:
            sys.exit("simulatePASS: %s would not open -- wrong password?  "
                     "Nothing started." % os.path.basename(tape))
    # THE DISPLAY UNITS' STORED CRITICAL FORMATS, taken from this volume the first time they are needed (a real IDP
    # boots from EEPROM, so it answers the computer's first poll as a unit that needs nothing; without them every
    # unit but the one the crew loads logs an I/O ERROR CRTn at IPL, ledger #350).  Nothing is shipped: idp_eeprom.py
    # finds the module on the user's own volume.  A volume that carries none leaves the units cold, as before.
    try:
        import idp_eeprom
        idp_eeprom.provision(tape, tape_password(tape) if tape_is_archive(tape) else None, sevenzip(),
                             log=lambda t: print("simulatePASS: " + t, flush=True))
    except ImportError:
        pass
    if args.snapshot_resume and ".7z::" in args.snapshot_resume.lower():
        args.snapshot_resume = snapshot_from_archive(args.snapshot_resume)
    if args.snapshot_resume:
        problem = snapshot_tape_problem(args.snapshot_resume, tape,
                                         args.ignore_tape_digest)
        if problem and problem[0] == "fail":
            sys.exit("simulatePASS: will not restore %s: %s"
                     % (args.snapshot_resume, problem[1]))
        if problem:
            print("simulatePASS: restoring %s: %s" % (args.snapshot_resume, problem[1]))
        forced = snapshot_forced(args.snapshot_resume)
        if forced:
            print("simulatePASS: NOTE -- %s: %s"
                  % (os.path.basename(args.snapshot_resume.rstrip("/")), forced))
    exe = args.yagpc or os.path.join(YAGPC_DIR, "yaGPC2.exe" if os.name == "nt" else "yaGPC2")
    if not os.path.isfile(exe):
        sys.exit("simulatePASS: no yaGPC2 at %s -- build it (make, in %s) or give --yagpc"
                 % (exe, YAGPC_DIR))
    for script in ("MEDS2.py", "panelO6.py", "stsKeyboard.py", "cam.py"):
        if not os.path.isfile(os.path.join(HERE, script)):
            sys.exit("simulatePASS: %s is missing from %s" % (script, HERE))
    # A run on a yaGPC2 older than its sources silently lacks every C fix since it was built (owner's STS-117 landing of 2026-12-16 ran a
    # Dec 9 binary against Dec 13 sources).  Only the in-tree build is checked; --yagpc is the caller's own.
    if not args.yagpc:
        try:
            src_dir = os.path.join(YAGPC_DIR, "src")
            newest = max((os.path.getmtime(os.path.join(src_dir, f)) for f in os.listdir(src_dir) if f.endswith((".c", ".h"))), default=0)
            if newest > os.path.getmtime(exe) + 1:
                print("simulatePASS: WARNING -- %s is OLDER than the sources in %s; it lacks every C change since it was built. "
                      "Run `make` in %s first." % (exe, src_dir, YAGPC_DIR), flush=True)
        except OSError:
            pass

    busy = running_conflicts(args.port_base)
    if busy:
        sys.exit("simulatePASS: a previous run is still up on port base %d (pid %s); close it "
                 "first -- two panels on one discrete bus make a GPC flap between HALT and RUN"
                 % (args.port_base, " ".join(map(str, busy))))
    try:
        with open("/proc/sys/net/core/rmem_max") as fh:
            if int(fh.read()) < 4194304:
                log("WARNING: net.core.rmem_max is small and MEDS2 will drop display fills:"
                    "  sudo sysctl -w net.core.rmem_max=8388608")
    except (OSError, ValueError):
        pass

    keep_logs = bool(args.create_log or args.logs or args.keys or
                     (args.environmental_audio and os.environ.get("NSTS_NO_AUDIO") != "1"))   # --keys WAITs on panel.log
    if keep_logs:
        logs = os.path.abspath(args.logs or "simulatePASS-logs")
    else:
        logs = tempfile.mkdtemp(prefix="simulatePASS-run-")
        atexit.register(shutil.rmtree, logs, True)
    os.makedirs(logs, exist_ok=True)
    old = [f for f in os.listdir(logs) if f.endswith(".log")]
    if old:
        prev = os.path.join(logs, "prev-" + datetime.datetime.now().strftime("%m%d-%H%M%S"))
        os.makedirs(prev)
        for f in old:
            shutil.move(os.path.join(logs, f), prev)
        log("previous run's logs -> %s" % prev)

    # -- window placement ----------------------------------------------------
    wsl = on_wsl()
    wslg_s = wslg_raw = 1
    if (not wsl and sys.platform.startswith("linux") and os.environ.get("WAYLAND_DISPLAY")
            and os.environ.get("DISPLAY")):
        # A WAYLAND DESKTOP WITH XWAYLAND (Raspberry Pi OS's labwc): left to itself Qt opens
        # MEDS2's displays and rpop.py as Wayland windows, which windowLayout.py (X11 tools)
        # cannot see, so a --layout never placed them and a saved one left them out (owner,
        # 2026-11-19).  X11 first, as on WSL; portview.py already chooses it for itself.
        # MEDS2 draws under it on a Pi 5 (checked the same day).
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb;wayland")
        missing = [t for t in ("wmctrl", "xdotool", "xprop", "xwininfo") if not shutil.which(t)]
        if missing:
            log("%s not installed, so layouts are neither saved nor restored; to fix:  "
                "sudo apt install wmctrl xdotool x11-utils" % ", ".join(missing))
    elif (not wsl and sys.platform.startswith("linux") and os.environ.get("DISPLAY")
            and os.environ.get("XDG_SESSION_TYPE") == "wayland"):
        # AN X DISPLAY AND NO WAYLAND ONE IN A WAYLAND SESSION: xvfb-run (or
        # WAYLAND_DISPLAY unset to keep a run off the desktop).  Qt goes by
        # XDG_SESSION_TYPE and opened the MEDS displays on the desktop's own
        # Wayland socket anyway, beside the hidden Tk windows (owner, Pi,
        # 2026-11-19).  X11 only.
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
    if wsl:
        wslg_prepare()
        wslg_s = wslg_raw = windowLayout.wslg_output_scale()
        if wslg_s == 0:
            log("WSL: the monitors are at different Windows scales, with one or more at a "
                "whole-number scale such as 200%; the windows will be sized and placed as if "
                "unscaled, and some wrongly.  Give every monitor the same scale.")
            wslg_s = 1
    ws_auto, screen_w, screen_h = screen_info()
    if wsl and ws_auto == 1 and not os.environ.get("QT_SCALE_FACTOR"):
        # Only when nothing is scaled yet: a QT_SCALE_FACTOR given by hand is
        # left as it is.  WSLg's own scale (200% and up) shows here as
        # ws_auto 1 too -- X is in its units -- and wslg_scale shares the
        # doubling with it.
        wslg_scale(logs, wslg_s)
        ws_auto = WSL_SCALE
    ws = args.window_scale or ws_auto
    if sys.platform == "win32":
        win_scale(ws, ws_auto)
    # macOS MEASURES Tk WINDOWS IN POINTS, not physical pixels.  Everything
    # below is worked out in Linux's terms -- the displays (Qt) in
    # device-independent pixels, the Tk windows in physical ones -- which is
    # what the --size values were chosen for, on a Linux desktop at scale 2.
    # On macOS, Qt's points are the same as Linux's device-independent pixels,
    # so the displays need nothing; tk_px() turns the Tk windows' sizes and
    # positions into points as they are launched, so that one --size looks
    # the same on both.  And every window starts right of a Dock on the left,
    # which macOS would otherwise push the first display out from under --
    # onto the second.
    #
    # THAT CONVERSION IS ALWAYS BY 2 ON macOS, whatever the monitor's own
    # scale.  Points already hide the monitor: a 384-point MDU is the same
    # size beside a 421-point panel on a Retina display and on a plain one.
    # Dividing by the monitor's scale instead left the Tk windows twice as
    # large as the MDUs on a scale-1 display (2026-09-29).  So on macOS the
    # layout is done at scale 2, on a screen measured in points times 2.
    tk_unit_scale = 1
    if sys.platform == "darwin":
        tk_unit_scale = args.window_scale or 2
        log("display scale %d (%s); windows laid out at scale %d"
            % (ws_auto, "measured", tk_unit_scale))
        if screen_w is not None:
            screen_w = screen_w * tk_unit_scale // ws_auto
            screen_h = screen_h * tk_unit_scale // ws_auto
        ws = tk_unit_scale
    # WSLg AT A WHOLE-NUMBER SCALE IS macOS AGAIN: X measures in units of
    # wslg_s real pixels, as macOS Tk measures in points, and draws every
    # window that much larger.  So the Tk windows' sizes and places go
    # through tk_px() the same way, and the screen measured in X's units is
    # scaled up to the real pixels everything here is worked in.  Qt needs
    # nothing: wslg_scale() already left it only what WSLg does not do.
    if wsl and wslg_s >= 2:
        tk_unit_scale = wslg_s
        if screen_w is not None:
            screen_w, screen_h = screen_w * wslg_s, screen_h * wslg_s
        # SIZED RIGHT BUT NOT SHARP.  WSLg draws X windows at 1/wslg_s of the
        # screen's resolution and enlarges them, so MEDS2's strokes and the
        # panel's switches come out coarse; nothing a program does changes
        # that.  WSLg can be told not to scale (WESTON_RDP_HI_DPI_SCALING=false
        # in .wslgconfig), but that changes every Linux program the user runs,
        # which is not this program's to ask; below 200% (175% was checked)
        # WSLg does not scale at all, and everything is sharp.
        log("WSL: at %d%% Windows scaling WSLg draws Linux windows at reduced resolution "
            "and enlarges them: the windows are sized and placed correctly, but coarse.  "
            "Scaling of 175%% or less looks sharp." % (100 * wslg_s))
    inset = left_inset() if sys.platform == "darwin" else 0
    if screen_w is not None:
        screen_w -= inset * tk_unit_scale

    def tk_px(v):
        """Physical pixels as this platform's Tk takes them."""
        return int(round(v / float(tk_unit_scale))) if tk_unit_scale != 1 else v
    # ...and their text drawn the size Linux draws it.  NOT the display's
    # scale: the font sizes follow the Tk windows' drawing scale, which tk_px
    # has just halved, so they are doubled back -- and Tk 9 then draws a point
    # at `tk scaling` (4/3) points, 2.67 physical pixels on a Retina screen,
    # which is the HiDPI Linux desktop's Xft.dpi 192 (see FONT_SCALE in
    # panelO6.py).  Tk 8.6 on macOS ignored tk scaling; an earlier version of
    # this note said so of Tk 9 too, wrongly.
    tk_font_scale = 2 if sys.platform == "darwin" else 1
    # On a scaled WSLg the fonts themselves are right -- Xft.dpi times WSLg's
    # scale is Linux's 2.67 px/pt -- but panelO6, stsKeyboard and cam size
    # their text from their windows, which tk_px() has divided by the scale,
    # so their text is divided too and has to be put back, as on macOS.  The
    # manager sets its sizes directly and needs nothing.
    if wsl and wslg_s >= 2:
        tk_font_scale = wslg_s
    size = args.size
    # A LINUX DESKTOP AT SCALE 1 (a Raspberry Pi's, for one) draws the displays at their
    # device-independent size, half of what they are on the scale-2 desktop the --size values
    # were chosen on, while the Tk windows' sizes are physical pixels -- so the keyboards,
    # panels, hand controllers and CAM came out twice as large beside the MDUs, and their text,
    # drawn at that desktop's 96 dpi, half as large in them (owner, 2026-11-19).  As on macOS:
    # the Tk windows are given half the size, and their text, which they size from the window,
    # is doubled back.  Only their sizes: their places are physical pixels as before.  WSL is
    # left alone (it doubles the displays instead, wslg_scale), and so is an explicit
    # --window-scale.
    tk_size_div = 1
    if (sys.platform.startswith("linux") and not wsl and ws_auto == 1
            and not args.window_scale and not os.environ.get("QT_SCALE_FACTOR")):
        tk_size_div = 2
        tk_font_scale = 2
        log("display scale 1: the panel, keyboard, hand-controller and CAM windows are drawn "
            "at half their --size, matching the displays")
    tk_sz = int(round(size / float(tk_size_div)))         # --size for the Tk windows
    # MEDS2's IDP pane, in Qt pixels: hidden unless NSTS_MDU_PANE=1, since
    # panelO6.py has those switches.
    pane = int(round(180.0 * size / 768 / ws)) if os.environ.get("NSTS_MDU_PANE") == "1" else 0
    mdu_w = size + pane + 16                               # Qt pixels
    crt_pos = [(k * (mdu_w + 32), 0) for k in range(args.crts)]
    right = args.crts * (mdu_w + 32) * ws + 20             # physical pixels
    kb_w = int(round(509.0 * tk_sz / 768))
    o6_w = int(round(1684.0 * tk_sz / 768))                 # panelO6.py REF_W, with C2
    kb_side_by_side = True
    kbs_w = args.keyboards * (kb_w + 20)
    kb_geom = "+%d+0" % right
    o6_geom = "+%d+0" % (right + kbs_w)
    cam_x = right + kbs_w + o6_w + 20
    cam_geom = "+%d+0" % cam_x
    cam_size = int(round(tk_sz * 0.75))
    # SIDE BY SIDE IF IT FITS, AND OTHERWISE DON'T TRY HARD.  Several full
    # windows rarely fit one screen; when they don't, each kind of window gets
    # a stack of its own (below), so every title bar can still be grabbed.
    need_w = cam_x + (int(round(528.0 * cam_size / 512)) if len(gpcs) > 1 else -20)
    # An MDU window is the display plus MEDS2's edgekey strip under it
    # (EDGE_STRIP_K = 0.09 of the display's width) plus its frame.
    edge_h = int(round(0.09 * size)) if os.environ.get("NSTS_MDU_EDGEKEYS") != "0" else 0
    need_h = max(int(round(1300.0 * tk_sz / 768)), (size + edge_h + 40) * ws)   # panelO6 REF_H
    if screen_w is not None and (need_w > screen_w or need_h > screen_h):
        # One cascading STACK per kind of window -- the displays together, the
        # keyboard, the panel, the CAM -- the stacks left to right, each pulled
        # back onto the screen if it would run off the right edge (and so
        # possibly over the one before; there is no room, and that is fine).
        log("the windows do not fit side by side on a %dx%d screen; stacking them by kind"
            % (screen_w, screen_h))
        step = 60
        cam_w = int(round(528.0 * cam_size / 512))

        def stack_x(x, width):
            return max(0, min(x, screen_w - width))

        x = 0
        crt_pos = [(k * step // ws, k * step // ws) for k in range(args.crts)]
        x += mdu_w * ws + (args.crts - 1) * step + 20
        if args.keyboards:
            kx = stack_x(x, kb_w + (args.keyboards - 1) * 60)
            kb_geom = "+%d+0" % kx
            kb_side_by_side = False
            x = kx + kb_w + (args.keyboards - 1) * 60 + 20
        ox = stack_x(x, o6_w)
        o6_geom = "+%d+0" % ox
        x = ox + o6_w + 20
        cam_geom = "+%d+0" % stack_x(x, cam_w)

    if sys.platform == "darwin":
        def to_points(geom):
            gx, gy = geom.lstrip("+").split("+")
            return "+%d+%d" % (tk_px(int(gx)) + inset, tk_px(int(gy)))
        crt_pos = [(cx + inset, cy) for cx, cy in crt_pos]      # Qt: already points
        kb_geom, o6_geom, cam_geom = to_points(kb_geom), to_points(o6_geom), to_points(cam_geom)
    elif wsl and wslg_s >= 2:
        def to_x(geom):
            gx, gy = geom.lstrip("+").split("+")
            return "+%d+%d" % (tk_px(int(gx)), tk_px(int(gy)))
        kb_geom, o6_geom, cam_geom = to_x(kb_geom), to_x(o6_geom), to_x(cam_geom)

    env = dict(os.environ)
    if args.snapshot_resume and os.path.isdir(args.snapshot_resume):
        restore_environment(args.snapshot_resume, env)
    SESSION["met_epoch"] = env.get("YAGPC_MTU_MET_EPOCH")
    # the run-time rate control (session command `rate X`)
    SESSION["ratefile"] = os.path.join(tempfile.gettempdir(), "simulatePASS-rate-%d" % args.port_base)
    with open(SESSION["ratefile"], "w") as fh:
        fh.write("%g\n" % args.rt_factor)
    env["YAGPC_RATE_FILE"] = SESSION["ratefile"]
    if args.orbit:
        env["YAGPC_VEHDYN_ORBIT"] = args.orbit
    # THE VIEWS NEED THE TRUTH.  portview draws what the vehicle dynamics say,
    # so asking for views (--portview-views) switches them on; without that a
    # plain run never started portview and said nothing (owner, 2026-10-13).
    if args.portview and args.portview_views and env.get("YAGPC_VEHDYN") != "1":
        env["YAGPC_VEHDYN"] = "1"
        log("portview: the vehicle dynamics are switched on (YAGPC_VEHDYN=1) for --portview-views")
    if tk_font_scale != 1:
        env.setdefault("NSTS_TK_FONT_SCALE", str(tk_font_scale))
    env["NSTS_MAJOR_FUNC"] = str(MAJOR_FUNC[args.major_func])
    env["NSTS_AUTO_PLACE"] = "1" if args.auto_place else "0"
    env["NSTS_STATION"] = getattr(args, "station", "all")      # for programs that start after it was said
    # How far apart in simulated time the computers may drift.  25 us is what
    # every verified multi-GPC run used through OPS 2; the built-in 200 has not
    # been.  An explicit YAGPC_BARRIER_US in the environment still wins.
    env.setdefault("YAGPC_BARRIER_US", "25")
    # Unbuffered, so each program's log shows what it said when it said it.
    py = sys.executable or "python3"
    env["PYTHONUNBUFFERED"] = "1"
    if os.name == "nt":
        # UTF-8 for the programs' files and logs, as on Linux and macOS.
        # Windows' Python otherwise reads and writes text in the machine's
        # own code page, in which a caption with a character outside it
        # either arrives garbled or stops the program that printed it.
        env.setdefault("PYTHONUTF8", "1")
    # WHERE SAVE PUTS THINGS, and where the emulator writes them first.
    #
    # They are different directories on purpose.  yaGPC2 is told its snapshot
    # directory once, when it starts, but the Save button names one when it is
    # pressed -- so the emulator always writes to the staging directory it was
    # given, and take_snapshot moves a COMPLETE set from there to wherever the
    # save asked.  That is also what keeps a failed save from destroying the
    # last good one: the files that have to be cleared before a capture are
    # the staging copies, never the target.
    snapshot_dir = os.path.abspath(args.snapshot_dir
                                   or os.path.join(logs, "snapshot"))
    snapshot_staging = os.path.join(logs, "snapshot-staging")
    SESSION["staging"], SESSION["gpcs"], SESSION["gpc_fn"] = snapshot_staging, list(args.gpcs), lambda: gpc
    try:
        os.makedirs(snapshot_staging, exist_ok=True)
        os.makedirs(os.path.dirname(snapshot_dir) or ".", exist_ok=True)
    except OSError as e:
        raise SystemExit("simulatePASS: cannot make %s: %s" % (snapshot_staging, e))
    if args.snapshot_resume and not os.path.isdir(args.snapshot_resume):
        raise SystemExit("simulatePASS: --snapshot-resume %s is not a directory"
                         % args.snapshot_resume)
    L = Launcher(logs, keep_logs)
    splash = Splash(not args.no_splash and not os.environ.get("NSTS_NO_SPLASH"))
    LP = layout_positions(args.layout) if args.layout and not args.auto_place else {}
    splash.stage("Starting")
    stop_event = threading.Event()
    try:
        # EVERY CHILD BUT THE MANAGER, IN ONE PLACE, so that a resume can
        # run it again.  A restore is always fresh processes -- the pacer
        # takes its baseline from the CPU clock, panelO6 seeds its switches
        # before it publishes, and cam.py only rebuilds its matrix because a
        # new yaGPC2 has its discrete values zeroed and so its first publish
        # is a CHANGE.  None of that can be arranged in a running process.
        #
        # The manager is deliberately NOT in here: it is the window the
        # person is clicking, and it stays up across a resume.
        # PORTVIEW, the views out of the windows: with the vehicle dynamics (it
        # draws their truth) and only where it can run -- `portview.py --check`
        # names a missing module or its missing assets in one line, cheaply.
        start_portview = False
        if args.portview and env.get("YAGPC_VEHDYN") != "1":
            log("portview: not started -- the vehicle dynamics are off (set YAGPC_VEHDYN=1, "
                "or name the views with --portview-views)")
        if args.portview and env.get("YAGPC_VEHDYN") == "1":
            try:
                chk = subprocess.run([py, os.path.join(HERE, "portview.py"), "--check"], cwd=HERE,
                                     env=env, capture_output=True, text=True, timeout=30)
                start_portview = chk.returncode == 0
                if not start_portview:
                    log((chk.stdout.strip() or "portview: not started").splitlines()[-1])
            except (OSError, subprocess.TimeoutExpired) as e:
                log("portview: not started -- %s" % e)

        audio_waiting = (start_environmental_audio(L, py, env, args.port_base)
                         if args.environmental_audio else None)

        def release_audio():
            # The same pipe carries EOF on shutdown. Never wait for audio here.
            nonlocal audio_waiting
            child, audio_waiting = audio_waiting, None
            if child is not None:
                try:
                    child.stdin.write(b"G")
                    child.stdin.flush()
                except (OSError, ValueError) as exc:
                    log("environmentalAudio unavailable: %s" % exc)

        PV_WAIT = {}        # the portview bring_up started, and how many views it opens

        def bring_up(resume=None, hold=False):
            # NO PREFIX UNLESS ONE WAS ASKED FOR.  It used to name the GPCs,
            # which made every display's task-bar button read "GPCs 1,2,3,4,..."
            # with the one thing that tells them apart -- CRT1, CRT2, CRT3 --
            # cut off.  MEDS2.py calls a window just "CRT1" when no --title
            # comes down.
            title_arg = ["--title", args.title] if args.title else []
            if resume:
                restore_environment(resume, env)
                resume = seeded_idps(resume, logs, args.crts)
                SESSION["met_epoch"] = env.get("YAGPC_MTU_MET_EPOCH")
            for k in range(args.crts):
                e = dict(env)
                if args.auto_place:
                    e["NSTS_MDU_POS"] = "%d,%d" % crt_pos[k]
                elif ("crt%d" % (k + 1)) in LP:
                    e["NSTS_MDU_POS"] = "%d,%d" % LP["crt%d" % (k + 1)][:2]
                # A RESTORED DISPLAY IS HANDED ITS OWN MEMORY.  Without
                # this the unit comes up blank and PASS only ever rewrites
                # the changing fields, so the numbers appear over no format
                # at all -- see gpc-causes #174.
                meds_extra = (["--idp-restore", os.path.abspath(resume)]
                              if resume and not SPLIT_IDPS else [])
                L.start("meds%d" % (k + 1),
                        [py, "MEDS2.py"] + meds_extra
                        + ["--port-base", str(args.port_base), "--size", str(size),
                           "--scale", str(args.scale)] + title_arg
                        + (["crt%d" % (k + 1)] if SPLIT_IDPS else ["crt%d" % (k + 1), "idp%d" % (k + 1)]), HERE, e)
                time.sleep(1)
            # THE DISPLAY UNITS NO WINDOW SHOWS STILL EXIST.  The vehicle has four IDPs; --crts says how many CRTs this
            # run draws.  A unit with no process answers nothing, and PASS, which polls every DEU it is assigned,
            # logs I/O ERROR CRTn once the polling starts -- "a DEU that has no power" (PASS User's Guide, Appendix F;
            # ledger #350) -- on every RTLS, TAL and ascent run the wizard starts with its default two CRTs.  One
            # windowless MEDS2 hosts them all.  NSTS_NO_HIDDEN_IDPS=1 restores the old behaviour.
            #
            # With SPLIT_IDPS the one windowless process hosts ALL FOUR, and is started AFTER the windows: a restore
            # sends the whole of display memory to the windows once, as the unit comes up, and a window that is not
            # yet listening never gets it (ledger #174).  So wait, up to 25 s, until every window has logged that it
            # is up.
            hidden = list(range(1, 5)) if SPLIT_IDPS else [k for k in range(args.crts + 1, 5)]
            if hidden and not os.environ.get("NSTS_NO_HIDDEN_IDPS"):
                if SPLIT_IDPS and args.crts:
                    deadline = time.time() + 25.0
                    while time.time() < deadline:
                        ready = 0
                        for k in range(args.crts):
                            try:
                                with open(os.path.join(logs, "meds%d.log" % (k + 1)), errors="replace") as fh:
                                    ready += "setCurrentDisplay" in fh.read()
                            except OSError:
                                pass
                        if ready >= args.crts:
                            break
                        time.sleep(0.5)
                e = dict(env)
                L.start("meds-idps",
                        [py, "MEDS2.py"] + (["--idp-restore", os.path.abspath(resume)] if resume else [])
                        + ["--port-base", str(args.port_base)] + ["idp%d" % k for k in hidden], HERE, e)
                time.sleep(1)
            if args.crts >= 4:
                # AFD 1, the aft station's other display, fed by IDP 4 like
                # CRT 4 (SCOM p261, p310): where the aft crew's ORBIT PFD
                # goes, leaving CRT 4 to PASS's pages.  IN A PROCESS OF ITS
                # OWN, talking to IDP 4 over the MEDS bus: drawn in CRT 4's,
                # the PFD took that process to 200% CPU and IDP 4's replies
                # to PASS's polls came late -- "I/O ERROR CRT4" (post3,
                # 2026-10-10).
                e = dict(env)
                if args.auto_place:
                    e["NSTS_MDU_POS"] = "%d,%d" % crt_pos[3]
                elif "afd1" in LP:
                    e["NSTS_MDU_POS"] = "%d,%d" % LP["afd1"][:2]
                L.start("meds-afd1",
                        [py, "MEDS2.py"]
                        + ["--port-base", str(args.port_base), "--size", str(size),
                           "--scale", str(args.scale)] + title_arg + ["afd1"], HERE, e)
            if args.keyboards:
                for k in range(args.keyboards):
                    kx, ky = kb_geom.lstrip("+").split("+")
                    geom = "+%d+%d" % (int(kx) + tk_px(k * (kb_w + 20 if kb_side_by_side else 60)),
                                       int(ky) + tk_px(0 if kb_side_by_side else k * 60))
                    L.start("keyboard%d" % (k + 1),
                            [py, "stsKeyboard.py", "--kybd", str(k + 1), "--title",
                             str(k + 1), "--port-base",
                             str(args.port_base), "--size", str(tk_px(tk_sz))]
                            + (["--geometry", geom] if args.auto_place else
                               ["--geometry", "+%d+%d" % LP["kybd%d" % (k + 1)][:2]]
                               if ("kybd%d" % (k + 1)) in LP else []),
                            HERE, env)
            if multi:
                L.start("cam", [py, "cam.py", "--port-base", str(args.port_base),
                                "--size", str(tk_px(cam_size))]
                        + (["--geometry", cam_geom] if args.auto_place else
                           ["--geometry", "+%d+%d" % LP["cam"][:2]] if "cam" in LP else []),
                        HERE, env)
            # THE HAND CONTROLLERS, one station's: one person flies this.  The
            # same --size as the keyboards (halved on macOS by tk_px, where
            # SDL measures in points as Tk does); with a joystick it has no
            # window, without one its window is placed by --layout like any
            # other (role hc_fwd_lh / hc_aft_aft / hc_rh).
            # "both": the aft one first, so the forward window (the CDR's, to
            # begin with) is the one on top where the two share a place
            for rhc in (("aft", "lh") if args.rhc == "both" else (args.rhc,) if args.rhc else ()):
                hc_argv = [py, "handcontrollers.py", "--rhc", rhc,
                           "--port-base", str(args.port_base), "--size", str(tk_px(tk_sz))]
                if args.joystick is not None:
                    hc_argv += ["--joystick", str(args.joystick)]
                if args.input:
                    hc_argv += ["--input", args.input]
                if args.thc_joystick is not None:
                    hc_argv += ["--thc-joystick", str(args.thc_joystick)]
                if args.style:
                    hc_argv += ["--style", args.style]
                if args.hc_keys:
                    hc_argv += ["--keys", os.path.abspath(os.path.expanduser(args.hc_keys))]
                L.start("handcontrollers" if args.rhc != "both" else "handcontrollers-" + rhc,
                        hc_argv, HERE, env)
            if args.truth_ball:
                L.start("truthball", [py, "truthball.py", "--port-base", str(args.port_base),
                                      "--size", str(tk_px(tk_sz))], HERE, env)
            # "rpop" in the views is rpop.py, the aft PGSC's RPOP display --
            # a program of its own beside portview, not one of its windows
            pv_views, want_rpop = windowLayout.split_views(args.portview_views)
            if start_portview and (pv_views or not want_rpop):
                pv_argv = [py, "portview.py", "--port-base", str(args.port_base),
                           "--size", str(args.portview_size)]
                if args.portview_textures:
                    pv_argv += ["--textures", args.portview_textures]
                if args.portview_site:
                    pv_argv += ["--site", args.portview_site]
                if args.portview_pad:
                    pv_argv += ["--pad", args.portview_pad]
                if args.portview_star_core:
                    pv_argv += ["--star-core", "%g" % args.portview_star_core]
                if args.portview_star_gain:
                    pv_argv += ["--star-gain", "%g" % args.portview_star_gain]
                if pv_views:
                    pv_argv += ["--views", pv_views]
                    # each view opens at its layout place and size.  The layout
                    # is in physical pixels and portview's Qt in device-
                    # independent ones, so under QT_SCALE_FACTOR 2 the layout's
                    # numbers as given opened the views at twice their size
                    # (owner, 2026-10-12).
                    try:
                        _qs = float(env.get("QT_SCALE_FACTOR") or os.environ.get("QT_SCALE_FACTOR") or 1) or 1.0
                    except ValueError:
                        _qs = 1.0
                    for _v in pv_views.split(","):
                        _r = LP.get("pv_" + _v)
                        if _r and _r[2] and _r[3]:
                            pv_argv += ["--geometry", "%s=%dx%d+%d+%d" % (
                                _v, round(_r[2] / _qs), round(_r[3] / _qs),
                                round(_r[0] / _qs), round(_r[1] / _qs))]
                PV_WAIT["proc"] = L.start("portview", pv_argv, HERE, env)
                PV_WAIT["views"] = len(pv_views.split(",")) if pv_views else 1
            if want_rpop and env.get("YAGPC_VEHDYN") == "1":
                # at the displays' --size: under the desktop's QT_SCALE_FACTOR 2
                # its default (768) opened at twice the PGSC's 1024 x 768
                L.start("rpop", [py, "rpop.py", "--port-base", str(args.port_base),
                                 "--size", str(size)], HERE, env)
            gpc_argv = [exe, "run"]
            # A RESTORED MACHINE IS PAST ITS IPL, so it is given the snapshot
            # instead of the tape: --resume makes each computer load its own
            # gpc<N> pair out of the directory.  --date-time-epoch is what
            # carries GMT across, and it needs no C at all -- the MEDS header
            # clock is anchored to it, so handing back the epoch recorded at
            # capture makes the display continue rather than restart.
            global EPOCH_SHIFT
            if resume:
                gpc_argv += ["--resume", os.path.abspath(resume)]
                epoch = saved_epoch(resume)
                if epoch is not None:
                    gpc_argv += ["--date-time-epoch", "%.6f" % epoch]
                    # and the captures this run takes record the vehicle's
                    # epoch too, not the wall clock's (a restored 2011 flight
                    # wrote 2026 into vehicle.json)
                    EPOCH_SHIFT = epoch - time.time()
            elif args.date_time_epoch:
                start = parse_epoch(args.date_time_epoch)
                EPOCH_SHIFT = start - time.time()
                gpc_argv += ["--date-time-epoch", "%.6f" % start]
            # THE MASS MEMORY, RESTORED OR NOT.  A restore used to be given the
            # snapshot INSTEAD of the tape, leaving a vehicle with no mass
            # memory at all: no re-IPL, no OPS transition.  See
            # snapshot_tape_problem for why it must be the same volume.
            if multi:
                gpc_argv += ["--mmu-model", "1:" + tape, "--mmu-model", "2:" + tape]
                if not resume:
                    gpc_argv += ["--gpcs", ",".join(map(str, gpcs))]
            else:
                # BOTH MASS MEMORIES, as in the Orbiter (owner, 2026-11-20): a computer does not own an MMU, and
                # the flight software queues requests for MMU2 at every overlay transition -- with one unit that
                # is OFF/BUSY MMU2 three times in a launch (ledger #350).
                gpc_argv += ["--mmu-model", "1:" + tape, "--mmu-model", "2:" + tape]
                if not resume:
                    gpc_argv += ["--gpc-id", str(gpcs[0])]
            # AN ENCRYPTED VOLUME NEEDS THE PASSWORD DOWN THERE TOO, and the
            # emulator is started with its standard input on /dev/null, so it
            # cannot ask.  It goes down a pipe whose read end the child
            # inherits -- never in argv, where ps would show it, and never in
            # the environment, which /proc exposes to the same people.
            gpc_pass_fds, gpc_stdin = (), None
            if tape_is_archive(tape) and os.name == "nt":
                # Windows cannot hand a child a descriptor by number, so there
                # the pipe is the emulator's standard input -- descriptor 0,
                # which it otherwise has no use for.  Still not in argv, and
                # still not in the environment.
                gpc_argv += ["--tape-password-fd", "0"]
                gpc_stdin = tape_password(tape) + "\n"
            elif tape_is_archive(tape):
                pw_r, pw_w = os.pipe()
                os.write(pw_w, (tape_password(tape) + "\n").encode())
                os.close(pw_w)
                os.set_inheritable(pw_r, True)
                gpc_argv += ["--tape-password-fd", str(pw_r)]
                gpc_pass_fds = (pw_r,)
            if resume and multi:
                gpc_argv += ["--gpcs", ",".join(map(str, gpcs))]
            elif resume:
                gpc_argv += ["--gpc-id", str(gpcs[0])]
            # --rt-idle-timeout is in MILLISECONDS and ends the run if a computer
            # sits in a wait state that long; a session must never trip it.
            # Always armed, so Save works at any moment without having been
            # asked for at start-up.  It costs nothing until SIGUSR1 arrives.
            gpc_argv += ["--snapshot", snapshot_staging]
            gpc_argv += ["--mtu-model", "--discretes", "--bce-network", "--real-time",
                         "--rt-factor", "%g" % args.rt_factor, "--port-base", str(args.port_base),
                         "--no-halucp-svc", "--max-steps", "0", "--rt-idle-timeout", "86400000",
                         "--verbose"] + shlex.split(args.yagpc_extra)
            def launch_gpc():
                g = L.start("yaGPC2", gpc_argv, YAGPC_DIR, env,
                            pass_fds=gpc_pass_fds, stdin_text=gpc_stdin)
                for _fd in gpc_pass_fds:        # ours to close once it is inherited
                    os.close(_fd)
                if hold:  # Enter or session go, after the windows have been placed
                    release_audio()
                time.sleep(3)
                return g
            # HELD (--hold-start): the panel comes up now -- it seeds its
            # switches from the capture, so it may start before the computer
            # -- and the computer only on 'go', after the windows are placed.
            gpc = None if hold else launch_gpc()
            if ((script_has_subtitles(args.keys, False)
                 or script_has_subtitles(args.panel_script, True))
                    and "subtitles" not in layout_roles):
                log("note: the script has captions; start the caption box yourself: "
                    "python3 subtitles.py --font-size 14 --port-base %d" % args.port_base)
            # BEFORE THE PANEL PUBLISHES ANYTHING.  panelO6 seeds its switches
            # from this between construction and its first publish; without it
            # a panel coming up beside a restored vehicle would assert POWER
            # OFF and MODE HALT within a quarter second and halt it.
            panel_restore = os.path.join(resume, "panel.json") if resume else None
            panel_argv = [py, "panelO6.py", "--port-base", str(args.port_base),
                          "--gpc-id", str(gpcs[0]), "--size", str(tk_px(tk_sz))]
            if args.auto_place:
                panel_argv += ["--geometry", o6_geom]
            elif "panel_o6" in LP:
                panel_argv += ["--geometry", "+%d+%d" % LP["panel_o6"][:2]]
            if panel_restore and os.path.isfile(panel_restore):
                panel_argv += ["--restore", panel_restore]
            if args.ssp:
                panel_argv += ["--ssp", os.path.abspath(args.ssp)]
            # The run's layout, so panel windows that appear later with their
            # OPS are placed where it says (a resume's own layout included).
            if args.layout:
                panel_argv += ["--layout", os.path.abspath(args.layout)]
            if args.wait_user and not args.panel_script:
                log("note: --wait-user holds a --script, and there is none; ignored")
            # NOT ON A RESUME, AND THIS IS THE WHOLE POINT OF ONE.
            #
            # The crew script is how the vehicle got to where it was saved: it
            # throws HALT, presses IPL, waits, throws STBY and RUN, and types
            # the OPS transitions.  Replaying it against a machine that is
            # ALREADY there does not add to the restored state, it destroys
            # it -- the first line alone puts every computer back into reset.
            # Restoring and then re-running the script is indistinguishable,
            # from the outside, from the restore never having happened, which
            # is exactly how it looked: four different snapshots that all
            # "just seem to run the original script".
            if args.panel_script and not resume:
                panel_argv += ["--script", os.path.abspath(args.panel_script)]
                # THE PANEL IS SHOWN UNLESS ASKED OTHERWISE.  It used to be
                # hidden whenever a --script was given, on the reasoning that
                # nobody is watching an unattended run and an unmapped window
                # cannot steal the keyboard -- but that has the common case
                # backwards.  A script is how the simulation is DEMONSTRATED,
                # and a demonstration of a crew station whose controls cannot
                # be seen moving is not much of one; the unattended
                # measurement is the exception, and it is the exception that
                # should carry the flag.
                #
                # The evidence that it was wrong was already in the tree:
                # manager.py grew a "Show Panel" button whose own comment says
                # it exists "rather than making them restart with
                # --show-panel".  And the reasoning never applied only to this
                # window -- the displays, the keyboards, the CAM and the
                # manager are all mapped during a scripted run, so if mapping
                # a window stole the keyboard, seven already did.
                #
                # It also hid the one place a scripted run says where it has
                # got to, since that progress is written into the panel's
                # title bar.
                if not args.hide_panel:
                    panel_argv += ["--show"]
                # AND IT WAITS FOR YOU TO SAY GO, unless told not to.  The
                # script used to begin the moment panelO6 started, which is
                # BEFORE the windows are placed -- so the opening of a
                # demonstration played out while the layout was still being
                # applied and the viewer could not follow what was happening.
                # Waiting for a click is also the moment to start a
                # recording.  --no-wait-user is for the unattended run, which
                # would otherwise hang for ever; that is the exception, and
                # the exception carries the flag.
                # And the script's OWN 'wait user' lines with it: an unattended
                # run has nobody to click either way.
                if not args.no_wait_user:
                    panel_argv += ["--wait-user"]
                else:
                    panel_argv += ["--no-wait-user"]
                waits_for_user = not args.no_wait_user
                if waits_for_user and args.duration:
                    log("note: the script has a 'wait user', and --duration counts from "
                        "start-up -- including the time spent waiting")
            L.start("panel", panel_argv, HERE, env)
            return launch_gpc if hold else gpc
        held = bring_up(args.snapshot_resume, hold=args.hold_start)
        gpc = None if args.hold_start else held
        t0 = time.time()

        if args.manager:
            # IT COULD NOT REPORT THE CONFIGURATION BEFORE.  manager.py was
            # given only the port base, so it could not say how many GPCs
            # were up or which tape was loaded -- a gap in its own right,
            # and one Save/Restore would have tripped over.
            manager_argv = [py, "manager.py", "--port-base", str(args.port_base),
                            "--gpcs", ",".join(map(str, gpcs)),
                            "--crts", str(args.crts),
                            "--hc-size", str(tk_px(tk_sz)),
                            "--portview-size", str(args.portview_size),
                            "--portview-views", args.portview_views or "",
                            "--portview-textures", args.portview_textures or "auto",
                            "--portview-site", args.portview_site or "",
                            "--portview-pad", args.portview_pad or "",
                            "--portview-star-core", "%g" % (args.portview_star_core or 0),
                            "--portview-star-gain", "%g" % (args.portview_star_gain or 0),
                            "--tape", tape,
                            ]
            if args.snapshot_dir:           # else the manager's box asks for one
                manager_argv += ["--snapshot-dir", snapshot_dir]
            # And the hand controllers' options, for its HAND CONTROLLERS row.
            if args.joystick is not None:
                manager_argv += ["--hc-joystick", str(args.joystick)]
            if args.input:
                manager_argv += ["--hc-input", args.input]
            if args.style:
                manager_argv += ["--hc-style", args.style]
            if args.hc_keys:
                manager_argv += ["--hc-keys", os.path.abspath(os.path.expanduser(args.hc_keys))]
            if args.panel_script:
                manager_argv += ["--script", os.path.abspath(args.panel_script)]
            if args.layout:
                manager_argv += ["--layout", os.path.abspath(args.layout)]
            # the aft station's own layout, which the manager applies when the
            # station changes to aft (a flight script's handover, or its row)
            if args.layout_aft:
                manager_argv += ["--layout-aft", os.path.abspath(args.layout_aft)]
            manager_argv += ["--station", args.station]
            # Forwarded, or the manager's own --debug could never be reached
            # in the ordinary case: the manager is started by this program,
            # not by hand.
            if args.debug:
                manager_argv += ["--debug"]
            if "manager" in LP:
                manager_argv += ["--geometry", "+%d+%d" % LP["manager"][:2]]
            if sys.platform == "darwin" and not args.layout and args.auto_place:
                # macOS puts an unplaced window at the top left, which is on
                # top of the displays; a Linux window manager finds it free
                # space.  So say where: just under the displays.
                manager_argv += ["--geometry", "+%d+%d" % (
                    crt_pos[0][0] if crt_pos else 0,
                    max([cy for _cx, cy in crt_pos] or [0]) + size + edge_h + 60)]
            L.start("manager", manager_argv, HERE, env)

        # THE WINDOWS WHERE THEY WERE PUT LAST TIME.  A run does not start the
        # caption box of its own accord (no size or place suits every
        # recording), but a layout that names it says where it goes, so one is
        # started here if none is up.
        #
        # A function, because a resume destroys and recreates every window but
        # the manager's, so they all have to be placed again.
        def wait_for_portview():
            # PORTVIEW'S VIEWS COME LAST, AND LATE.  It loads its textures
            # before it opens a window -- 10 to 15 s on Windows -- and a run
            # without a --layout waited for no window at all, so the splash
            # went and "Everything is up" was printed while the views were
            # still to come (owner, 2026-11-16).  Wait for the views of the
            # portview just started, whatever the layout says, so long as it
            # is still running.
            pv = PV_WAIT.pop("proc", None)
            want = PV_WAIT.pop("views", 1)
            if pv is None or pv.poll() is not None:
                return
            splash.stage("Waiting for the views out of the windows")
            deadline = time.time() + 120
            next_say = time.time() + 15
            while time.time() < deadline and pv.poll() is None:
                pids = windowLayout.descendants(pv.pid)
                have = sum(1 for w in windowLayout.windows()
                           if w.get("pid") in pids and str(w.get("role", "")).startswith("pv_"))
                if have >= want:
                    return
                if time.time() >= next_say:
                    log("still waiting for portview's views (%d of %d open; up to %d s)"
                        % (have, want, max(0, int(deadline - time.time()))))
                    next_say = time.time() + 15
                time.sleep(0.5)
            if pv.poll() is None:
                log("portview's views are not all open after 120 s; going on without them")

        def place_windows(windows_before, layout=None):
            wait_for_portview()
            # A RESUME USES THE SNAPSHOT'S OWN, which is the point: the
            # windows go back where they were when it was taken, without
            # anyone having to remember a --layout or press Restore twice.
            layout = layout or args.layout
            if not layout or not os.path.exists(layout):
                return
            # THE ROLES OF THE LAYOUT BEING USED, not of the one named on the
            # command line.  A resume uses the snapshot's own layout, and a
            # run given no --layout has no roles at all -- so the loop below
            # would decide every window was up before any of them were, and
            # place whatever happened to exist.
            try:
                roles_wanted = set(windowLayout.roles_in(layout))
            except Exception:
                roles_wanted = set(layout_roles)
            # AND NOT THE ONES THAT NEVER WENT AWAY.  A resume keeps the
            # manager, so its role is in the layout but will never turn up
            # among the NEW windows -- and waiting for it would spend the
            # whole twelve-second deadline on every restore before placing
            # anything.
            # NOT THE PANEL WINDOWS THAT COME WITH AN OPS: only O6, C2 and R11
            # are up from the start; the rest appear with the OPS that needs
            # them, and panelO6 places those itself (its --layout).
            roles_wanted = {r for r in roles_wanted
                            if not r.startswith("panel_") or r in windowLayout.PANEL_BASE_ROLES}
            # NOR THE HAND CONTROLLERS' WINDOW: there is one only when no
            # joystick is connected (or --input virtual), so waiting for it
            # cost every run with a joystick the whole of the deadline below
            # -- 90 s of nothing on the screen (owner, 2026-10-13).  It is
            # placed if it is there.
            roles_wanted = {r for r in roles_wanted if not r.startswith("hc_")}
            survivors = windowLayout.window_ids() & windows_before
            if survivors:
                roles_wanted -= {w["role"] for w in windowLayout.windows()
                                 if w["id"] in survivors}
            mine_now = windowLayout.window_ids() - windows_before
            if ("subtitles" in roles_wanted
                    and not windowLayout.has_role("subtitles", mine_now)):
                # The look the layout was saved with, if it has one; failing
                # that, something legible on a dark background.
                look = (windowLayout.look_in(layout)
                        or ["--font-size", "14", "--bg", "#404040"])
                if "--edit" not in look:
                    look = look + ["--edit"]      # so it can be adjusted in place
                L.start("subtitles",
                        [py, "subtitles.py", "--port-base", str(args.port_base)] + look,
                        HERE, env)
            # Portview loads its textures before its windows appear -- longer
            # than twelve seconds without a GPU -- and on a held start the
            # windows are the whole point (hold-test3: pv_aft and pv_cctv "not
            # on screen"), so a layout naming its views waits for them longer.
            wait_s = 90 if (args.hold_start and any(r.startswith("pv_") for r in roles_wanted)) else 12
            splash.stage("Waiting for the windows to open")
            deadline = time.time() + wait_s
            next_say = time.time() + 15
            while time.time() < deadline:
                mine = windowLayout.window_ids() - windows_before
                roles = {w["role"] for w in windowLayout.windows() if w["id"] in mine}
                if all(r in roles for r in roles_wanted):
                    break
                if time.time() >= next_say:
                    # SAY SO: a long silence reads as a hang
                    log("still waiting for %s (up to %d s)"
                        % (", ".join(sorted(roles_wanted - roles)),
                           max(0, int(deadline - time.time()))))
                    next_say = time.time() + 15
                time.sleep(0.5)
            splash.stage("Placing the windows")
            time.sleep(1.5)        # let the window manager finish placing them
            mine = windowLayout.window_ids() - windows_before
            # MATCHED BY ROLE, NOT BY WINDOW ID.
            #
            # only_ids was the set of windows that had appeared since this run
            # started, and across a RESUME that is the wrong set and sometimes
            # an empty one: every window is destroyed and rebuilt, and an id
            # that has not been seen before is the only thing that qualifies.
            # When it came out empty, restore_layout found no candidate for
            # any role, reported all seven "not on screen", and moved nothing
            # -- while panelO6 landed in the right place anyway because
            # bring_up passes it --geometry on its command line.  So the one
            # window that appeared to obey the layout was the one window that
            # was not using it.
            #
            # Its stated purpose -- "one simulation cannot drag another's
            # windows about" -- is already served by the roles themselves.
            # windowLayout names anything that is not ours "other:<title>",
            # and no layout entry is called that, so a foreign window can
            # never match.  A second simulation on another port base still
            # could; restore_layout says so when it happens ("N windows have
            # this name") rather than silently doing nothing, which is the
            # better failure of the two.
            log("placing this run's windows as %s says (%d new window(s) seen, "
                "waited for %s)"
                % (layout, len(mine), ", ".join(sorted(roles_wanted)) or "nothing"))
            # THIS RUN'S WINDOWS: its process tree AND whatever was started with its --port-base beside it (a launcher's slider and pedals
            # windows, sbtc.py and pedals.py): a layout naming them moved nothing until the Manager's Restore (owner, 2026-12-02)
            placed, missing, inexact = windowLayout.restore_layout(
                layout, log=log, only_pids=windowLayout.run_pids(os.getpid(), args.port_base))
            # SAID WHERE IT CAN BE SEEN.  This used to go only to the
            # terminal, which is the one place a person driving the manager
            # window is not looking -- so "the windows did not move" and "the
            # windows were never asked to move" looked the same.
            crewscript.send_result(
                "ok windows placed %d window(s)%s%s" % (
                    placed,
                    ", %d not running" % missing if missing else "",
                    ", %d not exactly" % inexact if inexact else ""),
                args.port_base)

        # A CAPTURE'S OWN layout.json ONLY WHEN ASKED FOR (--snapshot-layout).  It records the
        # screen the capture was taken on: for the distributed snapshots that is a 4K desktop at
        # scale 2, whose sizes are physical pixels -- on a scale-1 Pi two of the four MDUs came
        # up twice as large as the others and every panel and keyboard at the 4K size, over the
        # --size asked for (owner, 2026-11-19).  Useful on one's own machine; wrong elsewhere.
        start_layout = (os.path.join(args.snapshot_resume, "layout.json")
                        if args.snapshot_resume and args.snapshot_layout else None)
        # A --layout GIVEN HERE WINS over a capture's own layout.json: the
        # capture's is where the windows were on the machine that took it
        # (Mac-portview's screen, for the rendezvous captures), the --layout
        # is where this person wants them (owner, 2026-10-09).
        place_windows(windows_before,
                      None if args.layout else
                      start_layout if start_layout and os.path.isfile(start_layout)
                      else None)
        if not args.hold_start and gpc.poll() is None:
            release_audio()
        threading.Thread(target=session_listener,
                         args=(args.port_base, stop_event), daemon=True).start()

        def _watch_displays():
            while not stop_event.wait(5.0):
                try:
                    L.revive()
                    windowLayout.no_maximize(windowLayout.descendants(os.getpid()))
                except Exception as e:             # never let the watcher end the run
                    log("display watcher: %s" % e)
        threading.Thread(target=_watch_displays, daemon=True).start()
        if args.station != "all":
            # one station's windows, as the manager's STATION row would
            crewscript.send_control("station %s" % args.station, args.port_base)
            crewscript.send_meds("station %s" % args.station, args.port_base)
            log("station: %s" % {"fwd": "forward", "aft": "the aft flight deck"}[args.station])
        if args.hold_start:
            # THE VEHICLE WAITS, NOT JUST A SCRIPT.  --wait-user holds a crew
            # script while the vehicle runs on; arranging the windows took
            # long enough for an Orbiter 100 ft from the ISS to drift.  Here
            # the computer has not started, so nothing moves at all.
            tty = sys.stdin is not None and sys.stdin.isatty() and os.name != "nt"
            if tty and in_foreground():
                # A TERMINAL WITHOUT CR->NL TRANSLATION (something left it
                # in raw mode, or `stty -icrnl`): Enter echoes "^M" and the
                # line never completes, so the hold could not be ended from
                # the keyboard (owner, 2026-10-13).  Switch the translation
                # back on; nothing else of the terminal is touched.
                try:
                    import termios
                    _attr = termios.tcgetattr(sys.stdin.fileno())
                    if not _attr[0] & termios.ICRNL:
                        _attr[0] |= termios.ICRNL
                        termios.tcsetattr(sys.stdin.fileno(), termios.TCSANOW, _attr)
                        log("terminal: Enter was not being translated (^M); turned "
                            "CR-to-NL translation back on")
                except Exception:
                    pass
            splash.ready("Ready: arrange the windows, then press Enter in the terminal")
            log("HELD: every window is up and placed; the vehicle starts on the session "
                "command 'go'%s" % (" or Enter here" if tty else ""))
            # A SESSION COMMAND DURING THE HOLD.  The listener wakes the main
            # thread with SIGINT, which here used to land in the outer
            # handler and shut the whole run down: Restore pressed in the
            # Manager while the run was held closed everything (owner,
            # 2026-10-13).  A 'resume' or 'quit' ends the hold -- the held
            # vehicle is not started, the main loop below acts on it -- and
            # a 'save' has no vehicle to save yet.
            while not SESSION["go"]:
                try:
                    if tty and not in_foreground():
                        time.sleep(0.5)          # a background job: see in_foreground
                    elif tty:
                        import select as _select
                        if _select.select([sys.stdin], [], [], 0.5)[0]:
                            # os.read, not readline: a terminal left without
                            # CR->NL translation (stty -icrnl, or raw mode)
                            # sends '\r' for Enter and readline() waits for
                            # a '\n' that never comes (owner, 2026-10-13: "^M")
                            got = os.read(sys.stdin.fileno(), 4096)
                            if not got or b"\n" in got or b"\r" in got:
                                break
                    else:
                        time.sleep(0.5)
                except KeyboardInterrupt:
                    if SESSION["action"] is None:
                        raise            # a real Ctrl-C still shuts everything down
                if SESSION["action"] in ("save", "save-and-quit"):
                    log("%s: the vehicle has not been started yet, so there is "
                        "nothing to save" % SESSION["action"])
                    crewscript.send_result("fail %s the vehicle has not been started yet"
                                           % SESSION["action"], args.port_base)
                    SESSION["action"] = SESSION["dir"] = None
                elif SESSION["action"] in ("resume", "quit"):
                    break
            if SESSION["action"] in ("resume", "quit"):
                class _NotStarted(object):
                    returncode = None

                    def poll(self):
                        return 0
                gpc = _NotStarted()
                log("hold ended by the session command %s" % SESSION["action"])
            else:
                gpc = held()
            t0 = time.time()
            log("released: the vehicle is running")
        if wsl:
            threading.Thread(target=wslg_redraw_watcher, args=(stop_event, wslg_raw),
                             daemon=True).start()
        if os.name == "nt":
            threading.Thread(target=win_monitor_watcher, args=(stop_event,),
                             daemon=True).start()
        if args.keys:
            threading.Thread(target=send_keys_thread,
                             args=(args.port_base, os.path.abspath(args.keys), t0, stop_event,
                                   os.path.join(logs, "panel.log")),
                             daemon=True).start()

        # Not the steps themselves: they are long, and the programs' output
        # would scroll them away while they are being read.
        log("for the steps: python3 simulatePASS.py --gpcs %s --crts %d --instructions"
            % (",".join(map(str, gpcs)), args.crts))
        # ROUND AGAIN AFTER A RESUME.  Save and Restore arrive on the control
        # port at a moment nothing here can predict, and the listener wakes
        # this thread with SIGINT because it is already parked in input().
        # Ctrl-C and a plain Enter still mean "shut it all down"; they are
        # told apart by whether the listener left a request behind.
        while True:
            try:
                if SESSION["action"] is not None:
                    # one arrived during the hold (or between rounds): act on it
                    raise KeyboardInterrupt
                if args.duration:
                    # everything is up: tell the splash, which otherwise
                    # stayed on screen for the whole run (READY was sent only
                    # in the no-duration branch, and every driven run has one)
                    splash.ready("Ready")
                    log("running for %.0f s" % args.duration)
                    # AND A SESSION COMMAND ENDS THE WAIT, exactly as it does
                    # in the no-duration branch below.  Without this a 'save'
                    # sat in SESSION until the whole duration had run out, so
                    # a script's 'snapshot' line was answered at the END of
                    # the run or not at all -- a capture of the wrong vehicle,
                    # or none.  The listener also raises SIGINT to break the
                    # other branch out of input(); here there is nothing to
                    # break out of but this sleep, so the flag is what counts.
                    while (time.time() - t0 < args.duration and gpc.poll() is None
                           and SESSION["action"] is None):
                        time.sleep(0.5)
                else:
                    splash.ready("Ready")
                    print("Everything is up.  Press Enter here to shut it all "
                          "down (Ctrl-C also works).")
                    try:
                        if os.name == "nt":
                            win_wait_for_enter()
                        else:
                            if sys.stdin is not None and sys.stdin.isatty():
                                # not input(): see in_foreground
                                tty_wait_for_enter()
                            else:
                                SESSION["in_input"] = True
                                try:
                                    input()
                                finally:
                                    SESSION["in_input"] = False
                    except EOFError:
                        while gpc.poll() is None and SESSION["action"] is None:
                            time.sleep(0.5)
            except KeyboardInterrupt:
                print()
            action, snapdir = SESSION["action"], SESSION["dir"]
            SESSION["action"] = SESSION["dir"] = None
            if action in ("save", "save-and-quit"):
                saving = time.time()
                ok, why = take_snapshot(snapshot_staging, snapdir, gpc,
                                        args.port_base, gpcs, args.crts,
                                        idps=range(1, 5) if SPLIT_IDPS else range(1, args.crts + 1),
                                        tape=tape)
                # THE VEHICLE WAS NOT RUNNING WHILE THAT WAS WRITTEN, so the
                # time it took is not time the run had.  --duration is a
                # budget for a SIMULATION, and a script instrumented with a
                # dozen captures would otherwise find itself cut short by its
                # own instrumentation -- the more carefully it was
                # instrumented, the less of the run it would get.
                t0 += time.time() - saving
                # BACK TO WHOEVER ASKED.  A failure that only reaches this
                # terminal is a failure nobody sees: the manager window exists
                # so that nobody has to watch this terminal.
                crewscript.send_result(
                    ("ok %s %s" % (action, snapdir)) if ok
                    else ("fail %s %s" % (action, why)), args.port_base)
                if action == "save" or not ok:
                    # A FAILED save-and-quit DOES NOT QUIT.  The whole point of
                    # writing before tearing anything down is that the
                    # destructive half only runs once the safe half succeeded.
                    if not ok and action == "save-and-quit":
                        log("save-and-quit: the snapshot failed, so the run is "
                            "STILL UP -- nothing was torn down")
                    continue
                break
            if action == "resume":
                if not os.path.isdir(snapdir):
                    log("resume: %s is not a directory; the run is untouched"
                        % snapdir)
                    crewscript.send_result(
                        "fail resume %s is not a directory" % snapdir,
                        args.port_base)
                    continue
                problem = snapshot_tape_problem(snapdir, tape,
                                                 args.ignore_tape_digest)
                if problem and problem[0] == "fail":
                    log("resume: will not restore %s: %s; the run is untouched"
                        % (snapdir, problem[1]))
                    crewscript.send_result("fail resume %s" % problem[1],
                                           args.port_base)
                    continue
                if problem:
                    log("resume: %s -- %s" % (snapdir, problem[1]))
                    crewscript.send_result("warn resume %s" % problem[1],
                                           args.port_base)
                short = snapshot_shortfall(snapdir, gpcs, args.crts)
                if short:
                    log("resume: %s -- %s" % (snapdir, short))
                    crewscript.send_result(
                        "warn resume %s" % short, args.port_base)
                log("resume: replacing vehicle and display processes from %s"
                    % snapdir)
                before = windowLayout.window_ids()
                L.stop(keep={"manager", "environmentalAudio"})
                gpc = bring_up(snapdir)
                t0 = time.time()
                snap_layout = os.path.join(snapdir, "layout.json")
                place_windows(before,
                              snap_layout if args.snapshot_layout and os.path.isfile(snap_layout)
                              else None)
                if gpc.poll() is None:
                    release_audio()  # Restore can also end the initial hold.
                crewscript.send_result("ok resume %s" % snapdir, args.port_base)
                continue
            break
        if gpc.poll() is not None:
            log("yaGPC2 has exited (code %s); %s" % (gpc.returncode,
                "see " + os.path.join(logs, "yaGPC2.log") if keep_logs
                else "run again with --create-log to keep its log"))
    except KeyboardInterrupt:
        print()
    finally:
        # SHUTTING DOWN IS NOT INTERRUPTIBLE.  A second 'quit' -- a driver's
        # own, then its atexit hook's while this was still closing -- raised
        # KeyboardInterrupt in here, at the log line, and L.stop() never ran:
        # MEDS2, the keyboards, yaGPC2, the panel and the manager were left
        # up on the port base (Mac-portview, 2026-10-10).
        if os.name != "nt":
            signal.signal(signal.SIGINT, signal.SIG_IGN)
        stop_event.set()
        log("shutting down")
        L.stop()
    return 0


def _die_with_children(signum, _frame):
    """SIGTERM and SIGHUP tear the run down, the way Ctrl-C does.

    WHY THIS EXISTS.  Every child is started with start_new_session=True, so
    it is in its OWN process group and does not get the signal that reaches
    this process.  That is deliberate -- it is what lets a snapshot resume
    replace the children without the terminal's Ctrl-C reaching them halfway
    -- but Python does not run `finally` on SIGTERM, so a plain `kill` or
    `pkill` on this process left a whole vehicle running with nobody holding
    it: yaGPC2 with its GPC threads, the displays, the panel.

    Measured the embarrassing way on 2026-09-25: a two-computer run aborted
    at 07:34 was still burning two cores at 10:03, through every timing
    measurement taken in between.  Nothing said so, because the one process
    that knew about the children was the one that had been killed.

    Raising KeyboardInterrupt lands in the handler above, which runs L.stop()
    -- SIGINT to yaGPC2 first, so it ends the way it does for Ctrl-C, then
    the process GROUPS."""
    raise KeyboardInterrupt


for _sig in ("SIGTERM", "SIGHUP"):
    try:
        signal.signal(getattr(signal, _sig), _die_with_children)
    except (AttributeError, ValueError, OSError):
        pass          # not every platform has both, and neither is essential


if __name__ == "__main__":
    sys.exit(main())
