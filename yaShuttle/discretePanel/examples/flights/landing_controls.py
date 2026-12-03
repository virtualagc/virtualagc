#!/usr/bin/env python3
"""THE WINDOWS A PERSON NEEDS TO FLY A LANDING BY HAND, started and stopped with a run.

The hand controllers belong to fly_sts134.py / simulatePASS (--input); what is left for a manual landing is the speedbrake lever
(sbtc.py: slider and TAKEOVER) and the rudder pedals with the two toe brakes (pedals.py: USB pedals once pedal_enum.py has written a
profile, a window until then).  Both talk to the run on its port base, so each run has its own.  Used by pilot_sts081_ben.py and by
flightwizard.py (the landing scenarios' "manual" choice); a driver given --pilot-mode manual (pilotmode.py) does not start them itself.

    helpers = landing_controls.start(port_base, run_logs_dir, scale=0.8)
    ...the run...
    landing_controls.stop(helpers)
"""
import os
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PANEL = os.path.dirname(os.path.dirname(HERE))


def start(port_base, logs, scale=0.8, sbtc=True, pedals=True, env=None):
    """Start the speedbrake and pedals windows for the run on PORT_BASE whose directory is LOGS (the sbtc window follows the simulator's log
    in LOGS/logs/yaGPC2.log).  Returns the processes, for stop()."""
    env = dict(os.environ if env is None else env, NSTS_BUS_PORT_BASE=str(port_base))
    out = []
    if sbtc:
        out.append(subprocess.Popen([sys.executable, "-u", os.path.join(PANEL, "sbtc.py"), "--port-base", str(port_base),
                                     "--scale", str(scale), "--log", os.path.join(logs, "logs", "yaGPC2.log")], cwd=PANEL, env=env))
    if pedals:
        out.append(subprocess.Popen([sys.executable, "-u", os.path.join(PANEL, "pedals.py"), "--port-base", str(port_base),
                                     "--scale", str(scale)], cwd=PANEL, env=env))
    return out


def stop(helpers):
    """Close what start() opened (and anything else a caller put in the list)."""
    for h in helpers:
        try:
            h.send_signal(signal.SIGTERM)
        except OSError:
            pass
    time.sleep(0.5)
