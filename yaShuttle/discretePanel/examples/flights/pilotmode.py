#!/usr/bin/env python3
"""WHO FLIES: the one switch for every scenario a crew would fly by hand (the RHC and THC), whatever the driver.

    --pilot-mode auto | app | manual        (or the environment variable FLY_PILOT_MODE)

  auto    the flight software flies it, where it can: a landing's autoland.  (PASS does not dock or undock, so those have no
          auto; for them the mode defaults to app.)
  app     the PILOTING APP flies it: a program that does what the crew does with the stick (and, for a landing, the rest of
          what the crew does there): the landing's crew model (fly_sts134.py crew_lateral / _crew_pitch: roll/yaw and pitch CSS,
          the track onto the centreline, the preflare and flare, nose-wheel steering and the toe brakes), the rendezvous
          pilot (rndz_manual.py) and the docking and undocking pulses.
  manual  a PERSON flies it.  For a landing that is the whole of the crew's part (CSS, gear, drag chute, brakes, nose-wheel
          steering, the speedbrake: --pilot); for rendezvous, docking and undocking it is the stick only -- the program still does the
          cue-card keystrokes and the switches at their gates, and no scripted pulse is sent.

The old switches keep their meaning and map onto this: --pilot / FLY_PILOT=1 is manual; FLY_CREW_LATERAL=1 is app (pilot_sts081_ben.py
--crew-model).  apply() decides the mode once, at the start of a driver, and puts it in the environment, where every module of the run
(the landing routine, the rendezvous pilot, the undock driver) reads it; so the same choice reaches fly_return.py, which runs the
other drivers' code.

Nothing here changes a default: with no option and none of the old switches the mode is "default", the behaviour before this existed.
"""
import os

MODES = ("auto", "app", "manual")

# What "app" sets for a landing, each only if the run has not already chosen otherwise (setdefault).
# (No FLY_TOE_BRAKES: the proportional toe brakes are the pedals window's, pedals.py, and a run without that window would not brake at all;
# the app uses the brakes button, as the autonomous landing does.  pilot_sts081_ben.py, which starts the pedals, sets FLY_TOE_BRAKES itself.)
APP_LANDING_ENV = {"FLY_CREW_LATERAL": "1", "FLY_CREW_PITCH": "1", "FLY_CREW_ROLLOUT": "1", "FLY_NWS": "1",
                   "YAGPC_ENTRY_LOG_S": "0.5"}


def add_argument(ap):
    ap.add_argument("--pilot-mode", choices=MODES, default=None, metavar="MODE",
                    help="who flies what a crew would fly by hand: auto (the flight software: a landing's autoland), app (the "
                         "piloting app) or manual (a person; for rendezvous, docking and undocking the stick only).  "
                         "FLY_PILOT_MODE does the same.  Default: as before (autoland; the scripted pilots for rendezvous, "
                         "docking and undocking)")


def current():
    """The mode in force: 'auto', 'app', 'manual', or 'default' (nothing was chosen: the behaviour before this existed)."""
    m = os.environ.get("FLY_PILOT_MODE", "")
    if m in MODES:
        return m
    if os.environ.get("FLY_PILOT"):
        return "manual"
    if os.environ.get("FLY_CREW_LATERAL"):
        return "app"
    return "default"


def is_manual():
    return current() == "manual"


def is_app():
    """The piloting app flies the legs it has: chosen, or the way the scripted pilots always did (rendezvous, docking, undocking)."""
    return current() in ("app", "default")


def apply(a=None):
    """Decide the mode from the driver's parsed options (an optional --pilot-mode, the old --pilot) and the environment, set the
    environment every module reads, and return the mode.  Call once, right after the arguments are parsed."""
    m = getattr(a, "pilot_mode", None) or os.environ.get("FLY_PILOT_MODE") or None
    if m is None and (getattr(a, "pilot", False) or os.environ.get("FLY_PILOT")):
        m = "manual"
    if m is None and os.environ.get("FLY_CREW_LATERAL"):
        m = "app"
    if m is None:
        return "default"
    if m not in MODES:
        raise SystemExit("pilotmode: --pilot-mode must be one of %s, not %r" % ("/".join(MODES), m))
    os.environ["FLY_PILOT_MODE"] = m
    if m == "manual":
        os.environ["FLY_PILOT"] = "1"                   # the landing routine's name for it
        if a is not None and hasattr(a, "pilot"):
            a.pilot = True
    elif m == "app":
        for k, v in APP_LANDING_ENV.items():
            os.environ.setdefault(k, v)
        os.environ.pop("FLY_PILOT", None)
    elif m == "auto":                                   # asked for the flight software: no crew model, no person
        for k in ("FLY_PILOT", "FLY_CREW_LATERAL", "FLY_CREW_PITCH", "FLY_CREW_ROLLOUT"):
            os.environ.pop(k, None)
    return m
