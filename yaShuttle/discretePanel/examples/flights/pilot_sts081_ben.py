#!/usr/bin/env python3
"""ONE COMMAND FOR THE STS-81 TAL TO BEN GUERIR, FLOWN BY A PERSON (or, without --pilot, by PASS).

    pilot_sts081_ben.py --tape STS081g0c.mmv --navaids NAVAIDS.txt --snapshot DIR [--no-mls] [--pilot] [--hold-start] ...

The two demonstrations (owner, 2026-12-02):
    manual, TACAN only:      --crew-model --no-mls   (the piloting app flies; --pilot --no-mls: a person does) with the BEN-118X tape (tools/make_sts081_ben_tacan.py) and its navaids file
    autonomous, TACAN + MLS:                    with the MLS tape (tools/make_sts081_ben_mls.py) and its navaids file

What it starts, so one line does it all: the slider (sbtc.py) and the pedals (pedals.py: USB pedals once pedal_enum.py has written a
profile, the window until then) on this run's port base, then fly_sts134.py -- which starts the simulation, the displays and the
hand controllers (the 3D joystick or the virtual window) -- with the landing left to you when --pilot is given: CSS, gear, chute,
brakes, nose-wheel steering and the speedbrake are yours; TACAN AUTO and the altimeter setting are set for you.  When it ends, the
helper windows are closed.

The tape and the snapshot are flight software and are not in the repository (tools/make_sts081_tal_tape.py and the two tools above
build the tape; the snapshot is an OPS 1 capture on that lineage, e.g. a previous run's 'sts081-imu' directory).  The snapshot records
the tape it was taken with and the simulator refuses a different one, so --snapshot is COPIED into the logs directory and its
vehicle.json is pointed at --tape (the capture's memory is the pre-abort OPS 1 image; the abort's OPS 3 overlay loads from the tape).

Ports: use a base inside 40000-49999 that no other run uses, at least 200 from any other (Codex has 50000+).
"""
import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PANEL = os.path.dirname(os.path.dirname(HERE))
GPC2 = os.path.join(os.path.dirname(PANEL), "yaGPC2")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tape", required=True, help="the STS-81 TAL volume (no flight software in the repository)")
    ap.add_argument("--navaids", required=True, help="the YAGPC_NAVAIDS file matching the tape's runway, TACAN and MLS tables")
    ap.add_argument("--snapshot", required=True, help="an OPS 1 capture directory (a previous run's sts081-imu) to resume from")
    ap.add_argument("--logs", default=os.path.expanduser("~/sts081-pilot"), help="the run's directory (default ~/sts081-pilot)")
    ap.add_argument("--port-base", type=int, default=44200)
    ap.add_argument("--yagpc", default=os.path.join(GPC2, "yaGPC2"), help="the simulator binary (the nws-steering build for the "
                    "nose-wheel steering and toe brakes)")
    ap.add_argument("--pilot", action="store_true", help="you fly the landing (fly_sts134.py --pilot)")
    ap.add_argument("--crew-model", action="store_true", help="THE PILOTING APP flies the landing (fly_sts134.py FLY_CREW_LATERAL / "
                    "FLY_CREW_PITCH / FLY_CREW_ROLLOUT): CSS on final, track to the centreline, preflare and flare, gear, chute, "
                    "nose-wheel steering and brakes.  A display aid and a demonstration: it steers from the simulator's own position "
                    "and speed, not from the displays; without --pilot or --crew-model PASS flies the approach alone")
    ap.add_argument("--no-mls", action="store_true", help="the MLS is off at the field (fly_sts134.py --no-mls)")
    ap.add_argument("--altm", default="30.12", help="the altimeter setting keyed at the start of LAND, inHg (default 30.12 for the "
                    "run's atmosphere; keep it for TACAN-only, leave it out with --altm none for an MLS landing)")
    ap.add_argument("--hold-start", action="store_true")
    ap.add_argument("--faultwatch", action="store_true",
                    help="write every fault message the displays show, with its whole frame, to LOGS/faults.txt (faultwatch.py; sets NSTS_ANNOUNCE_ROWS=all): "
                         "for chasing a message such as NAV EDIT TAC; the frames only go over the multicast, nothing slows the run")
    ap.add_argument("--attach", action="store_true",
                    help="RECONNECT to a simulation already running on --port-base (its driver and helper windows died): starts the "
                         "slider and pedals windows again and a new driver that --from COUNT carries on; no snapshot is copied (--logs is "
                         "the running run's directory) and the vehicle is not restarted.  Untested beyond DEORBIT before 2026-12-02")
    ap.add_argument("--from", dest="from_", default="COUNT", help="with --attach: the phase to carry on from (default COUNT; the "
                    "driver redoes that phase's keystrokes, harmless where they were already sent)")
    ap.add_argument("--rate", type=float, default=None, help="simulation rate (no default: real time)")
    ap.add_argument("--resume-entry", metavar="DIR", default=None,
                    help="start from a snapshot taken during ENTRY (a Manager Save, OPS 3, e.g. discretePanel/snapshots/test) instead of the countdown: "
                         "it is copied to LOGS/sts081-entry and the driver carries on from LAND (the landing phase); for testing the landing quickly")
    ap.add_argument("--size", type=int, default=384)
    ap.add_argument("--scale", type=float, default=0.8)
    ap.add_argument("--layout", default="layouts/myScenario4.layout",
                    help="the window layout (default the one the flight wizard's aborts use; '-' for none).  The speedbrake "
                         "and pedals windows are not in it: place them once and Save a new layout from the Manager")
    ap.add_argument("--no-portview", action="store_true", help="no out-the-window views (the wizard's abort default is ON)")
    ap.add_argument("--views", default="front,up,left,right", help="the Orbiter windows (front, up, left, right, aft, cctv, rpop)")
    ap.add_argument("--crts", type=int, default=2)
    ap.add_argument("--starcore", default="0.1", help="star sharpness (the wizard's 1080p value 0.1)")
    ap.add_argument("--stargain", default="0.7", help="star brightness (the wizard's 1080p value 0.7)")
    ap.add_argument("--no-sbtc", action="store_true")
    ap.add_argument("--no-pedals", action="store_true")
    a = ap.parse_args()
    for path, what in ((a.tape, "tape"), (a.navaids, "navaids file"), (a.snapshot, "snapshot"), (a.yagpc, "simulator")):
        if not os.path.exists(os.path.expanduser(path)):
            sys.exit("pilot_sts081_ben: the %s %s does not exist" % (what, path))
    logs = os.path.abspath(os.path.expanduser(a.logs))
    tape = os.path.abspath(os.path.expanduser(a.tape))
    if a.attach:
        if not os.path.isdir(os.path.join(logs, "logs")):
            sys.exit("pilot_sts081_ben: --attach: %s is not a run's directory (no logs/ in it)" % logs)
    else:
        os.makedirs(logs, exist_ok=True)
        snap = os.path.join(logs, "sts081-imu")
        if os.path.exists(snap):
            sys.exit("pilot_sts081_ben: %s exists: use a fresh --logs directory (a rerun resumes from its own capture)" % snap)
        shutil.copytree(os.path.expanduser(a.snapshot), snap)
        vp = os.path.join(snap, "vehicle.json")
        v = json.load(open(vp))
        v["tape"], v["tapeSha256"] = tape, sha256(tape)
        json.dump(v, open(vp, "w"))
        if a.resume_entry:
            ent = os.path.join(logs, "sts081-entry")
            shutil.copytree(os.path.expanduser(a.resume_entry), ent)
            vp = os.path.join(ent, "vehicle.json")
            v = json.load(open(vp))
            v["tape"], v["tapeSha256"] = tape, sha256(tape)
            json.dump(v, open(vp, "w"))
    env = dict(os.environ, NSTS_BUS_PORT_BASE=str(a.port_base), FLY_DURATION="60000", FLY_NO_GPS="1", FLY_TACAN="1", FLY_NWS="1",
               YAGPC_NAVAIDS=os.path.abspath(os.path.expanduser(a.navaids)), YAGPC_SSME_FAIL="2@290",
               FLY_YAGPC=os.path.abspath(os.path.expanduser(a.yagpc)), NSTS_PORTVIEW_SIZE="368",
               NSTS_STAR_CORE=a.starcore, NSTS_STAR_GAIN=a.stargain)
    if a.altm.lower() != "none":
        env["FLY_ALTM"] = a.altm
    if a.pilot and a.crew_model:
        sys.exit("pilot_sts081_ben: --pilot (a person flies) and --crew-model (the piloting app flies) are different pilots; choose one")
    if a.pilot:
        env["FLY_PILOT"] = "1"
    if a.crew_model:
        env.update(FLY_CREW_LATERAL="1", FLY_CREW_PITCH="1", FLY_CREW_ROLLOUT="1")
        if not a.no_pedals:                  # the pedals window is up to receive them: the app brakes with the toe brakes (both, full), as a person would
            env["FLY_TOE_BRAKES"] = "1.0"
        print("pilot_sts081_ben: the piloting app (crew model) flies the landing: a display aid, steering from the simulator's own "
              "position and speed", flush=True)
    if a.faultwatch:
        env["NSTS_ANNOUNCE_ROWS"] = "all"
    helpers = []
    try:
        if a.faultwatch:
            helpers.append(subprocess.Popen([sys.executable, "-u", os.path.join(PANEL, "faultwatch.py"), str(a.port_base), "--out",
                                             os.path.join(logs, "faults.txt")], cwd=PANEL, env=env))
        if not a.no_sbtc:
            helpers.append(subprocess.Popen([sys.executable, "-u", os.path.join(PANEL, "sbtc.py"), "--port-base", str(a.port_base),
                                             "--scale", str(a.scale), "--log", os.path.join(logs, "logs", "yaGPC2.log")], cwd=PANEL, env=env))
        if not a.no_pedals:
            helpers.append(subprocess.Popen([sys.executable, "-u", os.path.join(PANEL, "pedals.py"), "--port-base", str(a.port_base),
                                             "--scale", str(a.scale)], cwd=PANEL, env=env))
        cmd = [sys.executable, "-u", os.path.join(HERE, "fly_sts134.py"), "--flight", os.path.join(HERE, "sts081-flight.json"),
               "--tape", tape, "--logs", logs, "--port-base", str(a.port_base), "--from", a.from_ if a.attach else ("LAND" if a.resume_entry else "COUNT"), "--abort", "TAL",
               "--abort-site", "BEN", "--land-time", "1800", "--to", "LAND", "--size", str(a.size), "--crts", str(a.crts),
               "--station", "fwd", "--input", "virtual"]
        if a.rate:
            cmd += ["--rate", str(a.rate)]
        if a.attach:
            cmd.append("--attach")
        if a.hold_start and not a.attach:
            cmd.append("--hold-start")
        if not a.no_portview:
            cmd += ["--portview", "--portview-views", a.views]
        if a.layout and a.layout != "-":
            cmd += ["--layout", a.layout]
        if a.pilot:
            cmd.append("--pilot")
        if a.no_mls:
            cmd.append("--no-mls")
        print("pilot_sts081_ben: %s" % " ".join(cmd), flush=True)
        return subprocess.call(cmd, cwd=PANEL, env=env)
    finally:
        for h in helpers:
            try:
                h.send_signal(signal.SIGTERM)
            except OSError:
                pass
        time.sleep(0.5)


if __name__ == "__main__":
    sys.exit(main())
