#!/usr/bin/env python3
"""THE MISSIONS flightwizard.py OFFERS, and for each the combinations known to fly.

The wizard begins with the MISSION.  A mission lists COMBOS: a PASS build with a set of crew-station controls (glass cockpit: MEDS, or the
pre-glass cockpit with its CRTs and analog instruments), the tier volumes and snapshot archive that combination runs on, and the scenarios
and starts that have been flown on it.  Only combinations known to fly are listed, so the user is asked about the PASS build only if the
mission has more than one, and about the controls only if the chosen build has more than one.  (Today every mission has one of each; the
questions appear on their own when a second is added, as phases 2 and 3 will.)

Everything here is data; flightwizard.py decides what to ask.  Nothing in this file is flight software: the volumes and snapshots are named,
never contained (they ship encrypted, beside the wizard).

A scenario entry of a combo is a dict of the keys of flightwizard.scenario_table() that differ from STS-134's, or None for a scenario the
mission does not offer.  A combo without `scenarios` offers the STS-134 table as it stands.
"""

GLASS = "glass"
PRE_GLASS = "pre-glass"
CONTROLS = {
    GLASS: "glass cockpit (MEDS displays)",
    PRE_GLASS: "pre-glass cockpit (CRTs and analog instruments)",
}

# The tier volumes, most inclusive first.  "has": what a scenario may need of a volume ("launch", "landing", "orbit").
STS134_TIERS = [
    {"name": "T1", "sha": "9bdc5531838c45957aa42ec50a6683d094c88159decf16376c2776713b6530c4", "archive": "OI340700-OPS1.7z",
     "has": {"launch", "landing", "orbit"}, "text": "the whole volume: launch and aborts, landings, orbit"},
    {"name": "T1-no16", "sha": "25ef02250c865586c7b575902c1ab1efdcb1e93fbf9c483bc6bf96607a2cf761", "archive": "OI340700-OPS3.7z",
     "has": {"landing", "orbit"}, "text": "no OPS 1/6: landings and orbit, no launch or aborts"},
    {"name": "T1-no136", "sha": "916a53b7cdc1201919b52abdad24bbedc8e1d8da84a22239fc07e28c5fb20452", "archive": "OI340700-OPS2.7z",
     "has": {"orbit"}, "text": "no OPS 1/3/6: orbit, rendezvous and docking, undocking"},
]
STS134_OPS0 = {"name": "OPS0", "archive": "OI340700-OPS0.7z", "has": set(), "text": "the boot volume (no snapshot runs on it)"}

MISSIONS = [
    {
        "id": "STS-134",
        "menu": "STS-134 (Endeavour, May 2011)",
        "month": 5,                      # of the flight: which imagery of the Earth it wants
        "intended_pass": "OI340700",      # the flight software the mission flew with: the menu says nothing of it
        "title": "STS-134 (Endeavour, May 2011): launch, the ISS rendezvous and docking, undocking, return and landing",
        "combos": [
            {
                "pass": "OI340700", "pass_label": "OI-34 (OI340700)", "pass_short": "OI-34", "controls": GLASS,
                "tiers": STS134_TIERS, "ops0": STS134_OPS0,
                "snapshot_archive": "STS134-snapshots.7z", "snapshot_folder": "STS134-snapshots",
                "settings_prefix": "",          # the answers remembered before there were missions are keyed by the bare scenario name
            },
        ],
    },
    {
        "id": "STS-81",
        "menu": "STS-81 (Atlantis, January 1997)",
        "month": 1,
        "intended_pass": None,            # STS-81 flew an earlier release than any we have: every entry names its software
        "title": "STS-81 (Atlantis, January 1997): launch, the Mir rendezvous and docking, undocking, return and landing; the Transoceanic aborts",
        "combos": [],           # filled in as the STS-81 volumes and snapshot set are shipped (wizard_sts081.py)
    },
    {
        "id": "STS-117",
        "menu": "STS-117 (Atlantis, June 2007)",
        "month": 6,
        "intended_pass": "OI301700",      # STS-117 flew OI-30.17: the menu says nothing of the software
        "title": "STS-117 (Atlantis, June 2007): launch and the RTLS, Transoceanic and East Coast aborts, the ISS rendezvous and docking, undocking, "
                 "return and the landing at Edwards",
        "combos": [],           # filled in from wizard_sts117.py
    },
]

try:                            # the STS-81 combo is its own file, so shipping its volumes does not touch STS-134's
    import wizard_sts081
    for _m in MISSIONS:
        if _m["id"] == "STS-81":
            _m["combos"] = list(wizard_sts081.COMBOS)
except ImportError:
    pass

try:                            # STS-117 on OI-30.17, likewise its own file (the volumes' digests come from tools/missions/sts117-tiers.json)
    import wizard_sts117
    for _m in MISSIONS:
        if _m["id"] == "STS-117":
            _m["combos"] = list(wizard_sts117.COMBOS)
except (ImportError, OSError):
    pass


def mission(mid):
    """The mission named MID (STS-134, sts134, 134 and 'sts-134' all do), or None."""
    k = "".join(c for c in str(mid).upper() if c.isalnum())
    if k.isdigit():
        k = "STS" + k
    for m in MISSIONS:
        if "".join(c for c in m["id"].upper() if c.isalnum()) == k:
            return m
    return None


def entries():
    """The mission menu: one line for each mission and PASS build it flies with, [(mission, pass id or None, text)].  The software is named
    only when it is not the one the mission flew with, so a second build of a mission is a second entry, not a second question."""
    out = []
    for m in MISSIONS:
        builds = passes(m)
        if not builds:
            out.append((m, None, m["menu"]))
        for pid, label in builds:
            short = next((c.get("pass_short", pid) for c in m["combos"] if c["pass"] == pid), pid)
            out.append((m, pid, m["menu"] + ("" if pid == m.get("intended_pass") else " w/ %s flight software" % short)))
    return out


def passes(m):
    """The distinct PASS builds of a mission, in order: [(id, label)]."""
    seen = []
    for c in m["combos"]:
        if c["pass"] not in [p[0] for p in seen]:
            seen.append((c["pass"], c.get("pass_label", c["pass"])))
    return seen


def controls_for(m, pass_id):
    """The control sets a mission's PASS build is known to fly with: [(id, label)]."""
    out = []
    for c in m["combos"]:
        if c["pass"] == pass_id and c["controls"] not in [x[0] for x in out]:
            out.append((c["controls"], CONTROLS[c["controls"]]))
    return out


def combo(m, pass_id, controls):
    for c in m["combos"]:
        if c["pass"] == pass_id and c["controls"] == controls:
            return c
    return None
